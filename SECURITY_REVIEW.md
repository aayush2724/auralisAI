# AuralisAI security review — 24 December 2026

What this repo does: A React client and FastAPI service support sales conversations,
stored chat history, classifications, analytics, and document retrieval. This review
assumes multiple authenticated users and a public HTTPS ingress.

## Source and scope

GitHub cloning failed because network access/DNS is blocked in this session. This
working copy was cloned, without shared object hardlinks, from the local recovery
mirror `security-incident-closure/git-f24d/auralisai-maint.git` at
`fa23a616cbeeed2b9832a3a322543af699f0b374`, on branch `security/hardening`.
It includes the recovery reconstruction `a9cfcef`. It is **not verified against the
current GitHub branch**, and contains only the reconstructed history.

Reviewed: authentication, role guards, HTTP and WebSocket chat routes, session
persistence, analytics, browser authentication and response handling, knowledge-base
entry points, image helpers, outbound webhooks, dependency manifests, and container
configuration. No production systems, credentials, or user data were accessed.

## Fixed in this working copy

| Concern | Previous behavior | Change |
| --- | --- | --- |
| Cross-user analytics | Every admin received global aggregates. | Store owner/workspace on new events and bind both to all six dashboard queries and turn counts. Legacy unscoped events are excluded. |
| Events from rejected writes | Analytics and handoff tasks started before session ownership was checked during save. | Emit events only after a successful save in both transports; delivery is awaited rather than spawning unbounded tasks. |
| Stale WebSocket authorization | Expired tokens, deleted users and demoted roles remained usable after the initial handshake. | Revalidate against the token and database on every turn; reject unauthorized origins before authentication. Fixed the missing `os` import that broke this handler. |
| WebSocket resource bounds | No application frame limit or idle timeout; the per-user throttle map grew indefinitely. | 16 KiB message limit, 60-second idle timeout, expired-entry pruning, and a 10,000-entry map cap. Container/development server frame limits match. |
| Weak/truncated passwords | Signup accepted empty passwords and bcrypt silently truncated passwords over 72 bytes. | New passwords require 12+ characters and at most 72 UTF-8 bytes. Login rejects oversized passwords; hashing/verification run outside the async event loop. Client hints match. |
| Authentication configuration | Any nonempty signing key and arbitrary configured signing algorithm were accepted; tokens without expiry could be accepted. | Require a key of at least 32 bytes, HS256, a 1–1440 minute lifetime, and required expiry/subject claims. Existing database roles remain authoritative. |
| Signup failures | The returned SQLAlchemy row was indexed as a dictionary; duplicate signup races could produce a server error. | Use row attributes, normalize email consistently and return a conflict for duplicate inserts. |
| Seed account overwrites | Manual seed helpers could reset an existing password or promote/demote an existing account. | Insert only; existing accounts are left intact. Startup still performs no schema/seed writes. |
| Discarded database TLS policy | URL parsing silently removed `sslmode` and `channel_binding`. | Translate `sslmode` to asyncpg's supported `ssl` argument; reject conflicting settings and unsupported channel binding explicitly. |
| Request-body exhaustion | Schema limits applied after the full request had been read and parsed. | Bound streamed/chunked HTTP bodies to 64 KiB and body collection to ten seconds before routing. |
| Sensitive responses | Validation errors could echo submitted passwords/text; responses had no explicit cache prevention; metrics were public. | Remove input/context from validation errors, send `Cache-Control: no-store` and `nosniff`, and require an admin token for metrics. |
| Account-switch race | A delayed request could display the previous account's data or log out the next account on a late 401. | Discard responses/errors whose request token no longer matches; discard stale WebSocket messages too. |
| Duplicate chat side effects | The client automatically retried failed chat POSTs, including ambiguous timeouts after a successful server save. | Send each HTTP chat POST once. |
| Container/secret exposure | API ran as root; build contexts could include local environment/key files; database password could be unset. | Run API as a dedicated user, drop its capabilities, deny privilege escalation, exclude environment/private-key files, require a Compose database password, and ignore secret files in Git. Removed redundant unpinned pip reinstall steps. Nginx suppresses version banners and sends basic browser security headers. |

TLS reference: asyncpg documents the `ssl` modes, including the distinction between
`require` (encryption without certificate verification) and `verify-full` (certificate
and hostname verification): https://magicstack.github.io/asyncpg/current/api/index.html#asyncpg.connect.

## Must fix before deployment

1. **Knowledge-base safety and functionality are still blocked.**
   `server/src/rag/retriever.py`, `kb_store.py`, `ingest.py`, and the KB HTTP routes
   intentionally reject operations in the inherited recovery snapshot. Chat requires
   retrieval and can return 503. Keep those gates until a non-executable index format,
   source provenance, upload validation, and tenant isolation have been implemented
   and tested. Restoring the old pickle/archive loading would undo the recovery protections.

2. **Dependency and deployment provenance remain unqualified.**
   `server/requirements.txt` contains many unpinned dependencies, and container images
   use mutable tags. The frontend has a lockfile, but a current registry vulnerability
   check failed with `EAI_AGAIN`. Resolve and audit exact production dependencies and
   supported base images on a network-enabled trusted builder; commit reproducible
   locks/digests and qualify the resulting containers. This review does not assert
   that any particular dependency has a current published vulnerability.

