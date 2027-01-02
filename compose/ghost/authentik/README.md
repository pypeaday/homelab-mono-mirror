# authentik — homelab SSO

IdP for all `*.paynepride.com` apps, deployed 2026-12-21. Decision report: `docs/sso-options.md`.

## Stack facts

- Deployment is plain Docker Compose since 2026-12-29: edit the repo, pull `/home/nic/homelab-mono` on ghost, then run `docker compose up -d` in `compose/ghost/authentik`. Komodo-specific recipes later in this file are historical unless marked otherwise.
- 3 containers: `authentik-server-1` (web), `authentik-worker-1`, `authentik-postgresql-1`; ~500 MiB total.
- Public: `https://auth.paynepride.com` (traefik labels). Host port **9009**→9000 because **9000 is minio** — 9009 is the stable forward-auth target for later.
- Data: `/tank/encrypted/docker/authentik-zfs/{database,data,certs,custom-templates}`.
- Secrets in `compose/ghost/authentik/.env` (gitignored): `AUTHENTIK_BOOTSTRAP_TOKEN` = akadmin API token used for all automation; akadmin password = break-glass (should live in Bitwarden).
- Users are type `internal` — `external` users hit "Interface can only be accessed by internal users" at the root URL and can't use the app library or self-service settings. The enrollment flow was patched to create internal users (the minimal blueprint defaults to external).
- Groups: `homelab-admins` (nic), `homelab-users`. App access = group binding on the application; once any binding exists, unbound users are denied.
- No SMTP in the homelab — invitations are copy/paste links (`Directory > Invitations` or API), not emails.

## Per-app OIDC recipe (proven with linkding)

1. **Align identity first**: set the app account's email (or username, depending on the app's match rule) to what authentik asserts (`nic.payne@pm.me`). If you skip this, first SSO login silently creates a new empty account. linkding matches on the email *field* (mozilla-django-oidc default).
2. **Create provider** `POST /api/v3/providers/oauth2/` — required: `authorization_flow`, `invalidation_flow`, `signing_key`, `redirect_uris` (strict, exact callback), `property_mappings` (the 3 default OAuth mappings: email/openid/profile).
   - **GOTCHA: the API does not default `grant_types`** — the UI does. Empty list = every authorize request fails with `invalid_request` / "Invalid grant_type for provider" and the app loops back to its login page. Always send `"grant_types": ["authorization_code", "refresh_token"]`.
   - `issuer_mode: per_provider`, `sub_mode: hashed_user_id`.
3. **Create application** `POST /api/v3/core/applications/` with `provider` + slug; bind access group via `POST /api/v3/policies/bindings/` `{target: app-pk, group: group-pk}`.
4. **Endpoints**: read them from the live discovery doc `https://auth.paynepride.com/application/o/<slug>/.well-known/openid-configuration` — never hand-write them.
5. **Wire the app**. Env lives in the service's host-local `.env` on ghost, not the repo. Use `scripts/compose-env.py` to inspect, set, or copy keys without printing values, then redeploy with `ssh ghost 'cd /home/nic/homelab-mono/compose/ghost/<service> && docker compose up -d'`.
6. **Verify**: login page shows SSO button → 302 chain reaches `/application/o/authorize/` → after login, check the app did NOT create a duplicate user before declaring done. Keep the local password form enabled during rollout; disable per-app later if wanted.

## Bootstrap token usage

```bash
cd compose/ghost/authentik
TOKEN=$(grep AUTHENTIK_BOOTSTRAP_TOKEN .env | cut -d= -f2)
curl -H "Authorization: Bearer $TOKEN" https://auth.paynepride.com/api/v3/...
```

Never echo secrets; stash per-app client creds in gitignored local files mode 0600 when needed mid-flow.

## Forward-auth recipe (proven with test-sso whoami canary, 2026-12-21)

For apps that don't speak OIDC (*arrs, frigate, gotify, homepage...). One-time infra is DONE; per-app work is labels + one API call.

