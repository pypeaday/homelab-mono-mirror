# Golden path: new app in the homelab

How a service goes from idea to production here. **2026-12-29: Komodo is retired.**
Deployment is plain Docker Compose from the operational checkout on ghost.
`scripts/provision-service.py` still handles the mechanical provisioning it owns,
and the `homelab-new-service` skill orchestrates the decisions.

For a temporary branch review instance rather than a new production service, use `docs/review-deployments.md`.

## The steps

### 1. Scaffold

`scripts/new-service.sh <host> <name> [port] [internal_port]` creates
`compose/<host>/<name>/` with compose skeleton, justfile, README, `.env.example`,
and a row in `compose/services.csv`.

⚠ Stale: it emits the pre-SSO `--whitelist` middleware and an old
`just deploy` shape. Use it for the skeleton only; prefer
`scripts/provision-service.py` for current-generation scaffolding.

### 2. Repo

Everything deployable lives in homelab-mono: `compose/ghost/<app>/docker-compose.yml`
is source of truth. Forgejo (git.paynepride.com) is the primary remote. App
source code, when it's our own, lives in its own repo pushed to forgejo.

### 3. ZFS dataset — THE LAW

Every service gets `tank/encrypted/docker/<name>-zfs` — never a plain directory
in the docker parent (encryption + snapshots inherit from the parent pool).
`scripts/provision-service.py` creates and mounts it. Manual fallback:

```
ssh ghost -t 'sudo zfs create tank/encrypted/docker/<name>-zfs && sudo zfs mount tank/encrypted/docker/<name>-zfs'
```

### 4. Snapshot registration

`scripts/provision-service.py` adds the sanoid block in
`zfs-ops/hosts/ghost/sanoid.conf`. `/etc/sanoid/sanoid.conf` on ghost symlinks
to that checkout, and sanoid re-reads it on its timer. No block = no snapshots
= **never replicates to harbor** — silent backup gap.

Coverage drift is documented fact (family-board-zfs), so verify the dataset in
both `sanoid.conf` and `zfs-ops/hosts/ghost-vault/syncoid-replication.sh`.

### 5. Secrets

Production values live in `/tank/encrypted/docker/compose-env-zfs/<service>/.env`
on ghost. The compose directory contains a symlink named `.env` to that file, so
Compose reads it normally. Real env files are gitignored and mode `0600`. Use
`scripts/compose-env.py` for `keys`, `set`, `copy`, and `unset`; it preserves the
symlink and never prints values. Never commit secrets — dh-secret-scan hook will
block you anyway.

### 6. Deployment — plain compose

Standard: commit and push the compose change, pull the operational checkout on
ghost, then run Compose in the service directory:

```
ssh ghost 'cd /home/nic/homelab-mono && git pull && cd compose/ghost/<name> && docker compose up -d'
```

`docker compose up -d` adopts containers in the same project even when their
old labels still point at a Komodo clone. Verify management with
`docker compose ps -a` in the canonical directory. Preserve the existing
project name; legacy `.env` files can carry `COMPOSE_PROJECT_NAME`.

⚠ Traps:
- relative bind mounts resolve on ghost and can autocreate root-owned directories — use absolute `/tank/...` paths
- compose does not rebuild an image merely because a Dockerfile changed — run `docker compose build` deliberately
- recreating routed containers causes a brief Traefik reconnect or 404 window

### 7. Exposure — traefik

Labels in compose: router rule `Host(`<name>.paynepride.com`)`, certresolver
letsencrypt, wildcard domain pair, service port. DNS is wildcard — no DNS step.

### 8. SSO decision — required, deliberate

Three valid outcomes, pick one explicitly:

- **forward-auth** (apps without native OIDC): middleware label
  `authentik-forward@file` on the router + outpost router pair (see frigate
  compose for the exact pair) + proxy provider & application in authentik
  (forward_single mode, groups bound)
- **native OIDC** (apps that support it): oauth2 provider + application in
  authentik, app-side client config. Recipes per-app in authentik README
- **deliberately public** (family toys, kid tools): document the decision —
  batch-5 style — or it will look like a hole in the next audit

⚠ Batch-1 missed two apps because this step relied on memory. The audit method
that caught it: `curl -sk -o /dev/null -w "%{http_code}" https://<domain>` —
302 = walled, 200 = investigate.

### 9. Backup inclusion

- Harbor replication: automatic once sanoid snapshots exist (push, even hours)
- ghost-vault: pull-based, **manual per-dataset list** — new datasets are NOT
  included until added. ⚠ Known drift exists today.
- App-level dumps (postgres etc.) are per-app custom — see immich/komodo patterns

### 10. Observability + portal

- Uptime probe: edit `/tank/encrypted/docker/signoz-zfs/config/otel-collector-config.yaml`
  on ghost (live, bind-mounted — NOT repo-deployed), restart signoz-otel-collector,
  mirror the edit into `compose/ghost/observability/otel-collector-config.yaml`
- Homepage tile: edit `compose/ghost/homepage/config/services.yaml`, then
  `scp` to ghost mirror + `docker restart homepage` (see AGENTS.md deploy facts)

⚠ Both are manual dual-write mirrors — drift-prone.

### 11. Registry

Row in `compose/services.csv`. ⚠ Semi-maintained — contains archived/deprecated
rows mixed with live ones.

## Deploy-mechanism variance (current state)

| mechanism | who |
| plain compose from `/home/nic/homelab-mono` on ghost (standard) | the former Komodo fleet, migrated 2026-12-29 |
| bespoke mirror+scp | homepage config, otel collector config |
| stopped rollback artifacts | Komodo containers/clones and `*20261229-komodo-exit` containers |

## Automation candidates (ranked by leak cost)

1. sanoid registration + vault replication inclusion — silent backup gaps
2. compose deployment verification — prove project adoption and route health after `up -d`
3. SSO wiring check — the curl audit as a CI-style verification step
4. otel/homepage dual-write — single-source one of them
5. new-service.sh refresh — emit current-generation everything


## 2026-12-26 automation landed

- `scripts/provision-service.py <name>` — idempotent provisioning: scaffold, zfs dataset create+mount, sanoid block (committed to zfs-ops and pushed), vault replication line (pushed + pulled on ghost-vault), services.csv row. Komodo stack creation was removed on 2026-12-29 when Komodo retired.
- Access facts that make it passwordless: zfs create/destroy/snapshot are pool-delegated to nic; `zfs mount/unmount` don't work as delegation on Linux — covered by `/etc/sudoers.d/zfs-mount-nic` (`/usr/sbin/zfs mount *` + `unmount *`, NOPASSWD, installed manually — belongs in ansible someday).
- sanoid.timer re-reads config every 15min — no reload needed after editing sanoid.conf.
- Harbor replication is recursive — any sanoid-snapshotted dataset reaches harbor automatically. Vault replication is the per-dataset manual list in `zfs-ops/hosts/ghost-vault/syncoid-replication.sh`; the script appends and pushes, then pulls on vault.
- Teardown sequence: stop/remove the compose service deliberately → revert zfs-ops lines + push + vault pull → `sudo -n zfs unmount` then `zfs destroy -r` (destroy can't unmount as delegated user) → compose dir + csv row removal.
- Harbor-side replica snapshots of destroyed datasets linger until sanoid expiry — harmless orphans, noted not fixed.
