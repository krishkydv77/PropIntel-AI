"""System administration (platform operators only: permission system:admin)."""
import os
import platform
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.config import settings
from app.core.database import get_db
from app.core.logger import CATEGORIES
from app.modules.rag import llm as llm_mod
from app.modules.rag.vectorstore import get_vector_store

router = APIRouter(prefix="/system", tags=["System"])
_started = time.time()


@router.get("/status")
def status(p: Principal = Depends(require("system:admin")), db: Session = Depends(get_db)):
    checks = {}
    try:
        db.execute(text("SELECT 1")); checks["database"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["database"] = f"error: {type(e).__name__}"
    try:
        get_vector_store().ping(); checks["vector_store"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["vector_store"] = f"error: {type(e).__name__}"
    prov = llm_mod.get_llm()
    logdir = Path(settings.log_dir)
    return {"version": settings.app_version, "environment": settings.environment, "python": platform.python_version(), "uptime_seconds": int(time.time() - _started), "checks": checks,
            "database": db.bind.dialect.name, "vector_backend": settings.vector_backend, "embedding_backend": settings.embedding_backend, "job_backend": settings.job_backend,
            "llm": getattr(prov, "name", "none (extractive mode)"), "scheduler": settings.scheduler_enabled, "log_dir": str(logdir),
            "log_files": sorted(f.name for c in CATEGORIES if (logdir / c).is_dir() for f in (logdir / c).glob("*.md"))[-12:]}


@router.get("/logs")
def logs(category: str = "app", lines: int = 100, p: Principal = Depends(require("system:admin"))):
    """Tail of today's Markdown log for a category (already redacted when written)."""
    if category not in CATEGORIES:
        raise HTTPException(422, f"category must be one of {CATEGORIES}")
    files = sorted((Path(settings.log_dir) / category).glob(f"{category}_*.md"))
    if not files:
        return {"file": None, "lines": []}
    tail = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-min(max(lines, 1), 500):]
    return {"file": files[-1].name, "lines": tail}
