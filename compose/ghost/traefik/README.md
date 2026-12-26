# Traefik

reverse proxy

Need to make sure to scp the files in private to the server

## git-crawl router (2026-11-09, kanboard #514)

`git-crawl@file` in `private/config.yml` front-runs the docker `git` router on
`git.paynepride.com` for deep-browse paths (`src|commits|commit|blame|raw|
archive|media|find|compare|graph`) and caps them at 6 concurrent via
`inFlightReq` bucketed by `requestHost` — a *global* cap, because AI crawlers
rotate IPs (Alibaba 47.79/47.82 + residential pool) so per-IP limits are
useless. Git protocol (`info/refs`, `git-upload-pack`), `/api`, and repo-home
pages stay uncapped. Deployed by `scp`-ing config.yml only — file provider
hot-reloads, no traefik recreate needed. Same incident: `nic/{strudel,Bolt,
pyforgejo,delightful-forgejo}` (pull-mirrors, pure crawler bait, ~92% of anon
traffic) flipped private via Forgejo API. If crawlers pivot to public original
repos, the next lever is `FORGEJO__service__REQUIRE_SIGNIN_VIEW=true` in the
forgejo compose env (breaks anonymous https clone — LAN box 10.10.1.130 does
clone homelab-mono/notifiq that way and would need a token or ssh).

## config.yml edit mechanics (hard-won 2026-12-21)

`config.yml` is a **single-file bind mount** — the container pins the inode it
started with. Editing mechanics matter:

- **In-place writes hot-reload fine** (`scp` direct to the path, shell
  redirect `cat > config.yml`) — the inode survives, fsnotify fires.
- **`mv`/rename replacement silently breaks everything**: the path gets a new
  inode, the container keeps serving the OLD config forever, and no amount of
  in-place editing helps — the mount pins the dead inode. Symptom: file on the
  host has your change, `traefik` API never shows it.
- Fix (or any doubt): `docker restart traefik` — the mount re-resolves the
  path at start. Verify with `stat -c %i` on host file vs
  `docker exec traefik stat -c %i /etc/traefik/config.yml` — they must match.
- Always `cp config.yml config.yml.backup-$(date +%F)` before editing.

## Source of truth

 in this repo is the canonical copy of the live
 on ghost — mirror every live edit
back here immediately. NOTE:  is gitignored (compose/.gitignore
), so 'safe source' means the working tree only — it is NOT
version-controlled or pushed. 2026-12-21 reconciliation: live and repo copies
verified identical after the authentik forward-auth additions.
