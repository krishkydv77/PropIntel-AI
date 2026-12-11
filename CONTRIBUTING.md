# Contributing
1. `cd backend && pip install -r requirements-dev.txt`; run MySQL (see run.txt).
2. Change the schema only with Alembic: `alembic revision --autogenerate -m "…"`, review the file, then `alembic upgrade head` and `alembic check`.
3. Every module change needs tests; tenant-scoped code needs a cross-tenant test. Run `python -m pytest -q` on SQLite and with `TEST_DATABASE_URL` on MySQL.
4. Never log secrets (use `get_logger(category)`; redaction is automatic but don't rely on it). Never trust a client-supplied `org_id`.
5. Frontend: no `innerHTML`, no inline scripts (CSP). Run `node --check` and `frontend/tests/ui_smoke.mjs`.
