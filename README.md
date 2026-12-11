# PropIntel AI — property data intelligence platform

Multi-tenant SaaS that merges property data from many sources (CRM, property managers, leases/PDFs, APIs), **detects conflicts instead of overwriting them**, keeps full provenance for every trusted value, and answers questions with cited evidence.

| Layer | Technology |
|---|---|
| Database | **MySQL / MariaDB** (SQLAlchemy 2 + Alembic). SQLite only for fast unit tests |
| Vector DB | **ChromaDB** (default) or **FAISS** — one collection/index per tenant |
| Keyword search | MySQL **FULLTEXT** (BM25 fallback) → hybrid retrieval with Reciprocal Rank Fusion |
| LLM | **Google Gemini** or **Groq** (plain HTTPS, automatic fallback) — or *extractive mode* with no key at all |
| Agents | **LangGraph** workflows with MySQL-persisted checkpoints, retries, human approval gates |
| Tool access | **MCP server** (stdio + HTTP) with scoped tokens |
| Backend | FastAPI, Pydantic v2, Celery + Redis (optional), PyMuPDF + Tesseract OCR |
| Frontend | **Plain HTML + CSS + JavaScript** (no build step) served by the API at `/` |

## Quick start
Read **`run.txt`** — it contains every step (install, MySQL setup, run, and a feature-by-feature test script with sample files and expected results).

```
# Linux/macOS                      # Windows PowerShell
./start.sh --seed                  .\start_windows.ps1 -Seed
```
Then open http://localhost:8000 and sign in with `admin@demo.example.com` / `Demo-Passw0rd!`.

## What is in the box
`backend/app/modules/` — auth · organizations · users · ingestion · connectors · properties · intelligence (conflicts, matching, quality) · documents · rag · agents · mcp · governance · analytics · billing.
`frontend/` — SPA (20 pages). `docs/` — architecture, security, data model, AI workflows, logging, testing, honest limitations. `data/sample/` — sample files used in run.txt.

## Status — what has actually been verified
* **156 automated tests** pass on SQLite *and* on MariaDB 10.11 with the schema built by the Alembic migration (FULLTEXT index and audit triggers included).
* Real server end-to-end script (`backend/scripts/e2e_check.py`), Celery+Redis background import, and a jsdom UI test that renders every page for each of the 5 demo roles.
* **Not verified here (be aware):** live calls to Gemini/Groq (no keys in the build environment — requests/responses are tested against mocked HTTP in the documented formats), live Razorpay, OIDC with a real IdP, SFTP, Docker Compose, MySQL 8.4 specifically (tested on MariaDB), real-browser rendering. See `docs/LIMITATIONS.md`.
