# One-command local start (Windows)

param([switch]$Seed)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
Set-Location backend
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\Activate.ps1
pip install -q -r requirements.txt
alembic upgrade head
if ($Seed) { python scripts\seed_demo.py }
uvicorn app.main:app --host 0.0.0.0 --port 8000