**One-time infra (already live):**
- `authentik-forward@file` middleware in traefik `config.yml`: forwardAuth to `http://127.0.0.1:9009/outpost.goauthentik.io/auth/traefik`, `trustForwardHeader: true`, `authResponseHeaders` = the full `X-authentik-*` list from the official traefik guide.
- `authentik-outpost@file` service in traefik `config.yml`: loadBalancer to `http://127.0.0.1:9009` (the embedded outpost in authentik-server — no separate proxy container needed).
- Canary: `test-sso.paynepride.com` (whoami container in this compose) — if you can log in there and see `X-Authentik-Email` in the echoed headers, the whole chain is healthy.

**Per-app steps:**
1. `POST /api/v3/providers/proxy/` — `{name, authorization_flow, invalidation_flow, external_host: "https://<app>.paynepride.com", mode: "forward_single"}`. (`forward_domain` mode exists for covering all `*.paynepride.com` in one object but loses per-app access control — chose per-app deliberately.)
2. `POST /api/v3/core/applications/` + group binding, same as the OIDC recipe.
3. `PATCH /api/v3/outposts/instances/<embedded-outpost-pk>/` adding the provider pk to `providers` (embedded outpost id: `ea9fdbff-8da4-4343-824a-65ecbc21b04c`).
4. App container labels (pattern in this compose's whoami service):
   - main router gets `middlewares: "authentik-forward@file"` appended to any existing middleware chain
   - second router `<app>-outpost` with rule `Host(`<app>.paynepride.com`) && PathPrefix(`/outpost.goauthentik.io/`)`, `service: "authentik-outpost@file"` — the longer rule wins over the app router automatically, no priority needed.
5. Verify with curl before announcing: unauth hit must 302 to `auth.paynepride.com/application/o/authorize/`.

**Gotchas:**
- Home Assistant must NOT go behind forward-auth (breaks companion app) — use `hass-oidc-auth` later.
- Apps whose own auth can't be disabled: forward-auth is additive, users log in twice unless the app trusts proxy headers (many *arrs support external auth disabling or trusted-proxy auth — check per app).
- The outpost session cookie is per-app-domain in forward_single mode, so each app needs one login — but authentik SSO makes that a zero-click pass-through when already logged in.

## Per-app linking models (learned the hard way)

Apps differ in how SSO first-login connects to existing accounts — verify which model before wiring:

1. **Email/username auto-match** (linkding, karakeep): first SSO login links by matching claim. karakeep needs `OAUTH_ALLOW_DANGEROUS_EMAIL_ACCOUNT_LINKING=true`. Align the local account email to what authentik asserts FIRST or you silently mint a duplicate.
2. **Manual-link only** (miniflux): no auto-matching at all. User must log in with local password → Settings → Authentication → link OIDC. Only then does SSO login work. Unlinked SSO attempts hit `access forbidden` (user creation disabled) — that's expected, not a bug.
3. **Self-service linking page** (jellyfin plugin): same idea, dedicated linking URL.

miniflux specifics (proven 2026-12-21): `OAUTH2_PROVIDER=oidc`, redirect `/oauth2/oidc/callback`, discovery endpoint **without** the `.well-known` suffix (`https://auth.paynepride.com/application/o/miniflux/` — the library appends it). Username comes from `preferred_username` claim. Supports optional admin-role mapping via group claim (not wired yet).

## Fleet-wide fixes

- **`email_verified` claim**: authentik's default email scope mapping hardcodes `"email_verified": False` — breaks apps that require verified emails (audiobookshelf documents this exact failure). Patched to `True` in the default mapping on 2026-12-21. Justified because there's no SMTP in the homelab — verification state is meaningless here. If an upgrade ever reverts it, symptom is apps rejecting logins as "unauthorized".

## audiobookshelf lessons (proven 2026-12-21, painful)

- Config is UI/db-driven (Settings → Authentication), not env. `PATCH /api/auth-settings` exists but needs an admin token.
- **`authOpenIDMatchExistingBy` defaults to null = NO matching** — combined with `authOpenIDAutoRegister` defaulting true, every first OIDC login silently creates a duplicate empty account. Set match to `username` and autoRegister to false BEFORE anyone clicks login. Enum values are the strings `"username"`/`"email"`.
- The match check uses `preferred_username` then `username` claims for username mode; email mode requires `email_verified != false` in claims.
- OIDC link is stored in `users.extraData.authOpenIDSub` — a linked duplicate absorbs the sub and must be DELETED before the real account can match.
- Local login bypass when autoLaunch is on: `/login/?autoLaunch=0`.
- Recovery path (proven): stop container → backup `absdatabase.sqlite` → edit settings JSON blob (`settings` table, key `server-settings`) + reset `users.pash` (bcrypt, cost 8 — ghost python3 has `bcrypt`) → start. Settings are loaded at boot, so db edits require restart. Verify logins via `POST /login` JSON — distinguishes server fault from browser autofill nonsense.
- Redirect URIs: all four (`/auth/openid/callback`, `/auth/openid/mobile-redirect`, plus both under `/audiobookshelf/` prefix).

## Provider creation checklist (hard-won)

When creating an OAuth2/OIDC provider via the API, ALL of these are required or things break downstream:

- `invalidation_flow` — API requires it explicitly
- `grant_types: ["authorization_code","refresh_token"]` — API-created providers otherwise get an empty list and the login loops (linkding bug)
- `signing_key` — set to an RSA certificate (use the same one as linkding, pk 1). **Without it tokens are signed HS256 and apps expecting RS256 reject with "unexpected JWT alg"** (immich bug, fixed 2026-12-21)
- `redirect_uris` — every variant up front; immich needs 4 (web login, user-settings, api oauth mobile-redirect, app.immich:/// custom scheme)


## actual budget lessons (2026-12-21)

- OIDC config can be file-driven: `/data/config.json` with an `openId` block (`discoveryURL` = issuer base URL, `client_id/secret`, `server_hostname`, `authMethod: "openid"`). Survives redeploys since it's in the data volume.
- Migration to multi-user **resets sync generation for all files** — every client loops `file-has-reset` 400s + "syncing has been reset" toast forever until user action. Recovery per file: export first (local browser copy may be AHEAD of server), then re-upload or re-download.
- Multi-user migration creates a nameless owner user owning all files. First OIDC login does NOT merge into it — user matching is `user_name == preferred_username`, so a duplicate empty `nic` gets created. Fix: delete dup, set owner user's user_name to the authentik username (proven db surgery on `server-files/account.sqlite`, backup first).
- First OIDC user becomes admin but NOT server owner if migration already created one.
- Sessions/auth methods live in `account.sqlite` (`sessions`, `auth`, `users`, `files`, `user_access` tables) — all inspectable offline.


## Batch 2 quick-reference per app

- **immich**: system-config REST API (`GET/PUT /api/system-config`); bootstrap api_keys row = sha256(key) base64 digest, permissions `{all}`. Auto-links on email match in code. Redirect URIs: `/auth/login`, `/user-settings`, `/api/oauth/mobile-redirect`, `app.immich:///oauth-callback`.
- **openwebui**: pure env (`OAUTH_CLIENT_ID/SECRET`, `OPENID_PROVIDER_URL` = full .well-known URL, `OAUTH_MERGE_ACCOUNTS_BY_EMAIL=true`, `WEBUI_URL`). Runs on aurora not ghost (compose/babyblue/ai). Redirect: `/oauth/oidc/callback`.
- **paperless**: django-allauth. `PAPERLESS_APPS=allauth.socialaccount.providers.openid_connect` + `PAPERLESS_SOCIALACCOUNT_PROVIDERS` JSON. Links on verified-email match. Redirect: `/accounts/oidc/<provider_id>/login/callback/`. **Check user emails first** — nic's was protonmail.com vs pm.me mismatch.
- **homebox**: v0.22.1+ for OIDC. `HBOX_OIDC_AUTO_LINK_VERIFIED_EMAIL=true` is the linking flag. **Komodo env gotcha: env vars only reach the container if the compose file references them (`${VAR}`) — komodo writes .env but unused vars never land**; also without that, compose sees no config change and won't recreate. v0.27 requires `HBOX_AUTH_API_KEY_PEPPER` (48-byte b64) or panics.
- **manyfold**: env `OIDC_CLIENT_ID/SECRET/ISSUER/NAME` + `PUBLIC_HOSTNAME` (bare host, REQUIRED for correct redirect — do NOT set PUBLIC_PORT/HTTPS_ONLY for this). Links on verified email match (devise `from_omniauth`). **Email mismatch trap again**: nic's was an alias. Redirect: `/users/auth/openid_connect/callback`. Needs `MULTIUSER=enabled` (was already on).
## Batch 3 forward-auth lessons (2026-12-22)

- **Komodo deploy race**: `deploy-stack` git-pulls at deploy time. Firing deploys before `git push` completes means clones pull the previous commit — deploys report FINISHED SUCCESSFUL but live labels stay stale. Always confirm the push finished first. (Cost one full no-op redeploy wave.)
- **Multi-app compose files**: scripted label edits must match the router by its Host() rule, never first-hit. `media-stack` contains both jellyfin and jellystat — a first-hit edit grabbed jellyfin's commented-out middleware line and nearly wired jellyfin for forward-auth, which would have broken TV clients. jellyfin must NEVER get forward-auth (native clients can't do browser SSO).
- **arrs compose is one file**: sonarr/radarr/lidarr/readarr/audioreadarr/bazarr/prowlarr/tdarr/transmission all live in `compose/ghost/arrs/docker-compose.yml` — 9 apps, one edit wave.
- **alert-triage is not Komodo-managed**: deploys via plain `docker compose` from the ghost-local clone `/home/nic/homelab-mono` on ghost. That clone was ahead of origin with unpushed rules.json commits (root-disk-only risk) — reconciled 2026-12-22: patches applied upstream, ghost clone reset to origin/main, now a clean mirror. Redeploy = `ssh ghost 'cd /home/nic/homelab-mono/compose/ghost/alert-triage && docker compose up -d'` after pulling.
- **File-provider routers**: collie + openwebui live in traefik `config.yml` on ghost (edit in place — never mv/scp-replace, inode gotcha). openwebui's whitelist was dropped entirely rather than forward-authed — it has native OIDC now, so the login page itself is the protection (and dropping the whitelist unlocks remote access).
- Forward-auth labels per app: swap `default-whitelist@file` → `authentik-forward@file` on the main router, add `<router>-outpost` router (Host() && PathPrefix(`/outpost.goauthentik.io/`), certresolver letsencrypt, service `authentik-outpost@file`). Longer rule wins, no priority needed. Backup of pre-batch-3 traefik config: `/tank/encrypted/docker/traefik/config.yml.backup-2026-12-21-batch3` on ghost.
- freshrss follow-up: still shows its own login after SSO — check whether it can trust a remote-user header for auto-login (`auth_type: http_auth` in config) so it's zero-click.
## frigate incident (2026-12-22) — machine-traffic proof

- Putting frigate behind naive forward-auth broke every HA camera within minutes: HA's frigate integration calls `https://frigate.paynepride.com/api/stats` server-side, got the SSO redirect instead of JSON, all camera entities went unavailable. Frigate itself was healthy the whole time — the break was purely the HA↔frigate link.
- Reverted frigate to `default-whitelist@file`; cameras recovered in seconds.
- **Batch-4 rule proven by fire: any service consumed by another server (HA→frigate, webhooks, mobile API clients, distributed nodes) cannot take naive forward-auth.** Batch-4 pattern will be path-splitting or repointing internal consumers at direct LAN/container addresses, decided per app.
- Verified NOT affected in batch 3: homepage widgets (all docker-internal URLs, zero public-domain widget endpoints), tdarr (server-only, no distributed nodes), openwebui→searxng (not configured).
- Watch items: freshrss mobile-reader APIs (fever/greader) if any exist; shotput webhook POSTers if external services relay through it.
## Batch 4 machine-traffic-app lessons (2026-12-22)

- **Machine-traffic audit results**: gotify/signoz/portainer/pihole machine traffic is all docker-internal or direct-port — naive forward-auth is safe for them. kanboard needed ONE exempted path: `/jsonrpc.php` keeps whitelist middleware (devin agents/dream pipeline hit `kanboard.paynepride.com/jsonrpc.php` from aurora — whitelisted LAN). minio was already split by hostname: `minio.` console → forward-auth, `s3.` api untouched (pure machine).
- **km CLI repointed**: `~/.config/komodo/komodo.cli.toml` host is now `http://100.64.184.5:9120` (tailnet direct) since the domain is behind SSO. Backup at komodo.cli.toml.backup-2026-12-22. Same for direct API curls — use the tailnet address, not the domain.
- **NEVER deploy the komodo stack via komodo casually**: the deploy recreates the core container, killing the orchestrator mid-deploy — containers end up "Created" but never started. Recovery: `ssh ghost` then `docker start komodo-mongo && docker start komodo-core && docker start komodo-periphery` (in that order). Deploys that touch komodo-core should use `docker compose` on the host directly, or expect the suicide and restart after.
- **portainer is files-on-host**: stack config points at the ghost mirror `/tank/encrypted/nas/code/homelab-compose/ghost/portainer`, not the komodo git clone — repo pushes don't reach it. Sync by scp to the mirror then deploy. The repo had stale drift (`9002` vs live `19000` port) — corrected 2026-12-22 by copying live truth back into the repo.
- **frigate still on whitelist** (post-incident): proper treatment pending — either repoint HA's frigate integration at the direct LAN address then forward-auth, or path-split `/api/*`. Deferred.
- gotify was silently PUBLIC before batch 4 (whitelist line commented out in compose) — forward-auth closed that exposure.

## Provider creation gotcha (2026-12-22, fire-proven)

Native OIDC provider creation via API MUST include `"grant_types": ["authorization_code", "refresh_token"]`.
If omitted, the provider is created with an empty list and authentik rejects every authorize
request with `invalid_request — "The request is otherwise malformed"` — a misleading error that
points at the parameters, not the config. Hit on affine + komodo-oidc; both fixed by PATCHing the field.

## AFFiNE OIDC recipe (2026-12-22, fully fire-proven)

Three landmines, in the order they fire:
1. Provider must have grant_types or authentik rejects authorize with misleading "malformed" error.
2. Affine's token schema REQUIRES refresh_token — scope must include `offline_access` (both in
   affine's `oauth.providers.oidc` args.scope AND the provider's property mappings need the
   authentik default offline_access scope mapping). Without it: "Error getting oauth token / refresh_token Required".
