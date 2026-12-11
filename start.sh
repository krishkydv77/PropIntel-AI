#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
[ -f .env ] || cp .env.example .env
cd backend
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
alembic upgrade head
[ "$1" = "--seed" ] && python scripts/seed_demo.py
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
