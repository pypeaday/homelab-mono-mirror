# Home Assistant upgrade plan — 2025.8.3 → 2026.12.x

Compiled 2026-12-22 from a full breaking-change scan of all 16 intervening releases
(2025.9 → 2026.12) filtered against the live instance inventory, plus live-system recon.
Target: **2026.12.2 or later** (2026.12.2 patches critical orjson JSON vulnerabilities —
relevant because this instance is internet-exposed).

## Instance facts (live recon)

- HAOS VM on ghost (libvirt, `haos_ova-8.2.qcow2` at `/tank/encrypted/vms/homeassistant/`),
  HAOS **8.2**, supervisor **2025.08.3**, core **2025.8.3**
- Rollback mechanics confirmed: nic has zfs `snapshot`/`rollback` delegation on tank and
  `virsh` access — pre-upgrade zfs snapshot of the VM disk is unprivileged
- Update channel is capped: OS offers only 8.2→8.5, core/supervisor show no updates at all.
  Old supervisor filters what it doesn't understand → upgrade needs the `ha` CLI
  (Terminal & SSH addon is installed but not listening on :22; Studio Code Server addon
  also installed). Access path must be established before upgrade day
- Long-lived token does NOT reach `/api/hassio/` — addon/supervisor ops need CLI/console
- Addons ("Apps"): tailscale, mosquitto broker, terminal-ssh, studio-code-server,
  node-red (19.0.2!), glances — each needs its own update pass
- HACS custom components: frigate integration **v5.11.0** (v5.15.7 pending),
  ui-lovelace-minimalist **v1.3.10** (v1.5.10 pending — fragile across frontend jumps),
  advanced-camera-card, dracula theme
- Frigate server itself is 0.14.1 (latest 0.18.4) — server upgrade is OUT of scope here,
  but integration-version compat with the old server must be verified before bumping it
- `http` yaml has `use_x_forwarded_for` + `trusted_proxies: [192.168.1.9]` for traefik —
  MUST survive the 2026.8 yaml→UI migration (verify, see below)

## The big three functional risks

1. **Presence/zone semantics — Family Clock blast radius**
   - 2025.11: person/device_tracker states report zone *friendly names*, not object IDs
     (`School` not `kids_school`). Family Clock automations 1780820000001/2 must be audited.
   - 2026.7: a person can now count in multiple zones at once; tracker state = smallest
     containing zone (not nearest-center); person entities no longer report home lat/long
     from scanner presence; new `in_zones` attribute. Zone-count/person-state logic review.
   - Combined: the Family Clock needs a post-upgrade verification pass and likely edits.
2. **2026.3 light color_temp** — mireds fully removed from `light.turn_on` and state attrs.
   Grep automations/scripts/templates/dashboards for `color_temp`, `min_mireds`, `max_mireds`,
   convert to `color_temp_kelvin` etc. Hits all ZHA lights.
3. **2026.11 auth network check** — on non-local addresses (explicitly including tailscale
   100.64.0.0/10) scheme/host/port must match what HA sees or login fails "Invalid client id".
   Traefik-fronted domain access is fine (trusted proxies); direct tailscale-IP access may break.

## Pre-upgrade audit checklist (greps against config, mostly zero-risk)

- [ ] `color_temp`/`min_mireds`/`max_mireds` in automations, scripts, templates, dashboards → kelvin (2026.3)
- [ ] Legacy per-platform `template:` syntax (`sensor:` platform-keys style) — removed in 2026.6; migrate to modern `template:` syntax FIRST
- [ ] person/device_tracker state comparisons against zone object IDs (2025.11) — Family Clock automations especially
- [ ] `target: label:` in automations — config/diagnostic entities now included (2025.10)
- [ ] ZHA cover attrs `target_lift_position`/`target_tilt_position` — removed (2025.10)
- [ ] webhook triggers `local_only` must be literal boolean (2026.5)
- [ ] `hassio.*` actions in automations now raise — add `continue_on_error: true` where relied on (2026.5)
- [ ] manual MQTT yaml `object_id` → `default_entity_id` (2026.4); MQTT entities needing device links need `unique_id` (2026.11)
- [ ] yaml state conditions using `for:` + attribute/list/other-entity combos — now invalid (2026.10)
- [ ] sun/calendar yaml triggers with `offset` but no `offset_type` — sign semantics flip (2026.11)
- [ ] alert card `color:` → `alert_color:` in dashboards (2026.11)
- [ ] legacy `platform: telegram` notify yaml — removed (2026.11) [confirm-only, probably unused]
- [ ] `issues()` template usage — now returns active only (2025.12)
- [ ] non-normalized usernames (uppercase/spaces) — normalize if repaired (2026.10)
- [ ] go2rtc debug UI needs user/pass if enabled (2025.12)
- [ ] Wall tablets/kiosk devices: frontend needs Chrome 67+/Safari 15.4+/Firefox 98+ (2026.11) — CHECK the actual wall hardware
- [ ] Node-RED: inventory active flows (recon item — which automations live there vs HA?)
- [ ] frigate integration v5.15.x compat with frigate server 0.14.1 — check BEFORE bumping;
      2026.12 makes old config-flow string-type returns TypeError, so too-old is also bad
- [ ] Backup encryption key — confirm saved (backup settings surface it now)


## Audit results — COMPLETED 2026-12-22 (config pulled live via generated backup)

Method: generated a config+addons backup through the websocket API, downloaded, extracted,
greped everything. Artifact: backup `pre-upgrade-audit` (30MB, no database) also left on
the host as an extra restore point.

