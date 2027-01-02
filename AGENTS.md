# AGENTS

## Plain-compose operating model (2026-12-29)

- Komodo is retired. Do not start `komodo-core`, `komodo-periphery`, or `komodo-mongo`; do not use `km` or `scripts/komodo-env.py`. Ghost core/periphery/mongo and the aurora/ghost-vault periphery agents are stopped. No Komodo data was deleted.
- The old Komodo clone tree under `/tank/encrypted/docker/komodo-zfs/periphery/` is rollback/reference material only. The retirement archive at `/tank/encrypted/docker/komodo-zfs/retirement-archive-2026-12-29/` copies the legacy root-disk key volumes into ZFS.
- Source of truth is `homelab-mono` `main`. The operational checkout on ghost is `/home/nic/homelab-mono`. Normal deploy shape: commit and push, then `ssh ghost 'cd /home/nic/homelab-mono && git pull && cd compose/ghost/<service> && docker compose up -d'`. Edge infrastructure can live under `infrastructure/<domain>/`; `notifiq-edge` is the example.
- Secrets live in `/tank/encrypted/docker/compose-env-zfs/<service>/.env`, mode `0600`. Each compose directory has a symlink named `.env` to that file so Compose reads it normally. Do not replace the symlink with a regular file. Use `scripts/compose-env.py` for `keys`, `set`, `copy`, and `unset`; it preserves the symlink and never prints values. `.env.example` files document shape only.
- Preserve compose project names. Legacy `.env` files can carry `COMPOSE_PROJECT_NAME`; `temporalio` intentionally renders project `temporal`. A wrong project name creates parallel containers and volumes.
- Judge adoption with `docker compose ps -a` from the canonical directory, not only the container's `com.docker.compose.project.config_files` label. Adopted containers can retain the old Komodo path in that label until their next recreate.
- Stopped containers ending `20261229-komodo-exit` are rollback artifacts. Do not delete them, Komodo volumes, or the Komodo clone tree without explicit user approval.
- The migration ledger is `docs/komodo-exit-log.tsv`. Babyblue and miix were unreachable during retirement, so a Komodo periphery there is unproven rather than known-absent.

## Homepage deployment facts

- `compose/ghost/homepage/` is the repo source of truth, but the running
  container mounts the ghost mirror at
  `/tank/encrypted/nas/code/homelab-compose/ghost/homepage/config`.
- Targeted config deploy: copy the changed file with
  `scp compose/ghost/homepage/config/<file> ghost:/tank/encrypted/nas/code/homelab-compose/ghost/homepage/config/`
  then `ssh ghost 'docker restart homepage'`. Traefik can return a brief 404
  while the container is `health: starting`; verify container health before
  treating it as a regression.
- The Devin Usage tile uses Homepage's `customapi` widget against
  `http://devin-usage-dashboard/data/summary.json` over the shared `phantomlink`
  Docker network. It links out to `https://devin-usage.paynepride.com`.

## Home Assistant operations

- Live Home Assistant is authoritative: `http://100.92.64.94:8123` (HA OS VM on `ghost`). Do not trust stale copied config in this repo when it conflicts with live state.
- Long-lived API work uses the token file at `/home/nic/.local/share/devin/homeassistant-mcp-token`. It is a deliberately created long-lived token, local-only, mode `0600`, and must never be committed or printed.
- Devin MCP access is configured in `.devin/mcp_config.json` through `mcp-remote` stdio because Devin's direct legacy-SSE client fails against this HA version. The Authorization header lives in `/home/nic/.local/share/devin/homeassistant-mcp-headers`, also local-only.
- HA currently exposes only the small Assist MCP toolset. Use direct REST/WebSocket API for inventory, dashboards, automations, and registry work.
- Lovelace writes are reversible through websocket command `lovelace/config/save`; camera dashboard uses `url_path: dashboard-cameras`.
- Automation writes use `POST /api/config/automation/config/{id}`. Existing IDs and configs are backed up under `backups/homeassistant/`.

## 2026-11-27 HA rebuild facts

