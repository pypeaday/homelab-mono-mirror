# Restore aurora's home directory

Use this runbook when aurora's boot disk or whole desktop is replaced. The goal is to restore `/home/nic`, including `projects/`, dotfiles, SSH keys, and project `.env` files.

The recovery secrets live in the Bitwarden secure note named `Aurora homelab backup recovery`. Do not paste the note into a shell. Save it as a file first.

## Facts

- Backup system: restic over SFTP.
- Nightly source on aurora: `/home/nic`, including the ZFS-mounted `projects/` tree.
- Primary repository on ghost: `sftp:nic@100.64.184.5:/tank/encrypted/nas/nic-home/`
- LAN fallback for ghost: `sftp:nic@192.168.1.9:/tank/encrypted/nas/nic-home/`
- Replica repository on ghost-vault: `sftp:nic@100.78.53.63:/tank/encrypted/nas/nic-home/`
- Snapshot root inside the repository: `/source`, not `/home/nic`.
- Retention policy: 7 daily, 4 weekly, and 6 monthly snapshots.
- Daily verification: Forgejo workflow `nic/homelab-mono` → `Backup Verify`.

The ghost-vault copy is inside a ZFS-encrypted dataset. Restic cannot read that copy until the ZFS key is loaded and the dataset is mounted.

## Prepare the recovery files

1. Copy the full text of the Bitwarden secure note into a file named `recovery-note.txt` on the recovery machine.
2. Run this extraction script from the directory that contains `recovery-note.txt`:

   ```bash
   python3 - <<'PY'
   import base64
   from pathlib import Path

   text = Path("recovery-note.txt").read_text()
   out = Path("recovery")
   out.mkdir(mode=0o700, exist_ok=True)

   def block(name):
       marker = f"=== {name} ==="
       start = text.index(marker) + len(marker)
       rest = text[start:]
       end = rest.find("\n===")
       body = rest if end == -1 else rest[:end]
       return body.strip() + "\n"

   files = {
       "restic-password": block("RESTIC REPOSITORY PASSWORD"),
       "ghost-id_rsa": block("GHOST RESTIC SSH PRIVATE KEY"),
       "ghost-vault-id_rsa": block("GHOST-VAULT SSH PRIVATE KEY"),
   }
   for name, content in files.items():
       path = out / name
       path.write_text(content)
       path.chmod(0o600)

   zfs_key = base64.b64decode(block("ZFS TANK RAW KEY BASE64").strip())
   zfs_path = out / "zfs-tank.key"
   zfs_path.write_bytes(zfs_key)
   zfs_path.chmod(0o600)
   print("recovery files written under ./recovery")
   PY
   ```

3. Confirm that the extraction created four files:

   ```bash
   ls -l recovery
   ```

   You should see `restic-password`, `ghost-id_rsa`, `ghost-vault-id_rsa`, and `zfs-tank.key`, all mode `600`.

## Restore from ghost

Use this path when ghost is alive. It is the normal boot-disk replacement path.

1. Install `restic`, `openssh-client`, and `rsync` on the recovery machine.
2. If you are away from the LAN, connect the recovery machine to Tailscale.
3. Set the password file location:

   ```bash
   export RESTIC_PASSWORD_FILE="$PWD/recovery/restic-password"
   ```

4. Test repository access:

   ```bash
   restic -r 'sftp:nic@100.64.184.5:/tank/encrypted/nas/nic-home/' \
     -o "sftp.args=-i $PWD/recovery/ghost-id_rsa -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
     snapshots --latest 1
   ```

   If Tailscale is unavailable but the recovery machine is on the LAN, replace `100.64.184.5` with `192.168.1.9`.

5. Choose a restore target with enough free space. A full restore currently needs at least 400 GiB free:

   ```bash
   mkdir -p /tmp/aurora-restore
   ```

