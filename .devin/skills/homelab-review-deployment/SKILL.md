---
name: homelab-review-deployment
description: Deploy, verify, seed, or tear down a temporary isolated review instance for an unmerged branch on ghost. Use for dev URLs, review deployments, preview instances, branch review environments, or questions about the scriptorium-dev pattern.
---

# homelab-review-deployment

Use this skill for temporary branch review environments. Use `homelab-new-service` for permanent services.

## Required path

Read `docs/review-deployments.md` before acting and follow it as the canonical how-to. It covers image provenance, provisioning, exposure, host-local environment setup, verification, seeding, and teardown.

Non-negotiables:

- Build from committed content and deploy an immutable image tag.
- Use a separate service name, container, compose project, and ZFS dataset.
- Leave production containers, production data, and the production `latest` image flow untouched.
- Never copy production data into the review dataset.
- Use `scripts/compose-env.py` for environment reads and writes so secret values are not printed.
- Write down the exposure and account-model decision in the review service README.
- Verify the deployed image id, container health, env keys, data isolation, and one live feature path.
- Hand over credentials, seeded content, caveats, and the teardown decision together.

When this path changes, update `docs/review-deployments.md` and this skill in the same commit.