- Zigbee is ZHA, not Zigbee2MQTT. No `zigbee2mqtt/` MQTT topics were present.
- Frigate is old (`0.14.1`) but working; live MQTT is enabled. Camera alerting uses the SgtBatten Frigate blueprint.
- Front-door alerts were split: person alerts are critical/high signal; vehicle alerts are non-critical, once per event, longer cooldown.
- Zigbee confidence uses batteries plus freshness of real telemetry. State-only switches are not valid freshness signals because unchanged states do not prove a device is reporting.
- `https://homeassistant.paynepride.com` is fixed and verified: root returns the HA UI, authenticated `/api/` returns 200, and `/api/websocket` completes `auth_ok`.
- HA reverse-proxy trust is deliberately narrow: `/config/configuration.yaml` has `http.use_x_forwarded_for: true` and trusts only `192.168.1.9` (`ghost` LAN / Traefik host-network source). HA config backup before the edit: `/config/configuration.yaml.backup-2026-11-27` inside the HA VM.
- Traefik routes `homeassistant.paynepride.com` to `http://192.168.1.70:8123` (HA LAN IP), not the tailnet IP, so the proxy source IP is deterministic. Live file backup on `ghost`: `/tank/encrypted/docker/traefik/config.yml.backup-2026-11-27`.
- Token-file gotcha: `homeassistant-mcp-token` must contain the bare JWT only. `homeassistant-mcp-headers` must contain exactly one `Bearer ` prefix in the Authorization line.


## 2026-12-06 Family Clock

- Sidebar dashboard `Family Clock` (`/family-clock`) is a categorical Weasley-clock style view. It intentionally shows categories, not exact GPS positions.
- Adult clock hands mirror `person.nicholas` and `person.kassia` through automations `1780820000001` and `1780820000002`. Recognized zone/category states are `Home`, `School`, `Daycare`, `Activity`, `With Family`, `Errands`, `Work`, `Olivet`, and `Mortal Peril`; other non-home states become `Away`; unavailable/unknown phone states become `Mortal Peril`.
- Kids use `input_select.family_child_one_location` and `input_select.family_child_two_location`. Their visible clock labels come from editable `input_text.family_child_*_name` helpers, so renaming those helpers updates the dashboard without editing Lovelace.
- Kid school schedules use `input_datetime.family_child_*_school_start/end` plus `input_boolean.family_child_*_schedule_enabled`. Default placeholder times are 08:00–15:00 and both schedules are disabled until real times are entered. Schedule automations are `1780820000003` and `1780820000004`; they self-correct every 15 minutes and on HA startup.
- Dashboard generator: `node scripts/homeassistant-family-clock-dashboard.mjs`. It uses the local HA token file and rewrites only the `family-clock` Lovelace dashboard.
- Final dashboard/automation backups are in `backups/homeassistant/2026-12-06-family-clock/`; the pre-change websocket backup is `websocket-backup.json` in the same directory.

## 2026-12-13 SigNoz memory incident pointer

- Repeated ghost `Host swap thrashing` pages were real swap I/O, not stale swap occupancy. The leading chain was ClickHouse hitting its memory cap under merge load, OTel collector export retries backing up at its own memory cap, and both containers being allowed to swap because `memswap_limit` was not equal to their memory limits. Detailed evidence and containment notes are in `compose/ghost/observability/README.md`.
- Alert-triage noise caveat: CPU-only Ollama often exceeds the 30s LLM timeout, so triage fails open to notify; `digest_on_refire` also does not suppress flapping fire/resolve pairs because resolution clears the dedupe marker.

## 2026-12-21 aurora backup recovery facts

- Nightly restic backups of aurora `/home/nic` run through user timer `nas-backup.timer` and the compose stack in `dataops/systemd/restic-docker-compose/`; the snapshot root inside restic is `/source`.
- Restore runbook: `docs/runbooks/aurora-restic-restore.md`. Read it before touching backup recovery, restic credentials, ghost-vault key loading, or a boot-disk replacement.
- The restic password was rotated on 2026-12-21. Bitwarden is the intended external escrow; never print or commit the password, SSH private keys, or ZFS raw key.
- ghost-vault holds a replicated repository, but `tank/encrypted/nas/nic-home` is a separate ZFS encryption root there and is normally key-unavailable. Recovery requires the ZFS raw key from the Bitwarden recovery bundle, then `zfs load-key -L file:///... tank/encrypted/nas/nic-home` and a sudo-enabled mount.
- `backup-and-prune.sh` now refuses to back up if project/secret-bearing paths are missing. `scripts/backup-verify.sh` performs `restic check`, checksum-verified subset restores, and a 24-hour freshness check.
- Archify backup diagrams live in `plans/archify/`: `backup-topology.html` (copy hierarchy), `backup-operations.html` (nightly write/verify/alert loop), and `backup-recovery.html` (ghost-first restore decision path). Editable candidates are the sibling `*.candidate.json` files.
- Regenerate all three backup diagrams with `plans/archify/regenerate.sh`; it sets the aurora-specific Archify browser/Git evidence environment and writes validation receipts under ignored `.archify/`.
- Archify validation sidecars in `plans/archify/` are generated evidence, not source, and are intentionally gitignored.

