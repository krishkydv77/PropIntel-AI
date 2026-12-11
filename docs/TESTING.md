# Testing
```
cd backend
python -m pytest -q                                   # SQLite (fast)
TEST_DATABASE_URL="mysql+pymysql://propintel:propintel_pw@127.0.0.1:3306/propintel_test?charset=utf8mb4" python -m pytest -q   # MySQL, schema from Alembic
python scripts/e2e_check.py http://localhost:8000     # against a running, seeded server
cd ../frontend/tests && npm install && node ui_smoke.mjs http://localhost:8000 admin   # UI in jsdom (roles: admin dataadmin analyst reviewer viewer)
```
Suites (156 tests): auth (13) · ingestion/intelligence (23) · documents incl. real OCR (12) · RAG/LLM mocks (17) · agents (11) · MCP/billing/governance/analytics/retention/system (37) · logging & platform security (19) · normalization (24). Two tests (audit locking) run only on MySQL and are skipped on SQLite.
