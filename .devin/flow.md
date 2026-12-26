**Goal:** One SSO login for all homelab apps — kill per-app local users.
**Now:** Pilot proven end-to-end (linkding OIDC). Next: batch rollout plan + push/Komodo decision still open.
**Done:**
- Authentik 2026.11.1 on ghost (compose/ghost/authentik), healthy at auth.paynepride.com, ~500MiB, akadmin+API token working.
- Groups homelab-admins/homelab-users; enrollment flow creates internal users; nic enrolled + admin.
- **linkding pilot: full OIDC login works, existing account linked, 29 bookmarks intact, no duplicate.**
- Recipe written: compose/ghost/authentik/README.md (grant_types API gotcha, email-alignment migration, komodo env pattern).
**Parked:**
- Komodo adoption of authentik stack itself (needs repo push to Forgejo — user never answered yes/no).
- SMTP for authentik (no SMTP anywhere in homelab; invitations are manual links for now).
- Consider docker-socket proxy for authentik worker (hardening).
- Disable local password forms per-app after rollout stabilizes.
**Decisions:**
- Authentik over authelia/pocket-id — family self-service + native forward-auth + integration catalog (docs/sso-options.md).
- Family users must be type internal, not external.
- Pilot = linkding: lowest blast radius, representative env-var OIDC pattern.
- Gotcha: port 9000 = minio, authentik host port is 9009.

## 2026-12-21 checkpoint — forward-auth proven

- Traefik `authentik-forward@file` middleware + `authentik-outpost@file` service live (embedded outpost, host port 9009 — no separate proxy container).
- Canary `test-sso.paynepride.com` (whoami in authentik compose) verified end-to-end: 302 → login → 200 with X-Authentik-* headers at the app.
- Traefik inode gotcha recorded in traefik README; always write config.yml in place or restart.
- Next: first REAL forward-auth app (recommend homepage — low blast radius), then batch rollout planning.

## 2026-12-21 checkpoint — rollout plan + roster

- docs/sso-rollout.md committed: 89 hosts batched. Batch order: exposure-closing FA -> OIDC family -> mixed external -> whitelist replacement -> careful wiring -> special.
- Roster: family = nic (enrolled) + kassia (invitation minted, expires 12-28). Kids deferred (shared jellyfin account stays local). Externals stay local everywhere by design.
- dumbledore = nic local-only break-glass accounts, never SSO-link.
- kassia NC gotcha: her nextcloud user is literally `home` — the NC wiring pilot must verify link-vs-duplicate mechanics.
- Open: Komodo-adopt authentik stack; linkding password-form hardening; SMTP decision.
