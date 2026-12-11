# Environment setup

## Windows (PowerShell) — see run.txt for the full walkthrough
```powershell
py -3.12 -m venv backend\.venv ; backend\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
copy .env.example .env          # then edit SECRET_KEY / DATABASE_URL
cd backend ; alembic upgrade head ; python scripts\seed_demo.py ; uvicorn app.main:app --reload
```
Tesseract OCR (optional, for scanned PDFs): install from https://github.com/UB-Mannheim/tesseract/wiki and add it to PATH.
## Linux / macOS
```bash
sudo apt install -y mariadb-server tesseract-ocr     # or mysql-server
./start.sh --seed
```
## Three configurations
| | development | testing | production |
|---|---|---|---|
| `ENVIRONMENT` | development | testing (set by tests) | **production** |
| Database | MySQL `propintel` | SQLite temp file, or MySQL `propintel_test` | managed MySQL, TLS |
| Secrets | `.env` | set in `tests/conftest.py` (fake) | secret manager → env vars |
| `EXPOSE_DEV_TOKENS` | true (no SMTP) | true | **false** (enforced) |
| Payments | mock | mock | razorpay (mock refused) |
| `/docs` | on | on | **off** |

## All settings (environment variables / `.env`)
| Variable | Default | Type |
|---|---|---|
| `APP_NAME` | `PropIntel AI` | str |
| `APP_VERSION` | `3.0.0` | str |
| `ENVIRONMENT` | `development` | str |
| `DEBUG` | `False` | bool |
| `DATABASE_URL` | `(set in .env)` | str |
| `DB_POOL_SIZE` | `10` | int |
| `DB_ECHO` | `False` | bool |
| `SECRET_KEY` | `(set in .env)` | str |
| `ENCRYPTION_KEY` | `` | str |
| `ACCESS_TOKEN_MINUTES` | `(set in .env)` | int |
| `REFRESH_TOKEN_DAYS` | `(set in .env)` | int |
| `MAX_FAILED_LOGINS` | `5` | int |
| `LOCKOUT_MINUTES` | `15` | int |
| `PASSWORD_MIN_LENGTH` | `(set in .env)` | int |
| `CORS_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | str |
| `RATE_LIMIT_PER_MINUTE` | `300` | int |
| `AUTH_RATE_LIMIT_PER_MINUTE` | `20` | int |
| `RATE_LIMIT_ENABLED` | `True` | bool |
| `REQUIRE_EMAIL_VERIFICATION` | `False` | bool |
| `EXPOSE_DEV_TOKENS` | `False` | bool |
| `STORAGE_DIR` | `/home/claude/PropIntel-AI/storage` | str |
| `MAX_UPLOAD_MB` | `15` | int |
| `MAX_PDF_MB` | `25` | int |
| `JOB_BACKEND` | `thread` | str |
| `REDIS_URL` | `redis://localhost:6379/0` | str |
| `SCHEDULER_ENABLED` | `False` | bool |
| `IMPORT_BATCH_SIZE` | `500` | int |
| `VECTOR_BACKEND` | `chroma` | str |
| `VECTOR_PERSIST_DIR` | `` | str |
| `CHROMA_HOST` | `` | str |
| `CHROMA_PORT` | `8000` | int |
| `EMBEDDING_BACKEND` | `hash` | str |
| `EMBEDDING_DIM` | `384` | int |
| `SENTENCE_TRANSFORMER_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | str |
| `RERANKER_BACKEND` | `lexical` | str |
| `CROSS_ENCODER_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | str |
| `LLM_PROVIDER` | `auto` | str |
| `GEMINI_API_KEY` | `` | str |
| `GEMINI_MODEL` | `gemini-2.5-flash` | str |
| `GEMINI_EMBEDDING_MODEL` | `text-embedding-004` | str |
| `GROQ_API_KEY` | `` | str |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` | str |
| `LLM_TIMEOUT_SECONDS` | `45` | int |
| `LLM_MAX_RETRIES` | `2` | int |
| `RAG_MIN_EVIDENCE_SCORE` | `0.22` | float |
| `FRESHNESS_DAYS` | `90` | int |
| `MATCH_AUTO_THRESHOLD` | `0.95` | float |
| `MATCH_REVIEW_THRESHOLD` | `0.85` | float |
| `BASE_CURRENCY` | `INR` | str |
| `PAYMENT_GATEWAY` | `mock` | str |
| `RAZORPAY_KEY_ID` | `` | str |
| `RAZORPAY_KEY_SECRET` | `` | str |
| `RAZORPAY_WEBHOOK_SECRET` | `` | str |
| `MOCK_WEBHOOK_SECRET` | `(set in .env)` | str |
| `TRIAL_DAYS` | `14` | int |
| `LOG_DIR` | `/home/claude/PropIntel-AI/logs` | str |
| `LOG_LEVEL` | `INFO` | str |
| `LOG_RETENTION_DAYS` | `30` | int |
| `LOG_ARCHIVE_AFTER_DAYS` | `7` | int |
| `LOG_TO_CONSOLE` | `True` | bool |
| `SENTRY_DSN` | `` | str |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `` | str |
| `METRICS_ENABLED` | `True` | bool |
| `SMTP_HOST` | `` | str |
| `SMTP_PORT` | `587` | int |
| `SMTP_USER` | `` | str |
| `SMTP_PASSWORD` | `` | str |
| `SMTP_FROM` | `no-reply@propintel.local` | str |
| `OIDC_ISSUER` | `` | str |
| `OIDC_CLIENT_ID` | `` | str |
| `OIDC_CLIENT_SECRET` | `` | str |
| `OIDC_REDIRECT_URI` | `` | str |
| `FRONTEND_DIR` | `/home/claude/PropIntel-AI/frontend` | str |