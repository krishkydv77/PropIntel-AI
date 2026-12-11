# Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `Can't connect to MySQL server` | MySQL not running, wrong `DATABASE_URL`, or user lacks grants (`GRANT ALL ON propintel.* …`) |
| `Table '…' doesn't exist` / `/ready` degraded | run `alembic upgrade head` |
| `Access denied for user` | password in `.env` differs from the MySQL user's password |
| 401 right after login | system clock skew > a few seconds, or `SECRET_KEY` changed (sessions invalid) |
| 429 on login | rate limit / lockout (5 bad passwords → 15 min); wait or restart in dev |
| 402 “Plan limit reached” / “Subscription expired” | trial ended or limit hit → Billing page (mock gateway simulates payment) |
| Scanned PDF has no text | Tesseract not installed / not on PATH (`tesseract --version`) |
| AI answers say “extractive” | no `GEMINI_API_KEY`/`GROQ_API_KEY` set — expected; set a key and `LLM_PROVIDER=auto` |
| Answers say “insufficient evidence” for obvious questions | data not imported/indexed yet, or hash embeddings missing a paraphrase → use real embeddings, check `/rag/status`, `POST /rag/reindex` |
| Weird vector errors after changing embedding backend | run `POST /rag/reindex` (collections are per embedding model) |
| Several workers and stale/missing search results | embedded Chroma/FAISS is single-process → use `CHROMA_HOST` server mode |
| Import stuck in `queued` with Celery | worker not running / `REDIS_URL` wrong / worker started without `JOB_BACKEND=celery` on the API |
| Logs missing | check `LOG_DIR` is writable (the app falls back to terminal-only and prints a warning) |
| `email-validator` rejects an address | reserved domains such as `.local`/`.test` are refused — use a real-looking domain |
