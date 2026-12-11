import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.core.security import utcnow
from app.models import DataSource, ImportJob
from app.modules.governance.audit import audit
from app.modules.ingestion import service
from app.workers import jobs

router = APIRouter(prefix="/imports", tags=["Ingestion"])


class StartIn(BaseModel):
    source_id: str | None = None
    mapping: dict[str, str] | None = None
    strict: bool = False
    rollback_on_cancel: bool = False


def _job_out(j: ImportJob, full=False):
    d = {"id": j.id, "filename": j.filename, "status": j.status, "file_kind": j.file_kind, "source_id": j.source_id, "rows_total": j.rows_total,
         "rows_processed": j.rows_processed, "rows_ok": j.rows_ok, "rows_failed": j.rows_failed, "retries": j.retries, "fatal_error": j.fatal_error,
         "created_at": j.created_at, "started_at": j.started_at, "completed_at": j.completed_at, "options": j.options}
    if full:
        d.update(mapping=j.mapping, error_report=j.error_report[:200], errors_truncated=len(j.error_report) > 200)
    return d


def _get(db, p, job_id) -> ImportJob:
    j = db.query(ImportJob).filter_by(id=job_id, org_id=p.org_id).first()
    if not j:
        raise HTTPException(404, "Import job not found")
    return j


@router.post("/preview", status_code=201)
async def preview(file: UploadFile = File(...), force: bool = Form(False), p: Principal = Depends(require("imports:create")), db: Session = Depends(get_db)):
    content = await file.read(service.settings.max_upload_mb * 1048576 + 1)
    job = service.create_job_from_upload(db, p.org_id, p.user_id, file.filename or "upload", content, force)
    cols, rows = service.read_rows(job.file_path, job.file_kind, limit=10)
    audit(db, p.org_id, p.user_id, "import.uploaded", "import_job", job.id, details={"file": job.filename, "rows": job.rows_total})
    db.commit()
    return {"job": _job_out(job), "columns": cols, "sample_rows": [{k: (str(v) if v is not None else None) for k, v in r.items()} for r in rows],
            "suggested_mapping": service.suggest_mapping(cols), "targets": service.TARGETS, "required": service.REQUIRED_TARGETS}


@router.post("/{job_id}/start", status_code=202)
def start(job_id: str, body: StartIn, p: Principal = Depends(require("imports:create")), db: Session = Depends(get_db)):
    j = _get(db, p, job_id)
    if j.status != "uploaded":
        raise HTTPException(409, f"Job is '{j.status}' and cannot be started")
    cols, _ = service.read_rows(j.file_path, j.file_kind, limit=1)
    mapping = body.mapping or service.suggest_mapping(cols)
    service.validate_mapping(mapping, cols)
    if body.source_id:
        if not db.query(DataSource).filter_by(id=body.source_id, org_id=p.org_id, active=True).first():
            raise HTTPException(404, "Source not found")
        j.source_id = body.source_id
    else:
        j.source_id = service.get_default_source(db, p.org_id, j.file_kind).id
    j.mapping, j.options, j.status = mapping, {"strict": body.strict, "rollback_on_cancel": body.rollback_on_cancel}, "queued"
    audit(db, p.org_id, p.user_id, "import.started", "import_job", j.id, details={"strict": body.strict})
    db.commit()
    jobs.submit("import.run", j.id)
    db.refresh(j)
    return _job_out(j)


@router.get("")
def list_jobs(page: int = 1, size: int = 20, status: str | None = None, p: Principal = Depends(require("imports:read")), db: Session = Depends(get_db)):
    q = select(ImportJob).where(ImportJob.org_id == p.org_id)
    if status:
        q = q.where(ImportJob.status == status)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar()
    rows = db.execute(q.order_by(ImportJob.created_at.desc()).limit(min(size, 100)).offset((max(page, 1) - 1) * size)).scalars().all()
    return {"total": total, "items": [_job_out(j) for j in rows]}


@router.get("/{job_id}")
def get_job(job_id: str, p: Principal = Depends(require("imports:read")), db: Session = Depends(get_db)):
    return _job_out(_get(db, p, job_id), full=True)


@router.get("/{job_id}/errors.csv")
def errors_csv(job_id: str, p: Principal = Depends(require("imports:read")), db: Session = Depends(get_db)):
    j = _get(db, p, job_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["row", "field", "message"])
    for e in j.error_report:
        for er in e["errors"]:
            w.writerow([e["row"], er["field"], er["message"]])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="import_{j.id}_errors.csv"'})


@router.post("/{job_id}/cancel")
def cancel(job_id: str, p: Principal = Depends(require("imports:manage")), db: Session = Depends(get_db)):
    j = _get(db, p, job_id)
    if j.status not in ("queued", "running", "uploaded"):
        raise HTTPException(409, f"Job is '{j.status}'")
    if j.status == "uploaded":
        j.status = "cancelled"
    else:
        j.cancel_requested = True
    audit(db, p.org_id, p.user_id, "import.cancel_requested", "import_job", j.id)
    db.commit()
    return _job_out(j)


@router.post("/{job_id}/retry", status_code=202)
def retry(job_id: str, p: Principal = Depends(require("imports:manage")), db: Session = Depends(get_db)):
    """Resumes from the last committed batch (failed) or restarts (cancelled)."""
    j = _get(db, p, job_id)
    if j.status not in ("failed", "cancelled"):
        raise HTTPException(409, "Only failed or cancelled jobs can be retried")
    j.status, j.retries, j.cancel_requested, j.fatal_error = "queued", j.retries + 1, False, None
    audit(db, p.org_id, p.user_id, "import.retried", "import_job", j.id)
    db.commit()
    jobs.submit("import.run", j.id)
    db.refresh(j)
    return _job_out(j)


@router.post("/{job_id}/rollback")
def rollback(job_id: str, p: Principal = Depends(require("imports:manage")), db: Session = Depends(get_db)):
    """Removes every record created by this import (properties that only existed because of it are removed too)."""
    j = _get(db, p, job_id)
    if j.status in ("queued", "running"):
        raise HTTPException(409, "Cancel the job first")
    service.purge_job_records(db, j)
    j.status, j.rows_processed, j.rows_ok = "cancelled", 0, 0
    audit(db, p.org_id, p.user_id, "import.rolled_back", "import_job", j.id)
    db.commit()
    return _job_out(j)
