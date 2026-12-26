# Self-hosted SSO / IdP decision report

Date: 2026-12-20. Facts verified against primary sources (official docs, GitHub releases, vendor pages) on that date.

Scope: ~70 docker-compose services behind Traefik at `*.paynepride.com`; users = 1 admin + non-technical family. Apps split into (a) native OIDC (immich, komodo, paperless-ngx, grist, karakeep, nextcloud, forgejo, linkding, miniflux, homebox, portainer, actual-budget, affine) and (b) no OIDC (*arrs, frigate, gotify, homepage, syncthing, freshrss, kanboard, code-server, jellyseerr/ombi, transmission, tdarr, archivebox, Home Assistant).

---

## 1. TL;DR — ranked recommendation

1. **Authentik** — the only candidate that covers *all three* needs natively: OIDC provider, Traefik forward-auth via the proxy provider (incl. a domain-level mode that covers every `*.paynepride.com` app with one object), and an LDAP outpost. Best-in-class self-service UX (invitation links, email recovery, MFA enrollment) for family users, plus the largest integration catalog. Cost: ~1 GiB RAM, 3 containers, UI-driven config (not pure YAML), open-core enterprise tier.
2. **Authelia** — best architectural fit for bucket (b) and for git-managed config: one container, everything declarative YAML, forward-auth is its core feature, per-app ACLs live in `configuration.yml`. Weaknesses: OIDC provider is still officially beta (though OpenID Certified and widely used), file-backend user management is minimal, no invitation/self-signup flow.
3. **Rauthy** — dark horse. Tiny Rust single container, Apache-2.0, real forward-auth endpoint (session-bound, OIDC-backed), passkeys, self-service account dashboard. Still `v0.x` with a small community; thin per-app integration docs.
4. **Pocket ID** — best login UX of the lot (passkey-only, OIDC Certified), but strictly OIDC: every bucket-(b) app needs a sidecar (oauth2-proxy/tinyauth), which is most of your services. Good companion, weak sole IdP.
5. **Kanidm** — solid IdM with good OIDC, but CLI-centric administration, strict client requirements, no forward-auth component, and painful domain-rename footguns. Oriented at unix/PAM fleets more than app SSO.
6. **Keycloak** — works, but confirmed as the heaviest operationally: JVM, ~0.7–1.2 GiB, realm/client model, no forward-auth component. Nothing in 2025–2026 made it meaningfully lighter for this use case.

**Concrete suggestion:** Authentik as the IdP; domain-level forward-auth for the no-OIDC apps you don't need per-user policies on, single-app proxy providers where you do; `hass-oidc-auth` for Home Assistant (see §HA). If minimal resource footprint and pure-YAML matter more than self-service UX, swap in Authelia — it is a defensible #1 too.

---

## 2. Candidates

### Authentik