3. **Concurrent updates can lose conversation history.**
   Both chat transports load a session and later replace its full message list in
   `save_session()`. Two simultaneous turns can read the same history and overwrite
   each other's additions. Use database-backed version checks or transactional message
   appends before enabling concurrent production chat. A process-local lock would not
   solve this across workers.

4. **Production abuse controls need shared enforcement.**
   `utils/limiter.py` uses process-local HTTP limits; the WebSocket quota is separate
   and process-local too. Multiple workers, transports or connections can multiply
   the allowance, and synchronous inference can occupy the API event loop. Add shared
   user/IP quotas, connection/concurrency limits and provider spending caps at the
   service/ingress layer; qualify inference scheduling and timeouts under load.

## Should fix

5. **Unbounded history and retention increase resource and privacy exposure.**
   `list_sessions()` reads all matching sessions including their full message blobs;
   sessions and event history have no automatic retention policy. Add pagination,
   bounded history retrieval and an explicit retention/deletion policy before storing
   substantial customer data. The authenticated session delete endpoint does not
   remove associated analytics rows.

6. **Recovery and operational state cannot be established from this checkout.**
   The inherited README explicitly requires credential remediation and runtime
   qualification. No active credentials were found or used here. Confirm any required
   credential rotation/revocation, production roles, database/network isolation, HTTPS,
   CORS origins, backups and restoration using the actual deployment. Removed original
   deployment/workflow files and excluded artifacts are outside this snapshot.

## Apply and validate

These changes are local; nothing has been pushed or deployed.

- For an existing database, apply
  `server/migrations/20261224_analytics_scope.sql` **before** running this code.
  It adds nullable ownership columns and an index; it does not delete or guess the
  ownership of old events. On a large events table, schedule index creation appropriately.
  New databases must still be explicitly initialized using the existing reviewed
  schema helpers; application startup does not initialize them.
- Supply a randomly generated signing key of at least 32 bytes. Changing the key
  invalidates existing tokens. Reset legacy passwords exceeding bcrypt's 72-byte
  limit; they are now rejected rather than silently truncated. Seed helpers no
  longer change existing credentials or roles.
- Configure exact `ALLOWED_ORIGINS`, remote database TLS (prefer `verify-full` with
  the appropriate trusted CA), and authenticated metrics scraping. A DSN containing
  `channel_binding` now fails explicitly instead of silently dropping it.
- Browser/container settings must be tested against the actual HTTPS ingress. API
  body/frame limits are deliberate; future qualified uploads must define their own
  bounded upload path.

Commands with qualified dependencies installed:

```sh
cd server
python -m unittest discover -s security_tests -v
# From client/:
node security-tests.mjs
npm run build
```

## Validation evidence

- **19 backend security regressions passed**, exercising actual authentication,
  schemas, HTTP ASGI requests, WebSocket handlers, streamed body limits, seed behavior,
  TLS argument handling and analytics isolation. Analytics queries execute against
  SQLite with PostgreSQL date syntax adapted; database/auth boundary calls use mocks.
  These are not live PostgreSQL or TLS handshake tests.
- **3 client regressions passed**: account-switch response isolation, stale 401
  handling and a single POST attempt after a timeout. The harness executes the actual
  transpiled API client with a mocked auth store and controlled Axios adapters.
- **TypeScript project checking, the Vite production build, changed-client-file lint,
  Python compilation, and `git diff --check` passed.** Vite emitted existing bundle-size
  and browser-data-age warnings.
- **150 selected unit tests passed.** Eight prompt tests previously failed on both
  the base and the hardened tree because they opened the disabled index. The prompt
  tests now simulate an empty lookup. A separate security test checks that the
  real retrieval entry point still rejects an unqualified index. The other 127
  existing tests are outside this workflow.
- The GitHub Actions workflow runs these checks on push, pull request, manual
  dispatch and Mondays at 04:17 UTC. It uses read-only repository permissions.
  The advisory job checks the client lockfile, Python test lock and resolved
  server requirements. Hosted runs and registry advisories remain unverified.
  The CI lock targets CPython 3.12 on Linux x86-64. A fresh offline installation
  verified the cached wheel hashes and passed pip check. Production dependencies
  still use server/requirements.txt.
- A high-confidence private-key/provider-token pattern scan of **151 tracked snapshot
  files found no matches**. This does not cover arbitrary secrets, excluded artifacts,
  GitHub history, deployment variables or externally stored data.
- Used the previously cached Python 3.12 runtime/packages and frontend dependencies.
  The cached frontend lockfile exactly matches this checkout. The CI lock uses the cached test dependency set. A threaded TestClient run stalled in the cached runtime;
  completed HTTP checks use HTTPX ASGITransport and WebSocket checks use the real
  Starlette WebSocket handler without that threaded transport.
- Remote cloning, current dependency-advisory checks, container build/runtime checks
  and real provider/database/Redis tests were unavailable. Podman could not initialize
  under the sandbox's filesystem permissions. No live attack traffic was sent.

Verdict: Concrete authentication, privacy and resource-boundary fixes are ready for
review locally. This recovery snapshot is not deployment-qualified; the remaining
index, dependency and operational work above is required before production use.