## 2026-12-21 ghost backup facts

- ghost's root disk is ext4 on `/dev/nvme0n1p2` and is **not backed up**. `/tank`, `/harbor`, and `/frigate-media` are separate ZFS pools; do not assume anything under ghost `/home/nic` or `/etc` is protected by the tank replication design.
- `/home/nic/.zfs.tank.key` is the single critical raw ZFS key. On 2026-12-21 it dry-run-verified against all tested ghost/harbor/ghost-vault encryption roots, including vault `tank/encrypted`, `docker`, `nas`, and `vms`. Losing it makes the encrypted replicas unusable even when the disks survive. It must stay out of git/chat and belongs in the Bitwarden recovery bundle.
- Harbor replication is push from ghost every even hour and recursively covers most of `tank/encrypted`, explicitly excluding `nas/sentinel-j` and `nas/documents/paperless/consume`. It is a same-chassis copy, not disaster protection.
- ghost-vault replication is pull every odd hour and uses a manual per-dataset list. It covers the docker parent/control data, most critical NAS datasets, `nas/nic-home`, and `vms/homeassistant`; it does **not** cover `nas/media`, `nas/media/reels`, `nas/sentinel-j`, `frigate-media`, `travel-media`, `ubuntu22-sandbox`, `win10`, `family-board-zfs`, or `ci-verify`. `family-board-zfs` is coverage drift rather than an intentional size exclusion.
- Vault snapshots had exact source GUID matches on 2026-12-21, so replication is bit-preserving and fresh. The unproven step is still a privileged decrypt+mount+read on ghost-vault; keys are normally unavailable there by design.
- Production `tank` currently reports one permanent data error. Unprivileged `zpool status -v tank` cannot list the affected file; use `ssh ghost -t 'sudo zpool status -v tank'` before clearing or repairing anything.
- Some application backups exist and were validated: Komodo writes daily gzip backups under `komodo-zfs/backups`; Immich writes current `immich-db-backup-*.sql.gz`; the latest Notifiq SQLite backup passed `PRAGMA integrity_check`. Most other Postgres/MariaDB/Mongo/ClickHouse data relies on crash-consistent ZFS snapshots rather than logical dumps. Paperless and Nextcloud are split across multiple datasets, so even simultaneous-looking snapshots are not one atomic application backup.
- Root-disk-only state needing explicit backup or relocation includes `notifiq` named volume plus `~/notifiq-backups`, several `.env` files, crontab, libvirt XML/network definitions, SSH keys, and `.zfs.tank.key`. The `komodo_keys` risk is retired: those keys were copied into `komodo-zfs/retirement-archive-2026-12-29/` on 2026-12-29, and the ghost `~/homelab-mono` checkout was fast-forwarded to `origin/main`. The ghost-only `vocal-remover` branch risk is retired: the service was decommissioned 2027-01-01 and its git bundle/config were archived at `/tank/encrypted/docker/service-archives/olivet-youtube-watcher-2027-01-01/`.
- `zfs-metrics.sh` monitors sanoid/pool health but not vault dataset coverage drift. New child datasets are not automatically included in ghost-vault replication.

## Remote compose gotcha (2026-12-22)

`docker --context ghost compose up` resolves relative bind-mount sources on
**ghost**, not locally — a missing source makes Docker silently autocreate a
root-owned directory there, and the container then dies on IsADirectoryError.
Fleet rule: every bind mount in ghost compose files uses absolute `/tank/...`
paths (config, secrets, data). Never `./` paths. Deploys that only recreate
containers (mem_limit, env changes) need no `--build`.

## 2026-12-23 HA upgrade to 2026.12.3 + OIDC facts