6. Restore and checksum-verify the latest snapshot:

   ```bash
   restic -r 'sftp:nic@100.64.184.5:/tank/encrypted/nas/nic-home/' \
     -o "sftp.args=-i $PWD/recovery/ghost-id_rsa -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
     restore latest --target /tmp/aurora-restore --verify
   ```

   For a smaller first restore, restore only the high-value trees:

   ```bash
   restic -r 'sftp:nic@100.64.184.5:/tank/encrypted/nas/nic-home/' \
     -o "sftp.args=-i $PWD/recovery/ghost-id_rsa -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
     restore latest --target /tmp/aurora-restore --verify \
     --include /source/projects \
     --include /source/dotfiles \
     --include /source/.ssh \
     --include /source/.skm
   ```

7. Copy the restored home into place. The snapshot root is `/source`:

   ```bash
   rsync -aHAX /tmp/aurora-restore/source/ /home/nic/
   ```

8. Reinstall the backup password from the recovery note. Do not rely on the copy inside an older snapshot:

   ```bash
   install -m 600 recovery/restic-password \
     /home/nic/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/.restic-password
   ```

9. Reinstall the nightly backup timer after the repository checkout exists:

   ```bash
   mkdir -p ~/.config/systemd/user
   cp /home/nic/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/systemd/nas-backup.* ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now nas-backup.timer
   systemctl --user list-timers nas-backup.timer
   ```

## Restore from ghost-vault

Use this path when ghost is unavailable but ghost-vault is reachable.

1. Copy the ZFS key to ghost-vault:

   ```bash
   scp -i recovery/ghost-vault-id_rsa recovery/zfs-tank.key \
     nic@100.78.53.63:/home/nic/zfs-tank.key
   ```

2. Load the encryption key for the repository dataset:

   ```bash
   ssh -i recovery/ghost-vault-id_rsa nic@100.78.53.63 \
     'chmod 600 /home/nic/zfs-tank.key && zfs load-key -L file:///home/nic/zfs-tank.key tank/encrypted/nas/nic-home'
   ```

   To test the key without changing the locked-at-rest state, use `zfs load-key -n` instead of `zfs load-key`.

3. Mount the dataset. This step needs sudo on ghost-vault:

   ```bash
   ssh -i recovery/ghost-vault-id_rsa nic@100.78.53.63 \
     'sudo zfs mount tank/encrypted/nas/nic-home'
   ```

4. Test repository access from the recovery machine:

   ```bash
   export RESTIC_PASSWORD_FILE="$PWD/recovery/restic-password"
   restic -r 'sftp:nic@100.78.53.63:/tank/encrypted/nas/nic-home/' \
     -o "sftp.args=-i $PWD/recovery/ghost-vault-id_rsa -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
     snapshots --latest 1
   ```

5. Restore with the same `restic restore` commands from the ghost procedure, replacing the repository URL with the ghost-vault URL.

6. After recovery, unmount the dataset, unload the key, and remove the temporary key copy:

   ```bash
   ssh -i recovery/ghost-vault-id_rsa nic@100.78.53.63 \
     'sudo zfs unmount tank/encrypted/nas/nic-home && zfs unload-key tank/encrypted/nas/nic-home; rm -f /home/nic/zfs-tank.key'
   ```

## Verify the result

Run these checks after copying files back:

```bash
test -f /home/nic/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/.env
test -f /home/nic/.skm/ghost/id_rsa
test -f /home/nic/.ssh/config
find /home/nic/projects/personal -maxdepth 2 -type f -name .env | wc -l
systemctl --user list-timers nas-backup.timer
```

The `.env` count should be dozens, not zero. On 2026-12-21 the live backup preflight saw 61 direct project `.env` files.

## Known limits

- `/var/orbit/home-restore` is outside `/home/nic` and is not in the restic backup.
- There is no independent cloud or object-storage copy. ghost, harbor, and ghost-vault are the current copies.
- The ghost-vault ZFS key passed a dry-run check on 2026-12-21, but a live mount plus restic read was not proven because noninteractive sudo is unavailable on ghost-vault. Delegated ZFS user permissions are not sufficient for the actual mount operation.
- A snapshot written before the 2026-12-21 password rotation contains the old password file. Bitwarden is authoritative.
- The full backup includes caches and generated directories. That makes full restores large but avoids uncertain exclusions.