3. Affine does NOT link OIDC logins to existing users by email. First OIDC login for a pre-existing
   user hits SignUpForbidden. Fix: INSERT INTO user_connected_accounts (provider='oidc',
   provider_account_id=<authentik username>, user_id=<existing user id>). The account id is the
   claim_id claim value (default/configured: preferred_username), NOT the authentik sub.
   For kassia later: insert provider_account_id=<her authentik username> the same way.
Config lives in postgres app_configs (id column, not key): oauth.providers.oidc + auth.allowSignup.

## Komodo OIDC recipe (2026-12-22)

Komodo needs NO UI form — config-file/env OIDC is first-class. Env in compose/ghost/komodo/.env:
KOMODO_OIDC_ENABLED=true, KOMODO_OIDC_PROVIDER=<issuer>, KOMODO_OIDC_CLIENT_ID/SECRET.
Config-based provider has FIXED slug "oidc": redirect = https://komodo.paynepride.com/auth/oidc/callback
(NOT /auth/external/<name>/callback — that's the db-stored-provider form). Initiation: GET /auth/oidc/login.
Recreate core with docker --context ghost compose up -d from the local clone — NEVER deploy komodo
through komodo (core kills itself mid-deploy and doesn't restart).

## Komodo account linking (v2.3.3, fire-proven)

Komodo does NOT auto-link OIDC logins to existing users and registration is locked, so first login
errors "user registration disabled". Link manually in mongo (komodo db, User collection):
  linked_logins.Oidc = {type:'Oidc', data:{provider:<issuer-with-trailing-slash>, user_id:<authentik user uuid>}}
Primary config.type 'Local' stays intact — password login keeps working as break-glass.
Gotcha: authentik default sub_mode 'hashed_user_id' is unreproducible — PATCH provider to
sub_mode 'user_uuid' BEFORE first login so external ids are deterministic uuids.
New OIDC signups land disabled (enabled:false) — an admin must enable them on the user page.

## Forgejo OIDC recipe (2026-12-22)

Native OIDC only changes the web login page — git ssh/https, docker registry pulls, and API tokens
are all unaffected, so forgejo needs NO forward-auth and NO machine-path carving.
Wire: `forgejo admin auth add-oauth --name authentik --provider openidConnect --key/secret
--auto-discover-url https://auth.paynepride.com/application/o/forgejo/.well-known/openid-configuration`.
Callback: https://git.paynepride.com/user/oauth2/authentik/callback.
Pre-link existing users in sqlite /tank/encrypted/docker/forjeo-zfs/forgejo/data/gitea.db:
  INSERT INTO external_login_user (external_id, user_id, login_source_id) VALUES (<authentik user uuid>, <uid>, <source id>)
  — requires provider sub_mode user_uuid; copy db+wal+shm together for offline inspection or the
  snapshot misses fresh writes. sqlite3 CLI absent on ghost — use python3 sqlite3 module.

## Machine-path splitting recipe (gotify, 2026-12-22 — three traefik landmines)

When a forward-auth app has machine consumers (phone apps, webhooks, API clients):
split routers — browser paths keep authentik-forward@file, API paths get their own
higher-priority router with NO forward-auth middleware. The app's own token auth
still guards the API (verify: no-token POST returns 401, never an open 200).
Landmines hit: (1) multi-value PathPrefix(`a`, `b`) is REJECTED by this traefik —
must write single-value OR chain; (2) non-name-matched routers silently drop unless
traefik.http.routers.<name>.service points at the service label; (3) verify probes
must wait for actual container recreation — raced twice. Parse errors only visible
in traefik container logs, not deploy output.

## Nextcloud OIDC recipe (2026-12-22)

user_oidc app, occ-driven: app:install user_oidc, then user_oidc:provider authentik
--clientid/--clientsecret --discoveryuri=<issuer>.well-known/openid-configuration
--mapping-uid=preferred_username --unique-uid=0 (hashing ON by default — if left on, derived uids
never match existing accounts and every login duplicates). soft_auto_provision is default-on and
links existing users when the derived uid matches. Callback: /apps/user_oidc/code.
BIGGEST TRAP: "Could not reach the OpenID Connect provider" 404 — nextcloud's SSRF guard blocks
the discovery fetch when auth.paynepride.com resolves to a LAN IP internally.
Fix: occ config:system:set allow_local_remote_servers --value=true --type=boolean.
Multi-user instance: OIDC is purely additive, password logins untouched; sync clients/DAV/shares
never involved (no traefik changes needed — do NOT forward-auth nextcloud, it would kill
sync clients and public share links).

## 2026-12-23 recipes: freshrss zero-click, frigate machine-split, komodo adoption

- **FreshRSS zero-click (http_auth)**: forward-auth copies `X-authentik-username` upstream already (`authResponseHeaders` in the `authentik-forward` middleware). FreshRSS `auth_type=http_auth` reads `REMOTE_USER` unconditionally; apache recipe in `compose/ghost/freshrss/apache-remote-user.conf` copies the header into REMOTE_USER via mod_rewrite (`E=REMOTE_USER:%1`). **GOTCHA: mod_remoteip is active in the freshrss image and rewrites REMOTE_ADDR from X-Forwarded-For before mod_rewrite runs** — an IP-based guard on the proxy peer can never match real traffic (real failure: user 403). Do not bother IP-guarding; instead drop the published port so apache is unreachable except via docker networks. Compose does not rebuild images merely because a Dockerfile changed — after Dockerfile changes run `docker compose build && docker compose up -d` in the canonical service directory on ghost.
- **Frigate machine-split**: HA's frigate integration was pointed at `https://frigate.paynepride.com` (the wall) — flipping forward-auth broke cameras. Fixed by repointing the config entry to `http://192.168.1.9:5000` via `.storage/core.config_entries` edit with core stopped. HAZARD: driving the integration's reconfigure flow through `POST /api/config/config_entries/flow` with `handler=<domain>` + reconfigure context does NOT reconfigure — it runs the user step and creates a DUPLICATE entry (145 `_2`-suffixed entities). Recovery: `DELETE /api/config/config_entries/entry/<id>` of the duplicate; entities vanish cleanly.
- **authentik is plain-compose managed since 2026-12-29**. Before that it was Komodo-managed; the pre-adoption deployment had no on-disk env anywhere — secrets existed only inside running containers. Compose recreate on adoption is normal.