- HA upgraded 2025.8.3 → 2026.12.3 (core), HAOS 8.4 → 18.3, supervisor 2026.12.4. The capped-update-channel mystery: the old supervisor hides core/OS versions incompatible with the running OS — escape requires the HAOS stepping-stone chain (`hassos-upgrade` map in version feed; explicit `ha os update --version X` per stone). Full plan/audit in `docs/homeassistant-upgrade-plan.md`.
- CLI access: Terminal&SSH addon publishes sshd on the VM LAN `:22`, key-only. Key at `~/.local/share/devin/ha-upgrade-key` (password in `ha-ssh-addon-password` same dir). Gotcha: the addon enters state=error with empty logs if `password` option is empty — it must be set even for key-only use. The addon mounts `/config` — file-level config access without HACS UI. The core_ssh 9.8.1→9.19.0 update fails with blank errors (both CLI and API) as of 2026-12-23 — unresolved, addon still works.
- OIDC live since 2026-12-23: hass-oidc-auth v1.4.0 (manual zip install into `/config/custom_components/auth_oidc` via ssh addon), authentik provider `homeassistant-oidc` (public client + PKCE, callbacks registered for domain + LAN IP + tailnet IP). yaml block `auth_oidc:` in configuration.yaml. `features.automatic_user_linking: true` is TEMPORARILY enabled for first-login linking by exact username match (nic linked, verified) — disable it after kassia's first OIDC login, then `ha core restart`. Password login remains as fallback everywhere.
- Automatic backups now configured: daily, keep 7, all addons + database, encrypted — key at `~/.local/share/devin/ha-backup-encryption-key`. `automatic_backups_configured` reads false in the API even when working — trust `next_automatic_backup` instead.
- The 2026.x entity-naming/device-tracker/zones semantic changes landed without breakage here: family clock automations already compared friendly names and are defensively written. Zone inventory is only home+olivet (no overlap risk).
- Kassia presence warmup: her tracker only pushes when the phone checks in — if `person.kassia` stays unknown hours after an upgrade/restart, she needs to open the HA app once.

## 2026-12-23 cleanup batch facts

- signoz-otel-collector config is NOT deployed from the repo: it bind-mounts `/tank/encrypted/docker/signoz-zfs/config/otel-collector-config.yaml` directly. Edit the live file there (backup first) + restart the container; mirror the change into `compose/ghost/observability/otel-collector-config.yaml` to limit drift.
- grist fully torn down (komodo stack, containers, data, repo, authentik app+provider, homepage tile, uptime probe).
- Historical Komodo teardown fact: the API sequence was `execute/DestroyStack` then write-side `POST /write {"type":"DeleteStack","params":{"stack":"<id>"}}`. Komodo is retired as of 2026-12-29; use this only if the database is ever temporarily revived for archaeology. Current teardown order is compose removal → homepage tile → authentik app/provider → uptime probe → data volume (last, deliberate — it survives under ZFS snapshots unless explicitly removed).
- authentik is plain-compose managed as of 2026-12-29: edit the repo, pull `/home/nic/homelab-mono` on ghost, then run `docker compose up -d` in `compose/ghost/authentik`.

## 2026-12-23 frigate 0.14.1 → 0.18.4 upgrade facts

- Direct jump supported: config + sqlite migrations chain automatically on first boot (0.14→0.15→0.16→0.17→0.18 in seconds). No stepping stones needed.
- Rollback requires restoring BOTH `frigate.db` and `config.yml` — db migrations are one-way. Pre-upgrade file-level backup lives at `/tank/encrypted/docker/frigate-backup-pre018` on ghost (frigate config has no dedicated zfs dataset; it sits in the docker parent — the frigate-media pool is separate and untouched by upgrades).
- Required manual edit: `preset-record-generic-audio-copy` → `-aac` (ffmpeg semantic change). Config edits happen in `/tank/encrypted/docker/frigate/config.yml` on ghost — it is NOT in the repo.
- `auth.enabled: false` is deliberate: frigate's UI is only reachable through the authentik forward-auth wall (traefik → port 5000, which is unauthenticated by design anyway) or LAN-direct. No double login.
- nginx 502 `/auth` noise in the first boot seconds is startup ordering, not a problem.
- Coral PCIe works unchanged on 0.18.4 (host gasket driver, /dev/apex_0); inference ~6.4ms verified.
- HA integration v5.16 compatible; it talks to `http://192.168.1.9:5000` LAN-direct (machine-split), domain is SSO-walled for humans.

## 2026-12-23 frigate YOLOv9 experiment (in progress)

- Config now has a `model:` block running the community dbro v1.0 coral model (`yolov9-s-relu6-best_320_int8_edgetpu.tflite` in `/config/model_cache`, `labels-coco17.txt` in `/config`) with `model_type: yolo-generic`. Frigate 0.17+ supports this natively — no custom plugin. Do NOT use dbro v2.x tflite models: they need a custom detector plugin not in official frigate (v2 ONNX models are for openvino/rocm only).
- Baseline before switch: mobiledet 6.27ms inference, ~25 detections/sec typical load. After: 8.71ms, zero skipped frames. Coral is single-instance — watch `skipped_fps` if load grows.
- Labelmap is 17 COCO classes; person/car/cat all present (everything tracked here).
- Rollback: remove the `model:` block from config.yml on ghost + restart frigate — mobiledet is the built-in default.
- Decision pending: keep-or-revert after a few days of alert-quality comparison.

