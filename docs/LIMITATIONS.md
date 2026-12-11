# Honest limitations
* **LLMs**: Gemini/Groq are called over HTTPS exactly as documented, but this build was verified with mocked HTTP only (no keys). Check model names (`GEMINI_MODEL`, `GROQ_MODEL`) against current provider docs.
* **Embeddings**: default `hash` embedder is not truly semantic (paraphrases with no shared words can be missed). Use sentence-transformers/Gemini embeddings for production recall and measure with `/rag/evaluate`.
* **MySQL**: no row-level security (isolation is application-level + tested). Verified on MariaDB 10.11; MySQL 8.4 is expected to work but was not run. Audit triggers need the DB user to be unable to `DROP TRIGGER` in production.
* **Payments**: Razorpay is coded against its public API/webhook signature scheme but never run against Razorpay; use the mock gateway for local demos only. Plan prices/limits are examples.
* **SSO/OIDC, SFTP, Docker Compose, OTLP/Sentry**: implemented/wired, not exercised here.
* **Email**: no SMTP configured by default; in dev, tokens are returned in API responses (`EXPOSE_DEV_TOKENS`). Turn that off and configure SMTP for real use.
* **OCR**: Tesseract quality depends on scan quality; OCR values are never trusted until a person verifies them. Extraction is rule/regex-based (leases, invoices, maintenance, ownership) — unusual layouts need new patterns.
* **Agent node timeouts** abandon (cannot kill) a stuck thread. Rate limiting is per process (use a gateway for multi-replica deployments).
* **Currency conversion** uses a static table (`FX_TO_INR`) — replace with a rates feed for multi-currency portfolios.
* **Frontend** verified in jsdom, not in a real browser; no automated visual/accessibility audit.
* **Not implemented:** S3/object storage (files live on local disk or a shared volume), PostgreSQL-style row-level security (MySQL has none), per-field encryption beyond connector credentials, data-warehouse export, a transactional outbox for audit records.
* **Vector DB deployment:** embedded Chroma/FAISS must be used by ONE API process (they keep per-process state); several workers/replicas need a Chroma **server** (`CHROMA_HOST`). `pip-audit` reports 5 advisories for `chromadb 1.5.9` that concern its HTTP server (see root SECURITY.md) — keep that server private.
* **Audit durability:** audit records are written right after the business commit; a process crash in that window loses that record (it is logged at ERROR).
* **Performance (indicative only):** on a small 2-vCPU sandbox with 20 concurrent clients the API sustained ~65 req/s (p95 ≈ 0.8 s) mixing list endpoints, analytics and RAG retrieval with 0 errors, in both embedded and Chroma-server modes. Treat as a smoke test, not a capacity plan.
