# Meal Planner (`meals.paynepride.com`)

Self-hosted family meal planner (FastAPI + SQLite + React SPA in one container).

- **Image**: `git.paynepride.com/nic/meal-planner:latest`, built by Forgejo Actions in `nic/meal-planner` (`.forgejo/workflows/docker-build.yml`).
- **State**: SQLite at `/data/meal-planner.db` on ZFS dataset `/tank/encrypted/docker/meal-planner-zfs` (sanoid snapshots + vault replication via `zfs-ops`).
- **Auth**: authentik forward-auth (`authentik-forward@file` + `meal-planner-outpost` router to `authentik-outpost@file`, `forward_single` mode). Provider `meal-planner` (pk 54), application slug `meal-planner`, access bound to users `nic` and `kassia` directly (not group-gated). Provider pk is in embedded outpost `ea9fdbff-8da4-4343-824a-65ecbc21b04c`.
- **Notifications**: Gotify app id 21 via `GOTIFY_URL=http://gotify:80` + `GOTIFY_TOKEN` in `.env`.

## Deploy / update (Komodo is retired on ghost)

Live compose directory on `ghost` is `/home/nic/meal-planner/` (owned by `nic`; `/home/nic/projects` on `ghost` is root-owned and `nic` has no passwordless sudo). It holds `docker-compose.yml` (copy of this file) and `.env` (`GOTIFY_TOKEN`, mode `0600`).

```sh
ssh ghost 'cd /home/nic/meal-planner && docker compose pull && docker compose up -d'
```

If pulling `git.paynepride.com` fails with `unauthorized`, log in once on `ghost` with a Forgejo `write:package`/`read:package` token (`docker login git.paynepride.com -u nic`), or copy the image from a machine that already built it (`docker save git.paynepride.com/nic/meal-planner:latest | ssh ghost docker load`).
