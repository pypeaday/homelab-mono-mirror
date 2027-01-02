# Restic backup for aurora

This compose stack backs up aurora's `/home/nic` tree with restic. The backup is encrypted, deduplicated, and versioned. It includes `projects/`, dotfiles, SSH configuration, and project `.env` files.

For disaster recovery, read `../../../docs/runbooks/aurora-restic-restore.md` first. That runbook is the authoritative restore procedure.

## Current layout

- Source: `/home/nic` on aurora, mounted in the container as `/source`.
- Primary repository: `sftp:nic@ghost:/tank/encrypted/nas/nic-home/`.
- Replicas: `harbor/encrypted/nas/nic-home` on ghost and `tank/encrypted/nas/nic-home` on ghost-vault.
- Nightly job: user timer `nas-backup.timer`.
- Verification job: Forgejo workflow `Backup Verify` in `nic/homelab-mono`.
- Snapshot root inside restic: `/source`.
- Retention: 7 daily, 4 weekly, and 6 monthly snapshots.

The ghost-vault replica is inside a ZFS-encrypted dataset. Loading that dataset requires the ZFS raw key escrowed in Bitwarden. Do not treat the vault copy as usable until the runbook's key-load step has been completed.

## Operate the backup

Check the timer:

```bash
systemctl --user list-timers nas-backup.timer
```

Check the last run:

```bash
journalctl --user -u nas-backup.service -n 100 --no-pager
```

Run the backup manually:

```bash
systemctl --user start nas-backup.service
```

The backup script runs a source preflight before writing a snapshot. It fails if project directories, secret-bearing `.env` files, dotfiles, or recovery SSH material are missing. A green backup after that failure would be misleading, so the service fails instead.

To test only the preflight:

```bash
docker compose run --rm -e PREFLIGHT_ONLY=1 backup
```

## Verify the repository

The verifier performs three checks:

1. `restic check` against repository metadata and pack structure.
2. A checksum-verified restore of critical files, including SSH material and project `.env` files.
3. A freshness check that fails when the newest snapshot is more than 24 hours old.

Run it from the repository root in an environment that has the credential files:

```bash
scripts/backup-verify.sh
```

The production `.restic-password` may be root-owned. In that case an unprivileged host shell cannot read it; run the verifier in the root/container context used by CI, or point `RESTIC_PASSWORD_FILE` at a user-readable recovery copy.

The daily Forgejo workflow runs the same script and suppresses success notifications; failures still notify. Full restores are manual-only because they need a large scratch target.

## Manual restic commands

Load the non-secret compose environment first:

```bash
cd /home/nic/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose
set -a
. ./.env
set +a
REPO="sftp:${SFTP_USER}@${SFTP_HOST}:${SFTP_PATH}"
```

List snapshots:

```bash
docker compose run --rm --entrypoint restic backup snapshots -r "$REPO"
```

Check repository integrity:

```bash
docker compose run --rm --entrypoint restic backup check -r "$REPO"
```

List files in the latest snapshot:

```bash
docker compose run --rm --entrypoint restic backup ls latest -r "$REPO"
```

Restore a small subset to `/tmp/restore`:

```bash
mkdir -p /tmp/restore
docker compose run --rm \
  -v /tmp/restore:/restore_target \
  --entrypoint restic backup \
  restore latest --target /restore_target --verify \
  --include /source/.ssh \
  --include /source/.skm \
  -r "$REPO"
```

The restored path includes the snapshot root. For example, `/source/.ssh` restores to `/tmp/restore/source/.ssh`.

## Credentials

The restic password was rotated on 2026-12-21. Bitwarden is the external escrow for the recovery bundle. The bundle contains:

- the restic repository password
- the ghost SSH private key used by restic
- the ghost-vault SSH private key
- the ZFS raw key needed to mount the encrypted vault replica

Never commit or print those values. The local `.restic-password` and `.ssh/id_rsa` files are operational copies, not the disaster-recovery escrow.

## Initial setup on a new aurora installation

The normal recovery path is to restore `/home/nic` first. If you are deliberately rebuilding rather than restoring, copy the systemd units and configure the credential files from the Bitwarden bundle:

```bash
mkdir -p ~/.config/systemd/user
cp /home/nic/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/systemd/nas-backup.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nas-backup.timer
```

Then run the preflight and one manual backup:

```bash
docker compose run --rm -e PREFLIGHT_ONLY=1 backup
systemctl --user start nas-backup.service
```
