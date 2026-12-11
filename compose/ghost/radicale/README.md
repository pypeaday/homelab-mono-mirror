# radicale (CalDAV)

Self-hosted CalDAV for the family wall calendar. Deployed 2026-11-29.

- **Host path:** `https://cal.paynepride.com`
- **Principal/user:** `family` (shared account for all devices)
- **Password:** `~/.local/share/devin/radicale-family-password` on aurora
  (mode 600, never commit); bcrypt htpasswd lives on ghost at
  `/tank/encrypted/docker/radicale/config/users` — add users with
  `python -c "import bcrypt; print(bcrypt.hashpw(...))"`.
- **Wall calendar:** `family/wall` — `GET https://cal.paynepride.com/family/wall/`
  returns the whole collection as merged ICS (what family-board's events
  panel polls).
- **Data:** `/tank/encrypted/docker/radicale/data/collections/` on ghost.
- **Phone setup:** iOS = Settings → Calendar → Accounts → Add Account →
  Other → CalDAV (server `cal.paynepride.com`, user `family`); Android =
  DAVx5 with the same URL/user.

Deploy: `docker --context ghost compose up -d` from this dir.
