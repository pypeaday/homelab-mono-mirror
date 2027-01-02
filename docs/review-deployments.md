# Deploy a temporary review instance

Use this path when a branch needs a public or private review URL before merge. It creates an isolated copy of the service infrastructure. It does not touch production data, production containers, or the production image tag.

The canonical example is `scriptorium-dev`. Replace `scriptorium` and `scriptorium-dev` with the app and review names for another service.

## Rules that keep review instances safe

- Deploy committed content. A commit hash is the only useful provenance for a review image.
- Tag the image immutably, for example `review-<short-sha>` or `<branch>-<short-sha>`. Never use `latest`.
- Use a separate service name, container name, compose project, and ZFS dataset.
- Never copy the production database or production dataset into the review dataset.
- Keep secrets out of git. Copy only the secrets the review needs, and copy them with `scripts/compose-env.py` so values are not printed.
- Make the exposure decision explicit. If the review surface includes public share links or public reference pages, Authentik forward-auth can break the feature under review.
- Treat registration and guest access as separate product behavior. In scriptorium, `REGISTRATION_OPEN=false` also disables `/api/guest`.
- Tear down the instance after review. Public review instances accumulate spam, stale code, and forgotten credentials.

## 1. Build and push the review image

Run these commands from the app worktree that contains the branch under review:

```bash
short_sha=$(git rev-parse --short=7 HEAD)
image="git.paynepride.com/nic/<app>:review-${short_sha}"
docker --context ghost build -t "$image" .
docker --context ghost push "$image"
docker --context ghost image inspect "$image" --format '{{.Id}}'
```

Keep the image id. The deployed container must run that image id later.

If the worktree is dirty, stop and commit first. A hash plus unrecorded edits is not reproducible review provenance.

## 2. Provision the service infrastructure

Run the mechanical provisioner from `homelab-mono`:

```bash
python3 scripts/provision-service.py <app>-dev
```

For parallel review instances, use `<app>-dev-<topic>` instead of `<app>-dev`. The provisioner creates the compose scaffold, ZFS dataset, sanoid registration, vault replication entry, and `compose/services.csv` row. It is idempotent.

## 3. Edit the review compose file

Edit `compose/ghost/<app>-dev/docker-compose.yml`:

1. Set `image:` to the immutable review image.
2. Keep the bind mount on the generated `/tank/encrypted/docker/<app>-dev-zfs` path.
3. Keep `env_file: .env`.
4. Keep the service on the external `phantomlink` network.
5. Set the Traefik host to `<app>-dev.paynepride.com`.
6. Add a container healthcheck when the app has one.

Do not commit a real `.env`. Commit only `.env.example` with nonsecret shapes and comments.

## 4. Choose the exposure and account model

Pick one model and write it in `compose/ghost/<app>-dev/README.md`:

- **Forward-auth** when the whole review should be private and the app does not need unauthenticated routes.
- **Native OIDC** when the app supports it and the review should be private.
- **Deliberate public edge** when public application routes are part of the review surface. The application must still protect private data with its own accounts.

For scriptorium review instances, use deliberate public edge plus application auth when share links or `/hymns/` are part of the review. If reviewers need **Try it first**, set `REGISTRATION_OPEN=true`; closing registration also disables guest workspaces. Prefer a manually seeded review account when reviewers do not need guest access.

## 5. Configure the host-local environment

List keys without exposing values:

```bash
scripts/compose-env.py keys <app>-dev
```

Set nonsecret values:

```bash
printf '%s\n' \
  'BASE_URL=https://<app>-dev.paynepride.com' \
  'REGISTRATION_OPEN=false' \
  | scripts/compose-env.py set <app>-dev --stdin
```

Copy selected secrets from the production service without printing them:

```bash
scripts/compose-env.py copy <app> <app>-dev ESV_API_KEY
```

Copy only keys the review needs. Do not copy SMTP credentials unless email behavior is part of the review.

For scriptorium semantic-search review, use the existing self-hosted Ollama service. Add the embedding model if it is absent; pulling a model is additive and shared with other Ollama users:

```bash
ssh ghost "docker exec ollama ollama list | grep -q '^nomic-embed-text' || docker exec ollama ollama pull nomic-embed-text"
```

Then set the embeddings environment:

```bash
printf '%s\n' \
  'EMBEDDINGS_URL=http://ollama:11434/v1/embeddings' \
  'EMBEDDINGS_MODEL=nomic-embed-text' \
  'EMBEDDINGS_TIMEOUT_MS=10000' \
  'EMBEDDINGS_COOLDOWN_MS=10000' \
  | scripts/compose-env.py set <app>-dev --stdin
```

`ollama` resolves over the shared `phantomlink` Docker network. Verify reachability from the deployed container before treating semantic search as working.

## 6. Commit, push, and deploy the review compose

The operational checkout on ghost deploys from `homelab-mono` `main`, so the review compose must exist there before deployment:

```bash
git add compose/ghost/<app>-dev compose/services.csv
git commit -m '<app>-dev: provision review deployment'
git push
ssh ghost 'cd /home/nic/homelab-mono && git pull && cd compose/ghost/<app>-dev && docker compose up -d'
```

Do not stage unrelated dirty files. Check `git status` before committing. Docker Compose can report success before replacement finishes. Verify real Docker state rather than trusting the command output.

## 7. Verify the deployment

Check the container, image, health, and route:

```bash
ssh ghost 'docker inspect <app>-dev --format "{{.Image}} {{if .State.Health}}{{.State.Health.Status}}{{end}}"'
curl -sk -o /dev/null -w '%{http_code}\n' "https://<app>-dev.paynepride.com/healthz"
```

The image id must match the id recorded after the build. The healthcheck can take 20 to 30 seconds. Traefik can return 404 during that window.

Check that the expected environment keys entered the container without printing values:

```bash
ssh ghost 'docker exec <app>-dev sh -c "env | grep ^EMBEDDINGS_ | cut -d= -f1 | sort"'
```

Check data isolation structurally. The container's `/data` mount source must be the review dataset, and the dataset must exist as its own ZFS dataset:

```bash
ssh ghost 'docker inspect <app>-dev --format "{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}"'
ssh ghost 'zfs list tank/encrypted/docker/<app>-dev-zfs'
```

Do not treat filenames as evidence of isolation; both instances can use the same database filename inside different datasets. Then run the app smoke test and one real browser or API pass over the feature under review.

## 8. Seed review content

Use the app API or an app-owned seed script. Do not copy production data.

For scriptorium, follow `docs/review-seeding.md` in the scriptorium repo. That document captures the seeded account, sample documents, share comments, and verification queries used for feature review.

## 9. Tear down after review

Confirm with the user that the review database and uploaded files are disposable. Then follow the teardown order in the `homelab-new-service` skill:

1. Stop and remove the review containers with `docker compose down` in the review compose directory.
2. Revert the sanoid and vault replication lines in `zfs-ops`, push, and pull on ghost-vault.
3. Unmount and destroy the review ZFS dataset.
4. Remove the compose directory and `services.csv` row.
5. Decide whether the immutable review image stays in the registry as evidence. Registry tag cleanup is not currently encoded.

The historical Komodo deletion sequence is recorded in `AGENTS.md` for archaeology only. Komodo is retired; do not start it to tear down a review instance.

## Definition of done

A review deployment is done only when all of these are true:

- the container is healthy on the immutable review image;
- production still runs separately and unchanged;
- the review data lands only in the review ZFS dataset;
- the expected env keys are present inside the container;
- the public or private exposure model matches the written decision;
- the feature under review passes one live browser or API check;
- the handoff names credentials, seeded content, known limitations, and the teardown decision.