### CLEAN — verified zero hits, no action needed
- `color_temp`/mireds: zero occurrences in all 19 automations, scripts, and all dashboards
- Legacy template syntax: none anywhere
- `target: label:`, ZHA cover attrs, webhook `local_only`, `hassio.*` actions, `issues()`,
  telegram platforms, `persistent_notification` triggers, yaml sun offsets, alert cards,
  yaml state-condition `for:` combos: all zero hits
- MQTT: zero yaml entities (fully discovery-based via mosquitto addon) — object_id/unique_id
  items are n/a
- Usernames `nic`/`kassia` already lowercase-normalized (2026.10 clean) AND match authentik
  usernames exactly — ideal for post-upgrade OIDC linking
- configuration.yaml is 32 lines total — no mqtt/recorder/zha custom sections

### MINOR — noted, not blockers
- 3 automations read `friendly_name` in templates (zigbee battery/digest, cameras-offline) —
  soft deprecation path in 2026.11; works through the jump, review after
- `notify` yaml uses legacy group platform — not flagged in scans but watch repairs post-upgrade
- Zone reality: only TWO zones exist (home, olivet, 100m each, no overlap). Family Clock's
  category states (School/Daycare/etc) mostly can't trigger today — pre-existing quirk, not
  upgrade risk. Clock mirror logic is defensive (unknown→Mortal Peril, else→Away) and already
  compares friendly names — compatible with BOTH the 2025.11 and 2026.7 changes as written
- kassia's phone notify service is commented out in the `all_phones` group — pre-existing

### REMOVALS — status
- **Node-RED: REMOVED 2026-12-22** (was already state=error, zero flows) via supervisor websocket
- UI Lovelace Minimalist + Advanced Camera Card: LEFT IN PLACE — verified fully inert (minimalist never even configured as an integration; camera card only in resources, no dashboard usage). They're js-file dead weight, can't affect the backend upgrade; uninstall post-upgrade or leave
- original notes below:

### (original) REMOVAL CANDIDATES — shrink the blast radius before upgrading
- **Node-RED addon: ZERO flows** — completely unused, don't upgrade it, remove it
- **UI Lovelace Minimalist**: installed but not referenced in ANY dashboard — remove
- **Advanced Camera Card**: installed but only `custom:frigate-card` is actually used
  (one admin-only cameras dashboard) — remove
- alerts.yaml and scenes.yaml both empty — dead includes
- Net custom-component surface after cleanup: frigate integration + frigate card + theme only

### STILL OPEN for upgrade day
- [ ] frigate integration version compat with server 0.14.1 — check BEFORE bumping integration
- [x] CLI access path ESTABLISHED 2026-12-22: Terminal&SSH addon now publishes sshd on 192.168.1.70:22 with key auth. Key: `~/.local/share/devin/ha-upgrade-key` (aurora), password in `ha-ssh-addon-password` same dir. Verified: `ssh -i key root@192.168.1.70` → working `ha` CLI (core/os/supervisor info all answer). Gotcha: the addon hard-requires a non-empty password in options or it enters state=error with empty logs. Also: OS is actually 8.4 per `ha os info` (entity said 8.2).
- [ ] wall tablet browser versions (2026.11 frontend minimums)
- [ ] kassia headsup: first post-upgrade app open may re-auth (token refresh should carry, verify)

## Upgrade sequence (upgrade day)

Order matters — the stale supervisor is why nothing is offered:

1. Establish CLI access: configure/start Terminal & SSH addon or use `virsh console homeassistant`
2. **Snapshots**: zfs snapshot `tank/encrypted/vms/homeassistant` + HA full backup via UI/CLI;
   copy the backup OFF the VM (or confirm the zfs snap covers rollback fully — it does)
3. Pre-upgrade audits above applied or waived
4. Update HACS components first (frigate integration — subject to server-compat check —
   ui-lovelace-minimalist, camera card)
5. `ha supervisor update` → `ha os update` (may step: 8.2→8.5 offered; then later versions
   should appear; keep stepping to current) → `ha core update` to 2026.12.2+
6. Expect LONG first boot: recorder schema-51 migration (2025.11, corrected in 2025.11.2 —
   jumping straight past it gets the fixed version) plus 16 months of chained migrations
7. Update addons: mosquitto, tailscale, terminal-ssh, vscode, node-red (19→20 breaking for
   NR itself — check flow compat), glances
8. Post-upgrade verification:
   - `http` yaml→UI import: confirm `trusted_proxies` + `use_x_forwarded_for` landed in
     Settings→web server BEFORE removing yaml (2026.8) — proxy access depends on it
   - zigbee mesh: lights/locks/switches respond; ZHA group entities moved off coordinator
     device (2026.11); multi-output devices split into child devices (2026.12)
   - Family Clock: all four hands correct, schedule automations fire
   - presence: nic/kassia phone trackers reporting, zone logic sane
   - frigate: camera entities live, alerts fire
   - dashboards render (minimalist survives?), mobile apps connect, kiosk tablets load
   - automations: check for repairs/validation errors in Settings→Repairs
   - HACS → Marketplace migration carried everything over (2026.11)
9. Rollback if wedged: `ha os` / core downgrade is NOT clean — rollback = zfs snapshot
   revert with VM off (`virsh destroy`, zfs rollback, start). Decide the abort window
   up front: if core won't boot or zigbee is dead after 30-60 min of triage, revert.

## After the upgrade lands

- Then batch 6 proper: hass-oidc-auth v1.4.0 (needs HA ≥ 2025.11) — the SSO wiring this
  upgrade unblocks. Linking via temporary `automatic_user_linking` + exact username match.
- Re-baseline homeassistant section of AGENTS.md (version, addon names, Marketplace)
