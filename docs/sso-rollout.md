# SSO batch rollout plan

Companion to `docs/sso-options.md` (why authentik) and `compose/ghost/authentik/README.md` (the per-app recipes). Inventory from the live traefik router list, 2026-12-21. "verify" marks mean the capability claim needs checking against the app's current version at wiring time — treat this as a sequencing plan, not gospel.

## Cross-cutting rules

1. **Machine traffic never goes behind forward-auth blindly.** forwardAuth intercepts *every* request on the domain route — API clients that can't do a browser login flow (gotify token posts, transmission RPC, s3 clients, otel ingestion) break silently. Two mitigations: container-to-container traffic over `phantomlink` never traverses the public hostname (so internal service mesh is unaffected), and for genuinely external machine clients we either move the traffic inside or split routes by path.
2. **Local login stays enabled everywhere during rollout.** Rollback = remove one label line (forward-auth) or delete env vars (OIDC). Disable local auth per-app later, deliberately, never for mixed-external apps, never for break-glass infra.
3. **Whitelist replacement is a feature, not a side effect.** Apps currently behind `default-whitelist` are unreachable off-LAN/off-tailscale. forward-auth *replaces* the whitelist for them: same-or-better protection, plus secure access from anywhere. That's a real unlock (arrs, frigate from the phone).
4. **Per-class access, not per-person**: app bindings target `homelab-admins`/`homelab-users` groups. Externals never get authentik accounts (jellyfin/nextcloud local logins stay forever).
5. Every wired app gets the identity-alignment check first: existing account email/username must match what authentik asserts, or first login silently mints a fresh empty account.

## Batch 0 — done

| app | method |
|---|---|
| linkding | OIDC (verified, bookmarks intact) |
| homepage | forward-auth (verified; was wide open before) |
| test-sso canary | forward-auth (whoami — permanent health check) |

## Batch 1 — forward-auth the currently-public no-auth apps ✅ DONE 2026-12-21

All 10 wired and verified (unauth → 302 to authentik). Notes: dashy converted from legacy ansible-nas raw container to managed compose (needs 2g mem — rebuilds bundle at boot); cronicle API consumers may need path-split if anything external uses keys; pinchflat/archivebox/stirlingtools/meme-search deploy through komodo git-link (push first).

These are exposed to the internet today with **no protection at all** (`-` middleware). Fast, mechanical, closes real exposure. One PR-sized chunk of work each, all the same shape.

`audiomass`, `archivebox`, `dashy`, `pinchflat`, `stirlingtools` (verify: stirling-pdf has native OAuth — if enabled, do OIDC instead), `devin-usage`, `cronicle` (verify API-key paths need bypass), `speakr`, `meme-search`, `brainrot` (currently whitelist — include anyway)

## Batch 2 — native OIDC family apps

The daily-use UX win. Each follows the proven linkding recipe. Family bundle bindings (`homelab-users` + `homelab-admins`).

| app | notes |
|---|---|
| karakeep | native OIDC |
| rss (miniflux) | native OIDC |
| audiobookshelf | native OIDC; mobile apps support SSO login |
| grist | native OIDC |
| immich | native OIDC; mobile app handles it; currently whitelist — opens remote access |
| actual / budget | native OIDC (verify exact version support) |
| paperless | native OIDC via django-allauth |
| openwebui | native OIDC; careful: it's the LLM front-end, admin-critical-ish |
| homebox | native OIDC (verify) |
| manyfold | native OIDC (verify) |

## Batch 3 — forward-auth replacing whitelist

Currently LAN/tailscale-only. Value here is *remote access unlock*, security is already adequate. Replace `default-whitelist` with `authentik-forward` (not both — both would mean LAN-only AND login, which defeats the unlock).

`sonarr`, `radarr`, `lidarr`, `readarr`, `audioreadarr`, `bazarr`, `prowlarr`, ~~`frigate`~~ ✅ 2026-12-23 (machine-split: HA repointed to LAN endpoint first), `glances`, `jellystat`, `tdarr`, `transmission`, `searxng`, `code`, `freshrss` (verify: FreshRSS can trust a remote-user header — if so, wire header trust for auto-login instead of double auth), `shotput`, `collie`, `triage`

## Batch 4 — careful wiring (machine traffic or automation-critical)