- **Version/cadence:** `2026.11.1` (2026-12-17). Roughly quarterly feature releases (2026.2 → 2026.5 → 2026.8 → 2026.11) with patch trains per branch; ~3 branches maintained in parallel. ([releases](https://github.com/goauthentik/authentik/releases), [versiondrift lifecycle](https://versiondrift.dev/p/authentik))
- **License model:** MIT core; code under `authentik/enterprise/` is under a separate subscription license enabled by a license key ([license clarification discussion](https://github.com/goauthentik/authentik/discussions/18682), [enterprise docs](https://docs.goauthentik.io/enterprise/)). Free tier covers *all protocols* — OIDC, SAML, LDAP, SCIM, RADIUS, Kerberos, **Proxy**, token exchange — i.e. everything this homelab needs. Enterprise gates are things like external IdP sources (Google Workspace/Entra), password-history/lockout compliance, enhanced audit export, PAM, scheduled offboarding — $5/user/month workforce. ([pricing](https://goauthentik.io/pricing/), [enterprise features](https://docs.goauthentik.io/enterprise/enterprise-features/))
- **Governance:** Authentik Security Inc is a public benefit company, VC-backed (Open Core Ventures seed; Aviso Ventures round May 2025; ~$2M total per trackers). No acquisition. Open-core drift is the standing risk; the pricing FAQ states OSS features won't be moved to Enterprise. ([PitchBook](https://pitchbook.com/profiles/company/535387-51), [Caplight](https://www.caplight.com/company/goauthentik), [PBC announcement](https://goauthentik.io/blog/2022-11-02-the-next-step-for-authentik/))
- **Footprint:** official floor is 2 CPU / 2 GB RAM; measured **~0.9–1.0 GiB idle across 3 containers** (server ~480–730 MB, worker ~315 MB, postgres ~70–100 MB — no Redis in the current compose). Worker mounts the Docker socket to auto-manage outposts (removable). ([install requirements](https://docs.goauthentik.io/install-config/install/docker-compose/), [measured](https://sizemyserver.io/apps/authentik/), [measured 2](https://selfhostbench.com/authentik-docker-compose/))
- **Forward-auth/Traefik:** first-class. Proxy provider has two forward-auth modes: *single application* (route the app + `/outpost.goauthentik.io` to the outpost) and *domain level* (one provider, cookie domain `paynepride.com`, covers all subdomains — but no per-app authorization rules). Traefik `forwardAuth` middleware points at `http://<outpost>:9000/outpost.goauthentik.io/auth/traefik` and passes identity headers to upstreams. Embedded outpost means **zero extra containers**. ([forward auth](https://docs.goauthentik.io/add-secure-apps/providers/proxy/forward_auth/), [Traefik guide](https://docs.goauthentik.io/add-secure-apps/providers/proxy/server_traefik/), [proxy provider](https://docs.goauthentik.io/add-secure-apps/providers/proxy/))
- **LDAP:** LDAP provider + LDAP outpost for apps that only speak LDAP. ([providers overview](https://goauthentik.io/pricing/))
- **Self-service:** strongest here — invitation links/emails for enrollment, admin-created or emailed recovery links, configurable recovery flows with email + MFA verification, user settings page for MFA/passkey enrollment. ([invitations](https://docs.goauthentik.io/users-sources/user/invitations/), [recovery](https://docs.goauthentik.io/users-sources/user/user_basic_operations/), [example flows](https://docs.goauthentik.io/add-secure-apps/flows-stages/flow/flows/))
- **Integration catalog:** ~270 guides. For your stack, verified in the sitemap 2026-12-20: **immich, komodo, paperless-ngx, karakeep, nextcloud, forgejo (+gitea), miniflux, portainer, actual-budget, affine, sonarr, radarr, seerr (jellyseerr), gotify, freshrss, kanboard, homarr, home-assistant, coder** ([catalog](https://integrations.goauthentik.io/), [sitemap](https://integrations.goauthentik.io/sitemap.xml)). **No official guide found for:** grist, linkding, homebox, code-server, prowlarr, lidarr, bazarr, readarr, frigate, homepage (gethomepage), syncthing, transmission, tdarr, archivebox — all still coverable via generic OIDC or the proxy provider.
- **Cons for this lab:** UI-centric config (blueprints/API exist for git-ops but are awkward); ~1 GiB is the biggest single-service footprint on the list; vendor open-core trajectory is worth watching.

### Authelia

- **Version:** `v4.39.28` (2026-09-17); very fast patch cadence (~biweekly), Apache-2.0, single Go binary. ([releases](https://github.com/authelia/authelia/releases), [site](https://www.authelia.com/))
- **OIDC provider:** OpenID Certified (Basic/Implicit/Hybrid/Form Post/Config OP) but the project itself still calls it "effectively on the roadmap as a beta … very comprehensive and well implemented already" — plan for occasional breaking changes, pin versions. ([README](https://github.com/authelia/authelia))
- **Backends:** file (YAML, hashed passwords) or LDAP (OpenLDAP/FreeIPA/AD recommended for production). No built-in user database server beyond the file. ([first-factor docs](https://github.com/authelia/authelia/blob/master/docs/content/configuration/first-factor/introduction.md))
- **Self-service:** user control panel since 4.38; password change and email-token password reset built in (can be disabled or redirected to a custom URL; admins can trigger resets). No self-registration/invitation flow — `registration` only supports a `custom_url` to an external portal. ([roadmap](https://www.authelia.com/roadmap/active/dashboard-control-panel-for-users/), [config template](https://github.com/authelia/authelia/blob/master/config.template.yml), [reset API](https://github.com/authelia/authelia/blob/master/api/openapi.yml))
- **Passkeys:** WebAuthn supported, incl. passkey login; post-quantum crypto work landed in 4.39. ([README](https://github.com/authelia/authelia))
- **Forward-auth/Traefik:** this is Authelia's primary design goal. One `forwardAuth` middleware; authorization per app is an `access_control` rule keyed on domain — everything is `configuration.yml`, so per-app effort is ~5 YAML lines, fully git-manageable. Session cookies are issued per-domain via the `session.cookies` list, so one login covers any subset of subdomains. ([Traefik integration](https://www.authelia.com/integration/proxies/traefik/), [session config](https://www.authelia.com/configuration/session/introduction/))
- **OIDC client config:** declarative `identity_providers.oidc.clients` in `configuration.yml`. ([clients config](https://www.authelia.com/configuration/identity-providers/openid-connect/clients/))
- **Cons for this lab:** family user onboarding is manual (admin edits the users file or LDAP; no invite email flow); OIDC beta label; file backend means users can't self-serve much beyond password reset/MFA.

### Pocket ID

- **Version/maturity:** `v3.3.0` released **today** (2026-12-20); v3.0 shipped 2026-12-10 with breaking changes (pin a major tag). OIDC Certified, BSD-2-Clause, ~11k stars. ([releases](https://github.com/pocket-id/pocket-id/releases), [repo](https://github.com/pocket-id/pocket-id))
- **Model:** passkey-only — *no passwords at all*. Sign-in is WebAuthn; fallbacks are "use another device" (QR approval), admin-issued one-time login codes/links, optional email login codes, and a CLI `one-time-access-token` escape hatch for a locked-out admin. v3 hides extras (LDAP sync, API keys) behind feature toggles. ([sign-in methods](https://pocket-id.org/docs/guides/sign-in-methods), [account recovery](https://pocket-id.org/docs/troubleshooting/account-recovery), [user management](https://pocket-id.org/docs/setup/user-management), [v3.0.0 notes](https://github.com/pocket-id/pocket-id/releases/tag/v3.0.0))
- **Forward-auth:** **none** — "Pocket ID only speaks OpenID Connect, so it can't protect those by itself." Official docs instead document pairing with oauth2-proxy, tinyauth, caddy-security, a Traefik `traefik-oidc-auth` plugin, or Traefik Forward Auth. ([proxy-services guide](https://pocket-id.org/docs/guides/proxy-services))
- **Family fit:** arguably the nicest UX — but every family member needs a passkey-capable device, and recovery means asking the admin for a code (or email codes if enabled). For kids' devices, verify passkey support per device before committing. 
- **Cons:** covering bucket (b) means a second auth layer (oauth2-proxy ≈ +1 container per app, or one tinyauth), so it's IdP + sidecar, not one system.

### Keycloak

- **Version:** 26.8.x current (26.8.2 measured 2026-11-27). Apache-2.0. ([measured](https://sizemyserver.io/apps/keycloak/))
- **Footprint:** ~700 MiB idle single container with embedded H2 (~575 MiB app alone in another benchmark, up to ~1.2 GB under load); JVM wants a memory limit set — recommended 2 GB, base ~1250 MB incl. caches for a production pod. ([sizemyserver](https://sizemyserver.io/apps/keycloak/), [Red Hat sizing](https://docs.redhat.com/ko/documentation/red_hat_build_of_keycloak/26.2/html/server_configuration_guide/containers___specifying-different-memory-settings), [Keycloak HA sizing](https://www.keycloak.org/high-availability/single-cluster/concepts-memory-and-cpu-sizing))
- **"Overkill" verdict:** mostly **confirmed**. RAM is now comparable to Authentik, but you pay in operational surface: realm/client/spi concepts, no forward-auth component (bucket (b) still needs oauth2-proxy or similar), slow JVM startup, and upgrades that regularly need release-note review. Realm import/export exists for declarative config but is clunkier than YAML files.
- **Changed in 2025–26?** Nothing that reduces homelab burden — no official lightweight distribution.

### Kanidm

- **Version:** `v1.12.4` (2026-12-15); quarterly-ish majors, MPL-2.0. Two HIGH-severity patches in Nov–Dec 2026 — actively maintained, but security churn is real. ([releases](https://github.com/kanidm/kanidm/releases), [release notes](https://github.com/kanidm/kanidm/blob/master/RELEASE_NOTES.md))
- **OIDC:** full OAuth2/OIDC but deliberately strict — requires HTTP basic client auth, PKCE S256, and **ES256** token signatures; clients that can't comply need "extended options for legacy clients." Strict redirect-URI enforcement once blocked upgrades until every client was fixed. ([oauth2 docs](https://kanidm.github.io/kanidm/stable/integrations/oauth2.html), [upgrade-failure example](https://ejiek.id/tips/kanidm-1dot4-update/))
- **Forward-auth:** none — Kanidm has no proxy/outpost component.
- **Operational caveats the docs themselves warn about:** the domain name is security-critical and effectively permanent — renaming breaks *all* enrolled WebAuthn credentials and SPNs; docs devote a whole chapter to choosing it correctly the first time. Admin is CLI-centric (`kanidm` client tools), which fights "non-technical family" needs. ([choosing a domain](https://kanidm.github.io/kanidm/master/choosing_a_domain_name.html), [domain rename](https://kanidm.github.io/kanidm/stable/domain_rename.html), [server config](https://kanidm.github.io/kanidm/stable/server_configuration.html))
- **Fit:** excellent for unix/PAM/SSH identity; as an app-SSO hub it's the least forgiving option on this list.

### Rauthy

- **Version:** `v0.38.4` (2026-12-15) — still 0.x; Rust, Apache-2.0, single maintainer, small community. ([releases](https://github.com/sebadob/rauthy/releases), [repo](https://github.com/sebadob/rauthy))
- **Forward-auth: yes, natively** — a simple JWT-check endpoint plus a newer session-bound OIDC-backed forward-auth (`/auth/v1/clients/{id}/forward_auth` + callback) that redirects to Rauthy login, supports revocation and CSRF checks, and can inject user headers. Docs explicitly caution about the pitfalls of header-based authz. ([forward auth docs](https://sebadob.github.io/rauthy/work/forward_auth.html), [changelog](https://github.com/sebadob/rauthy/blob/HEAD/CHANGELOG.md))
- **Self-service:** user account dashboard, email-based password reset, passkey/FIDO2 + TOTP MFA, upstream IdP login, SCIM, PAM/SSH. ([community-scripts feature list](https://community-scripts.org/scripts/rauthy?from=home))
- **Cons:** 0.x churn (v0.37.0 required a full-cluster shutdown for HA upgrades), minimal third-party integration docs, single-maintainer bus factor.

---

## 3. Bucket (b): forward-auth options under each IdP

| IdP | Native forward-auth under Traefik | Per-app effort | If none: gap-fillers |
| --- | --- | --- | --- |
| Authentik | Yes — proxy provider, embedded outpost. Domain-level mode = **one** provider for all of `*.paynepride.com` (cookie domain `paynepride.com`); single-app mode for per-app policies. ([docs](https://docs.goauthentik.io/add-secure-apps/providers/proxy/forward_auth/), [traefik](https://docs.goauthentik.io/add-secure-apps/providers/proxy/server_traefik/)) | Attach one `forwardAuth` middleware per router; per-app object only needed for distinct policies | n/a |
| Authelia | Yes — its core use case; `access_control` rules map domains → policy + groups in YAML. ([traefik](https://www.authelia.com/integration/proxies/traefik/)) | One middleware + ~5 lines of YAML per app | n/a |
| Rauthy | Yes — session-bound forward-auth endpoint. ([docs](https://sebadob.github.io/rauthy/work/forward_auth.html)) | Middleware per router; verify Traefik examples yourself — docs are thinner | n/a |
| Pocket ID | No. | — | oauth2-proxy per app ([v7.15.6](https://pocket-id.org/docs/guides/proxy-services)), **or one tinyauth** guarding many apps via labels, or `traefik-oidc-auth` plugin. All documented officially. Extra complexity = one extra service (tinyauth) or per-app proxy containers |
| Kanidm | No. | — | Same oauth2-proxy/tinyauth options; Kanidm's strict OIDC is fine for these proxies since they implement PKCE |
| Keycloak | No. | — | oauth2-proxy (`keycloak-oidc` provider) is the well-trodden path |

**oauth2-proxy / tinyauth notes:** oauth2-proxy `v7.15.6` (Nov 2026) is the conservative, generic-OIDC choice (~4 MB idle, MIT). Tinyauth `v5.2.0` (Sep 2026) is ~8 MB, has local users + LDAP + OAuth providers, supports Traefik/nginx/Caddy forward-auth, and since v5 is itself an OpenID Certified OP — but its README warns config changes often and it's single-maintainer (AGPL-3.0). ([comparison/measurements](https://selfhostatlas.com/compare/oauth2-proxy-vs-tinyauth), [tinyauth repo](https://github.com/tinyauthapp/tinyauth/))

### Home Assistant specifically

- HA has **no native OIDC**; the long-open feature request is unshipped. ([vdaluz writeup](https://vdaluz.com/blog/home-assistant-sso-authentik-oidc))
- **Do not put forward-auth in front of HA** — it breaks the Companion App. The maintainer of the de-facto OIDC component explicitly says Authelia proxy-mode + OIDC "will never be a supported setup." ([issue #315](https://github.com/christiaangoossens/hass-oidc-auth/issues/315))
- **2026 best practice:** the HACS custom component [`hass-oidc-auth`](https://github.com/christiaangoossens/hass-oidc-auth/) — a spec-compliant additive login provider (local accounts remain as break-glass). Mobile app uses a device-code workaround since the companion app's embedded browser can't complete a full OAuth flow; long-lived tokens/automations are unaffected if the IdP is down. Official provider guides exist for **authentik, Authelia, and Pocket ID**. The older `hass-auth-header` approach was archived Oct 2025. ([repo](https://github.com/christiaangoossens/hass-oidc-auth/), [2026 setup guide](https://richay.au/home-assistant-authentik-oidc-sso-2026/), [vdaluz](https://vdaluz.com/blog/home-assistant-sso-authentik-oidc))
- Caveat: iOS companion-app WKWebView quirks still exist; an in-flight PR fixes the finish-page deep-link but upstream is cautious about merging it. ([PR #317](https://github.com/christiaangoossens/hass-oidc-auth/pull/317))
- Authentik also ships an official [Home Assistant integration guide](https://integrations.goauthentik.io/miscellaneous/home-assistant/).

---

## 4. Comparison table

| | Authentik | Authelia | Pocket ID | Keycloak | Kanidm | Rauthy |
|---|---|---|---|---|---|---|
| Version (2026-12-20) | 2026.11.1 | v4.39.28 | v3.3.0 | 26.8.x | v1.12.4 | v0.38.4 |
| License | MIT + open-core EE | Apache-2.0 | BSD-2-Clause | Apache-2.0 | MPL-2.0 | Apache-2.0 |
| Footprint | ~1 GiB, 3 containers (+outposts) | ~100 MB, 1 container | tiny, 1 container | ~0.7–1.2 GiB, 1–2 containers | small, 1 container | tiny, 1 container |
| OIDC provider | Full | Certified, officially beta | Certified, passkey-only | Full | Full, strict (PKCE+ES256) | Full |
| Forward-auth | Proxy provider/outpost (domain or per-app) | Core feature | None | None | None | Native endpoint |
| LDAP | Outpost (provider) | Backend only | v3 sync extra | Federation | Native (it's an IdM) | LDAP provider/upstream |
| Self-service | Invites, recovery links/email, MFA enroll, user settings | Password reset/change, user panel; no invites | Login codes, QR device sign-in, email codes; no passwords | Full account console | Credential-reset links, account portal | Account dashboard, email reset |
| Passkeys | WebAuthn MFA | WebAuthn/passkey login | Only auth method | WebAuthn | First-class | First-class |
| Per-app docs for your stack | ~19/30 apps have official guides | Generic OIDC + access_control rules | Client examples + proxy guides | Generic | Generic | Generic |
| Config model | UI/API (+blueprints) | Declarative YAML | UI (+env vars) | UI/API (+realm export) | CLI/TOML + HJSON migrations | TOML/env + UI |

---

## 5. Considered and excluded

- **Zitadel** — relicensed Apache-2.0 → **AGPL-3.0** with v3 (March 2025); oriented at customer-facing IAM with organizations/multi-tenancy overhead and no forward-auth component. ([license change](https://zitadel.com/blog/apache-to-agpl), [LICENSING.md](https://github.com/zitadel/zitadel/blob/main/LICENSING.md))
- **Ory (Kratos + Hydra + Oathkeeper)** — composable but a 3-service deployment and steep model complexity for a homelab; Oathkeeper could cover forward-auth but at Keycloak-level operational cost.
- **Logto** — multi-tenant SaaS-oriented OIDC provider; self-hosting is supported but the product's center of gravity is hosted B2C identity.
- **Dex** — an OIDC *connector* with no user store or self-service; needs an upstream IdP. Not a standalone answer.
- **FusionAuth** — free self-hosted tier exists but it's closed-source freemium; excluded on principle vs the open-source options here.
- **LLDAP** — LDAP user directory only, not an IdP (no OIDC at all). Could back Authelia's LDAP mode if wanted.
- **oauth2-proxy / tinyauth / traefik-forward-auth / vouch-proxy** — auth *proxies*, not IdPs; covered above as gap-fillers.
- **issuerd** — new lightweight OIDC IdP appearing in benchmarks (idle ~90 MB); too young/small to bet the front door on. ([perf page](https://issuerd.org/performance/))

---

## 6. Open questions / UNKNOWNs

- **Authelia OIDC GA timing:** still labeled beta on the roadmap; no announced GA date. UNKNOWN.
- **Authentik idle RAM on this host** vs published ~0.9–1.0 GiB measurements; and whether `AUTHENTIK_WEB__WORKERS=1` helps — flagged as a tuning knob, not verified locally. ([issue #17869](https://github.com/goauthentik/authentik/issues/17869))
- **Family passkey readiness for Pocket ID** — depends on each member's devices/password-manager setup; not verifiable from docs. UNKNOWN per-device.
- **`traefik-forward-auth` (tfa) Pocket ID support** — the project's native `pocketID` provider is niche; maturity/maintenance unverified. Prefer oauth2-proxy or tinyauth. ([pocket-id proxy guide](https://pocket-id.org/docs/guides/proxy-services))
- **Home Assistant companion-app OIDC polish** — device-code flow works, iOS WKWebView finish-page quirk has an unmerged PR ([#317](https://github.com/christiaangoossens/hass-oidc-auth/pull/317)); long-term UX UNKNOWN.
- **Per-app OIDC quirks** (immich mobile app callback, nextcloud `user_oidc` app, portainer strictness, etc.) — catalog guides exist for most bucket-(a) apps but each still needs hands-on validation; not exhaustively verified.
- **Rauthy Traefik middleware specifics** — forward-auth endpoint is documented, but there's no official Traefik middleware reference page comparable to Authentik's/Authelia's; expect to write the `forwardAuth` config from the endpoint docs.
