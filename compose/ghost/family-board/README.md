# family-board

Family wall-display app (chores, calendar, lists) — FastAPI + SQLite +
vanilla JS. Served at `https://family.paynepride.com` via traefik; the
`mantel` AIO runs it as a fullscreen kiosk.

- **Source/image**: `~/projects/personal/family-board` — build on ghost:
  `docker --context ghost build -t family-board:local <repo>`
- **Data**: `/tank/encrypted/docker/family-board/family_board.db` (`FB_DB=/data/...`)
- **Secrets**: `.env` next to this compose file (gitignored, read client-side
  at deploy time): `FB_HA_URL`, `FB_CAL_URLS`
- **Deploy**: `docker --context ghost compose -p family-board up -d` from
  this dir; rebuild image first for code changes
- **Kiosk**: provisioned by `ansible-playbooks` `just kiosk` (group
  `kiosks`, host `mantel`); target URL in `group_vars/kiosks.yml`
