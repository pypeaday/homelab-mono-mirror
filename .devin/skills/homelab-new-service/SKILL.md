---
name: homelab-new-service
description: Provision a new app into the homelab along the golden path — scripted mechanics (zfs dataset, sanoid, replication) plus conversational decisions (SSO mode, secrets, deploy verification). Use whenever the user wants to add, deploy, or scaffold a new service or app on ghost.
---

# homelab-new-service

Use when the user wants to add/deploy a new app or service to the homelab, or asks how to. Orchestrates the golden path: mechanics are scripted, decisions are conversational.

For a temporary branch review instance, use the `homelab-review-deployment` skill and `docs/review-deployments.md` instead.

## Step 1 — mechanics (scripted, idempotent, passwordless)

```
python3 scripts/provision-service.py <name> [--port N]
```

Creates: compose scaffold, zfs dataset (mounted), sanoid registration (snapshots + automatic harbor replication), ghost-vault replication entry, services.csv row. Safe to re-run — every step skips what exists. Requires the sudoers rule `/etc/sudoers.d/zfs-mount-nic` on ghost (installed 2026-12-26) for the mount step.

## Step 2 — decisions (conversational)

Then walk these with the user, in order — do not skip the SSO one:

1. **Image + secrets** — fill compose `image:`, write env secrets into the host-local `.env` on ghost with `scripts/compose-env.py` (never the repo)
2. **SSO mode — always deliberate.** Ask if not obvious:
   - forward-auth: uncomment middleware lines in compose, add outpost router pair (copy from `compose/ghost/frigate/docker-compose.yml`), create proxy provider + application in authentik (forward_single, groups bound)
   - native OIDC: create oauth2 provider + application in authentik, wire app side — per-app recipes in `compose/ghost/authentik/README.md`
   - deliberate public (family toys): write the reason in the service README so the next audit doesn't flag it
3. **Deploy**: commit and push the compose change, then `ssh ghost 'cd /home/nic/homelab-mono && git pull && cd compose/ghost/<name> && docker compose up -d'` — verify real Docker state after; compose does not rebuild images merely because a Dockerfile changed
4. **Verify**: `curl -sk -o /dev/null -w "%{http_code}" https://<name>.paynepride.com` — 302 = walled, 200 = deliberate-public or mistake
5. **Optional**: uptime probe + homepage tile (manual dual-writes — golden-path.md steps 10)

## Teardown

Order matters: stop/remove the compose service deliberately → revert zfs-ops lines (sanoid.conf + syncoid-replication.sh, commit+push, `git pull` on ghost-vault) → `ssh ghost 'sudo -n zfs unmount <dataset> && zfs destroy -r <dataset>'` → remove compose dir + csv row. Confirm data disposal with the user first — always.

Reference: `docs/golden-path.md` for the full pathway and variance map.