Each needs a per-app answer for "who else talks to this besides browsers":

| app | the problem |
|---|---|
| gotify | dh-notify and alert scripts POST with tokens from outside docker — forward-auth would 302 them. Either move posters to the internal endpoint or path-split `/message` |
| kanboard | Forgejo webhooks + dh-site automations POST to it; same path-split question |
| pihole | automations + the addprefix middleware weirdness; also single-admin-password app, low value |
| signoz | verify: OSS SSO support is limited/enterprise — fallback is forward-auth batch |
| portainer | native OIDC yes, but break-glass class — keep local admin, wire OIDC alongside |
| komodo | native OIDC yes, same break-glass treatment — this is the thing that deploys everything else |
| minio | console native OIDC; `s3.` API endpoint stays untouched forever |

## Batch 5 — mixed external-user apps ✅ DONE 2026-12-22 (with documented exemptions)

| app | outcome |
|---|---|
| nextcloud | ✅ native OIDC via `user_oidc` app, additive — all 13 users keep password logins. uid mapped to `preferred_username`. Trap: nextcloud's SSRF guard blocked discovery because `auth.paynepride.com` hairpins to a LAN IP — fixed with `allow_local_remote_servers=true` |
| git (forgejo) | ✅ native OIDC, additive. git ssh/https/registry/API tokens untouched. nic's account pre-linked in db |
| jellyfin | **EXEMPT — deliberately no SSO.** TV/streaming clients can't do browser logins ever, so jellyfin credentials must exist regardless; SSO would be a second credential for the family, not a replacement. Already has proper auth — no exposure left behind |
| jellyseerr | **EXEMPT — deliberately no SSO.** Stable 2.7.x has no OIDC (experimental preview-only, maintainer warns against production use). Users authenticate with jellyfin credentials, most aren't in authentik. Revisit if/when OIDC ships stable AND the family lands in authentik |

Decision record (2026-12-22): the wider family uses jellyfin/jellyseerr and does not get authentik accounts. Authentik enrollment is for the inner circle (people who use multiple web apps — nic, kassia). Long-tail single-app or TV-centric users stay on app-local accounts — authentik would add a credential, not remove one.

## Batch 6 — special cases

| app | plan |
|---|---|
| homeassistant | ✅ DONE 2026-12-23 — required HA upgrade to 2026.12.x first (v1.4.0 security-clean release needs ≥ 2025.11). hass-oidc-auth v1.4.0, automatic linking by username. NEVER forward-auth (breaks companion app) |
| authentik itself | done; akadmin break-glass stays local-only, password in Bitwarden |
| dumbledore accounts | nic's admin user in various apps stays local-only everywhere — deliberate break-glass pattern |

## Leave alone

**Public by design**: blog, littlelink, halloween, santa, rr, blantons, luke-and-lunges, dad-can-i-wear-this, snow, soonish, clocks, family, dreams, cal, sermons, scriptorium, gh-star-sorter, gwl-marg-tracker, names, reels, schnese, quadtask.
**Infrastructure/API**: s3, otel, registry, registry-ui, i, cockpit, sentinel/cam-j (already has own auth), stable-diffusion2 (already simple-auth), church-calendar-homepage, affine (verify if even in use), domain-locker, memes, sendbench.

## Suggested order

Batch 1 (close exposure) → batch 2 (family UX win, one app at a time) → batch 5 nextcloud+jellyfin (before family really depends on them) → batch 3/4 as time allows → batch 6 last. One app per wiring session, each ending verified and committed, recipe notes appended to `compose/ghost/authentik/README.md` when an app teaches something new.

## 2026-12-24 audit errata

- Fleet-wide audit (curl every public host unauthenticated + docker label scan): batch 1 missed `brainrot` and `devin-usage` — both were serving the open internet with no middleware at all. Fixed with `authentik-forward@file` labels + redeploy; verified 302→authentik.
- `devin-usage-dashboard` is NOT komodo-managed (hand-deployed from the ghost repo checkout, same shape as authentik pre-adoption). Adoption candidate.
- Family toys (dreams/family/reels/clocks/names/santa/snow/halloween/etc.) are deliberately public — kids can't do SSO. Native-auth apps (audiobookshelf, immich, homebox, etc.) correctly serve their own login pages.
