# Golden path: new app in the homelab

How a service goes from idea to production here — documented as it actually is
today (2026-12-24), warts included. Steps marked ⚠ leak in practice; each one
is a candidate for automation.

## The steps

### 1. Scaffold

`scripts/new-service.sh <host> <name> [port] [internal_port]` creates
`compose/<host>/<name>/` with compose skeleton, justfile, README, `.env.example`,
and a row in `compose/services.csv`.

⚠ Stale: it emits the pre-SSO `--whitelist` middleware, a pre-komodo
`just deploy` (raw docker context), and knows nothing about komodo, authentik,
or vault replication. Use it for the skeleton, ignore its deploy instructions.

### 2. Repo

Everything deployable lives in homelab-mono: `compose/ghost/<app>/docker-compose.yml`
is source of truth. Forgejo (git.paynepride.com) is the primary remote. App
source code, when it's our own, lives in its own repo pushed to forgejo.

### 3. ZFS dataset — THE LAW

Every service gets `tank/encrypted/docker/<name>-zfs` — never a plain directory
in the docker parent (encryption + snapshots inherit from the parent pool):

```
ssh ghost -t 'sudo zfs create tank/encrypted/docker/<name>-zfs && sudo chown nic:nic /tank/encrypted/docker/<name>-zfs && sudo chmod 2775 /tank/encrypted/docker/<name>-zfs'
```

⚠ sudo password required — manual step, no way around it currently.

### 4. Snapshot registration

Add a sanoid block in `/etc/sanoid/sanoid.conf` on ghost (`use_template = docker`,
`recursive = no`), reload sanoid. No block = no snapshots = **never replicates
to harbor** — silent backup gap.

⚠ Manual, and the mirror copy (`zfs-ops/hosts/ghost/sanoid.conf`) referenced by
the scaffold README does not exist in this repo — location unknown/possibly
never created. Coverage drift is documented fact (family-board-zfs).

### 5. Secrets

`.env` in the compose dir for local dev; in production the values live in the
komodo stack Environment (written into the deployed checkout's `.env`).
Never commit secrets — dh-secret-scan hook will block you anyway.

### 6. Deployment — komodo

Standard: create a komodo stack (git-linked to `nic/homelab-mono`, branch main,
`run_directory: compose/ghost/<name>`, `file_paths: [docker-compose.yml]`,
environment = secrets). Then `km execute pull-stack <name>` + `km execute deploy-stack <name>`.

⚠ Traps, all documented in compose/ghost/authentik/README.md:
- pull sometimes reports EXECUTION FAILED spuriously — verify the checkout
- deploy no-ops when only a Dockerfile changed — build manually in the periphery clone
- adoption of hand-deployed apps recreates containers (brief downtime)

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
| komodo git-linked (standard) | ~40+ stacks, incl. authentik since 2026-12-23 |
| hand-deployed, unadopted | devin-usage-dashboard (found 2026-12-24), possibly others |
| bespoke mirror+scp | homepage config, otel collector config |

## Automation candidates (ranked by leak cost)

1. sanoid registration + vault replication inclusion — silent backup gaps
2. komodo stack creation — API-proven (authentik adoption), fully scriptable
3. SSO wiring check — the curl audit as a CI-style verification step
4. otel/homepage dual-write — single-source one of them
5. new-service.sh refresh — emit current-generation everything
