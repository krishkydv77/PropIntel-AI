# Architecture

```
Browser (HTML/CSS/JS SPA)  ──►  FastAPI  ──►  MySQL (tenant-scoped rows, Alembic)
                                   │   ├──►  Chroma / FAISS   (vectors, 1 collection per tenant)
                                   │   ├──►  Gemini / Groq     (answers; optional)
                                   │   └──►  Celery + Redis    (background imports; optional)
MCP client (Claude Desktop) ──► MCP server (stdio) ──► same tool layer ──► same DB
```

## Request flow
`RequestContextMiddleware` (request/correlation ids, access log) → `RateLimitMiddleware` → `SecurityHeadersMiddleware` → router → `require(permission)` dependency → service → repository/ORM.
Tenant (organization) comes **only** from the signed JWT + a live DB check of session, user and membership. Client-supplied org ids are never trusted.

## Core domain idea
1. **Records are immutable observations** (`property_records`): one row per source per import row. Nothing is ever overwritten.
2. **Entity resolution** attaches each record to a `properties` master (identifier → exact normalized key → guarded fuzzy match; different unit numbers never match; ambiguous matches become *candidates* for a human).
3. **Conflict engine** compares the latest record per source per field (rent, area, occupancy, owner, type) with tolerances/normalization. Disagreement ⇒ a `conflict` with scored candidates and an **advisory** recommendation. `auto_resolve_allowed` is always false.
4. **Golden fields** (`golden_fields`) hold the trusted value + provenance (source, record, method, who decided, when). They are created automatically only when sources *agree* (or there is a single source); disputed fields stay empty until a human decides (high/critical needs a second approver).
5. **Documents** → text (PyMuPDF) / OCR (Tesseract) → rule-based extraction with page evidence → validation → human verification → *publish* as a high-authority source record.
6. **RAG** indexes document pages, source records and conflicts as chunks. Answers are generated only from retrieved evidence, with citations, an insufficiency threshold, a numeric hallucination guard and an extractive fallback.

## Multi-tenancy
Every business table has `org_id`; every query is filtered by the principal's org. MySQL has no row-level security, so isolation is enforced in application code and covered by tests (cross-tenant reads/writes for properties, conflicts, imports, documents, RAG, agents, MCP). Vector collections are per tenant and chunk rows are re-checked against `org_id` after vector search. ABAC (`cities` attribute) further restricts properties, conflicts, documents, analytics, RAG and MCP.

## Operational notes
* One API process with embedded Chroma/FAISS, or any number with a Chroma server.
* `import_jobs`, agent runs and audit writes are idempotent/restartable; imports commit in batches.

## Background jobs
`JOB_BACKEND=thread` (default, no infra) | `inline` (tests) | `celery` (Redis). Imports commit in batches (`IMPORT_BATCH_SIZE`) and store `rows_processed`, so retry resumes where it stopped; strict mode / rollback purge everything an import created.

## Agents
LangGraph `StateGraph` per agent: `START → route → node₁ → … → END`. After each node the state is saved in `agent_checkpoints` and a telemetry row in `agent_steps`. A failed run is resumed from the failed node; a run that needs approval halts, creates an `approval_request`, and resumes at the `apply` node only after a *different* person approves.
