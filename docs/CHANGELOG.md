# Changelog
## 3.0.0 — enterprise rewrite (this release)
Replaced the single-tenant MVP with a multi-tenant platform. Stack changes requested for this build: **PostgreSQL → MySQL/MariaDB**, **pgvector → ChromaDB or FAISS**, **Next.js → HTML+CSS+vanilla JS**, **LLM → Gemini or Groq**.
### Original MVP feature → where it lives now
| Original (v1/v2 MVP) | Now |
|---|---|
| `POST /ingest` CSV/XLSX with alias mapping | `/imports/preview → /start` (mapping UI, validation, resume/cancel/rollback), webhooks, REST/DB/SFTP connectors |
| fuzzy entity resolution `/resolve` | resolver at import time + `/entities/scan`, human-confirmed, **reversible** merges |
| conflict detection `/conflicts/detect`, review | conflict engine with scored *advisory* recommendation, severity, SLA, approvals, history |
| quality completeness/freshness | + consistency, validity rules engine, anomalies, snapshots, source reliability |
| lease PDF draft extraction | documents module: OCR, classification, page evidence, Pydantic validation, versions, correction, publish |
| TF-IDF `/ask` | hybrid vector+keyword RAG with citations, insufficiency handling, hallucination guard |
| LangGraph pipeline | 7 LangGraph agents, persisted checkpoints, approval/resume |
| read-only MCP server | tool-scoped, rate-limited, audited MCP with approval-gated writes |
| JWT + 3 roles, audit log | 6 roles + ABAC, refresh rotation, MFA, OIDC, hash-chained immutable audit |
| Streamlit dashboard | 20-page HTML/CSS/JS app |
Nothing from the original feature set was dropped. Data from the old SQLite database is **not migrated automatically** (different schema); re-import the source files.
