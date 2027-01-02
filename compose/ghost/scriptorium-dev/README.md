# scriptorium-dev

Temporary public review deployment for scriptorium feature review; the current review is the public verse study hub.

Reusable path: `docs/review-deployments.md`. This README records only this instance's current decisions and state.

SSO decision: **deliberately public at the edge, application-authenticated inside**.
Authentik forward-auth would break the product's public share links and public
`/hymns/` and `/verse/` pages, which are part of the review surface. The app enforces its own
accounts for private libraries. Registration is temporarily open on this dev
instance because scriptorium gates the one-click guest endpoint behind the same
REGISTRATION_OPEN setting. No SMTP is configured, so normal signups cannot verify;
the practical public surface is throwaway guest workspaces. A manually provisioned
verified account also exists for the seeded review library.

Data is isolated in `tank/encrypted/docker/scriptorium-dev-zfs` and must not be
seeded from or mixed with production `scriptorium-zfs`.

Image: immutable review tag `git.paynepride.com/nic/scriptorium:review-151c98b`.
Semantic search points at the existing self-hosted `ollama` container using
`nomic-embed-text`; no hosted embeddings provider is used. Bare `ollama` resolves
over the shared `phantomlink` docker network.

The seeded review credential is local-only at
`~/.local/share/devin/scriptorium-dev-review-credentials` (mode 0600); it is not
committed. This stack is temporary and should be torn down after the current review.
