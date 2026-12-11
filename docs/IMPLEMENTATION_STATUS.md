# Implementation status (against the 10-phase brief)
Legend: ✅ implemented **and tested here** · 🟡 implemented, not exercised against the real external system · ⛔ not implemented
| Phase / item | Status | Notes |
|---|---|---|
| 1 Multi-org, register/onboarding, login, refresh rotation, revocation, lockout, invitations, reset, email-verification flow, profile, suspend/remove, 6 roles RBAC, ABAC, MFA(TOTP), settings | ✅ | 13 auth tests + RBAC tests |
| 1 OAuth2/OIDC | 🟡 | code complete, needs a real IdP |
| 1 Cross-tenant tests | ✅ | properties, conflicts, imports, docs, RAG, agents, MCP, concurrent interleaving |
| 2 CSV/Excel/JSON upload, validation, size/type/magic checks, duplicate detection, preview, mapping, row errors, normalization (address/currency/area), batches, retry/resume/cancel/rollback/strict, history | ✅ | |
| 2 Webhooks (HMAC), REST connector, DB connector (read-only SELECT), scheduler, credential encryption | ✅ | REST via mocked transport; scheduler thread/Celery beat wired |
| 2 Celery + Redis worker | ✅ | real worker + Redis import verified; eager-mode unit test |
| 2 SFTP | 🟡 | needs `paramiko` and a server |
| 3 Master records, identifiers, exact+fuzzy matching, thresholds, reversible merge, conflicts, provenance, severity, assignment, resolution history, quality metrics, rules engine, anomalies, source reliability | ✅ | |
| 4 PDF text, OCR (Tesseract), classification, extraction (lease/invoice/maintenance/ownership), page evidence, Pydantic validation, versions, correction, reprocess, publish | ✅ | OCR tested with a real scanned PDF |
| 5 Chunking, embeddings, Chroma/FAISS, MySQL FULLTEXT + BM25, hybrid RRF, filters, rerank, citations, freshness, evidence score, evaluation, tenant isolation, insufficiency | ✅ | default embedder is lexical-hash; sentence-transformers/cross-encoder 🟡 |
| 5/6 Gemini & Groq | 🟡 | HTTP formats unit-tested with mocks; never called live |
| 6 7 LangGraph agents, checkpoints, retries, timeouts, approval, resume, telemetry; MCP (9 tools) | ✅ | |
| 7 Review queue, comments, approvals (SoD), notifications, SLA/escalation, lineage, audit explorer/export/verify, retention, deletion workflow, compliance | ✅ | |
| 8 Dashboards, portfolio analytics, source comparison, trends, 6 reports × CSV/XLSX/PDF with audit | ✅ | |
| 9 Plans, trial, limits (users/storage/API/docs/AI tokens), metered invoice, webhooks+signature+idempotency, failure handling, upgrade/downgrade | ✅ | mock gateway end-to-end |
| 9 Razorpay live flow | 🟡 | request/signature scheme implemented, never run against Razorpay |
| 10 Dockerfile, Compose, CI, health/ready/metrics, rate limit, headers, CORS, prod guards, backup/restore (tested), alerts, load test (run), bandit (run), pip-audit (run) | ✅/🟡 | Compose not run (no Docker here) |
| 10 S3 storage, tracing backend, Sentry | ⛔/🟡 | storage is local disk/shared volume; OTel/Sentry wired only |
| 10 PostgreSQL RLS | ⛔ | not applicable to MySQL — see TENANT_ISOLATION.md |
| Logging system | ✅ | 19 tests incl. multi-process, redaction, rotation, fallback |
| Frontend (26 listed pages) | ✅ | rendered in jsdom for all 6 demo roles; not in a real browser |
