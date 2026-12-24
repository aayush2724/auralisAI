# auralisAI

A React and TypeScript client with a FastAPI backend for sales conversations, chat history, classification, analytics, and knowledge-base retrieval. This reconstruction uses the reviewed `codex-fix-ruff-import-order` tree as a source inventory; it does not retain that commit's history.

## Configuration

Copy `.env.example` to a private `.env` file and supply secrets through a trusted secret manager. Required credentials are intentionally blank in the template. Do not commit populated environment files. `DATABASE_URL`, `JWT_SECRET_KEY`, and any provider credentials must be configured before the corresponding feature is enabled.

## Operational status

This source reconstruction is not runtime-qualified. Database schema setup, user seeding, retrieval-index creation, model acquisition, CI, and deployment are not started automatically by this source tree. The existing vector index and screenshots were not included because their binary contents could not be inspected through the available connector. Retrieval is explicitly unavailable until an index is rebuilt and independently qualified.

Do not deploy this tree until credential remediation, authentication/ownership review, dependency provenance review, and the runtime qualification work recorded in the review package are complete.

## Security hardening

See [SECURITY_REVIEW.md](SECURITY_REVIEW.md) for the reviewed snapshot, fixes,
remaining deployment blockers, migration steps, and validation limits.