## 2026-12-27 authentik session duration

- `default-authentication-login` stage now has `session_duration = days=30` (was `seconds=0` = browser-lifetime). Browser-lifetime cookies die every time mobile OSes kill the browser — the cause of constant phone re-logins. Change applied via Django shell in authentik-worker-1 (authentik admin UI: Flows → default-authentication-flow → Stage bindings → user login stage). Network/GeoIP binding both off — wifi/cellular switching does not invalidate sessions.

## 2026-12-28 scriptorium-dev review deployment

- `scriptorium-dev.paynepride.com` is a temporary public review deployment for scriptorium swarm integration, pinned to immutable image tag `swarm-0139241`. It must stay isolated from production `scriptorium-zfs`; its data lives only in `tank/encrypted/docker/scriptorium-dev-zfs`.
- SSO decision is deliberately public edge + application auth because Authentik forward-auth would break public share links and public `/hymns/` pages, both part of the review surface. Details live in `compose/ghost/scriptorium-dev/README.md`.
- `REGISTRATION_OPEN=false` disables both sign-up and `/api/guest` in scriptorium — do not document closed-registration review access as "use the guest workspace." Because the user needed Try-it-first guest access, the temporary dev instance now runs `REGISTRATION_OPEN=true`; no SMTP means normal signups cannot verify, but the public guest endpoint is open. A manually provisioned verified account holds the seeded review library; local-only credentials are at `~/.local/share/devin/scriptorium-dev-review-credentials` (mode 0600).
- Semantic search on dev uses the existing self-hosted `ollama` container over the shared `phantomlink` network with `nomic-embed-text`; no extra embeddings sidecar and no hosted provider. `ESV_API_KEY` was copied from the production host-local `.env` into the dev host-local `.env` so the ESV picker matches production.
- Production scriptorium semantic search is also enabled through the same self-hosted `ollama`/`nomic-embed-text` path since the 2026-12-28 swarm rollout; no hosted embeddings provider. Its nonsecret env shape belongs in `compose/ghost/scriptorium/.env.example`, secrets only in host-local `.env` files.
- `scripts/provision-service.py` now converges zfs mount state separately from `zfs create`: `zfs create` can create a dataset yet exit nonzero when unprivileged auto-mount is denied, and a later idempotent rerun used to skip mounting because the dataset already existed.

## Review deployments

- Temporary branch review instances use `docs/review-deployments.md` and the `homelab-review-deployment` skill. That path owns immutable image provenance, isolated ZFS infrastructure, exposure decisions, `scripts/compose-env.py` environment handling, seeding rules, verification, and teardown. `scriptorium-dev` is the canonical example.

## 2026-12-28 aurora memory/swap exhaustion facts

- Root cause chain: aurora swap (zram 8.4G + /var/swapfile 16.7G) was 100% full, ~20G of it abandoned tmpfs debris in /tmp (agent caches/worktrees, days-weeks old). The nightly restic backup (~1GB/s reads for 2.5h, full priority) then forced mass reclaim: iowait 62-86%, load peak 932, D-state pileups — matching the Host I/O wait / swap thrash / blocked-task alert windows exactly.
- /tmp on aurora is a 32G tmpfs backed by swap+RAM — agent debris there is memory pressure, not disk usage. `VmSwap` per-process totals do NOT count swapped tmpfs; a gap between swap-used and sum(VmSwap) means tmpfs/shmem.
- Fix shipped: `backup-and-prune.sh` re-execs itself under `ionice -c3 nice -n 19` (script is bind-mounted live into the container — no redeploy). systemd-level Nice on nas-backup.service would NOT work: docker spawns the restic process outside the unit's process tree.
- Devin session memory tax on aurora: ~500-700MB per live session (devin + signoz-mcp + serena + MCP containers). Reaping finished herdr sessions via `~/.config/herdr-app/scripts/close_finished.py --all-safe --apply` is verified safe; sessions remain resumable. MCP containers are `--rm` and die with their session — no separate cleanup needed.
- Kernel OOMs observed pre-cleanup: firefox (Dec 27), llama-server 2× at ~8.7G. systemd-oomd runs but has no ManagedOOM policy configured, so it never acts.
