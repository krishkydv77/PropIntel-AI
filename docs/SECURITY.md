# Security model

| Area | Implementation |
|---|---|
| Passwords | bcrypt (cost 12) over a SHA-256 pre-hash; strength policy; constant-time-ish login for unknown emails |
| Sessions | 30-min JWT access token bound to a server-side session; 14-day **rotating** refresh tokens with **reuse detection** (reuse revokes all sessions); logout/“sign out everywhere”; revocation on password reset/change, suspension, removal |
| Brute force | account lockout (5 failures → 15 min), per-IP rate limits (strict on auth endpoints) |
| MFA | TOTP (RFC 6238) implemented; secret encrypted at rest |
| SSO | OIDC authorization-code flow implemented (needs your IdP; untested against a real one) |
| RBAC | 6 roles × 35 permissions, matrix visible in the UI and `GET /roles`; admins cannot grant a role above their own or modify higher roles |
| ABAC | `cities` attribute restricts data access; separation of duties on approvals (nobody approves their own request) |
| Tenant isolation | org from token only; org-filtered queries; per-tenant vector collections; tests for every module |
| Input safety | Pydantic validation; ORM parameterization (no string SQL except fixed FULLTEXT/FOR UPDATE statements with bind params); upload allow-lists + magic-byte checks + size limits; sanitized file names; no `innerHTML` in the frontend; strict CSP |
| CSV/Excel injection | export cells beginning `= + - @` are prefixed with `'` |
| SSRF | REST connectors may not reach private/loopback/link-local addresses; DB connector accepts a single read-only `SELECT` |
| Secrets | connector credentials Fernet-encrypted; never returned by the API; logs redact passwords, tokens, JWTs, API keys, DB URLs, card numbers |
| Webhooks | HMAC-SHA256 signatures (constant-time compare); payment events idempotent by event id |
| Audit | append-only hash chain per org; ORM blocks update/delete; MySQL triggers reject UPDATE/DELETE; records are written **after the business transaction commits** (so rolled-back actions leave no “success” record) in a short separate transaction guarded by a per-org MySQL advisory lock (no row locks → no deadlocks with business transactions; the chain stays consistent across workers); `GET /audit/verify`. Trade-off: a crash between the business commit and the audit write can lose that one record (logged at ERROR); use a transactional outbox if you need stronger guarantees |
| Prompt injection | evidence is delimited and declared untrusted in the system prompt; answers must cite evidence; numbers not found in evidence are rejected; retrieval is tenant/ABAC-filtered **before** any text reaches the model, so an injected instruction cannot widen access |
| Production guards | refuses to start with the default `SECRET_KEY`, `EXPOSE_DEV_TOKENS=true`, or the mock payment gateway |

Known gaps are listed honestly in `LIMITATIONS.md`.
