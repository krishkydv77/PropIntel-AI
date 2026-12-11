import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.core.security import decrypt_secret, encrypt_secret, hmac_sha256_hex, safe_equal
from app.models import DataSource, ImportJob, Organization
from app.modules.connectors.base import REGISTRY, ConnectorError
from app.modules.connectors.service import create_job_from_rows, run_source, source_config
from app.modules.governance.audit import audit
from app.workers import jobs

router = APIRouter(tags=["Data Sources"])
KINDS = ["csv", "excel", "pdf", "rest_api", "webhook", "sftp", "database"]


class SourceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str
    authority_rank: int = Field(default=50, ge=0, le=100)
    reliability: float = Field(default=0.7, ge=0, le=1)
    evidence_quality: float = Field(default=0.5, ge=0, le=1)
    field_priority: dict[str, int] = {}
    schedule_minutes: int | None = Field(default=None, ge=5, le=10080)
    config: dict | None = None


class SourceUpdate(BaseModel):
    name: str | None = None
    authority_rank: int | None = Field(default=None, ge=0, le=100)
    reliability: float | None = Field(default=None, ge=0, le=1)
    evidence_quality: float | None = Field(default=None, ge=0, le=1)
    field_priority: dict[str, int] | None = None
    schedule_minutes: int | None = None
    active: bool | None = None
    config: dict | None = None


def _out(s: DataSource, db=None):
    cfg_keys = sorted(source_config(s).keys()) if s.config_enc else []
    return {"id": s.id, "name": s.name, "kind": s.kind, "authority_rank": s.authority_rank, "reliability": s.reliability,
            "evidence_quality": s.evidence_quality, "field_priority": s.field_priority, "schedule_minutes": s.schedule_minutes,
            "last_run_at": s.last_run_at, "active": s.active, "config_keys": cfg_keys}  # credentials are never returned


def _get(db, p, source_id) -> DataSource:
    s = db.query(DataSource).filter_by(id=source_id, org_id=p.org_id).first()
    if not s:
        raise HTTPException(404, "Source not found")
    return s


@router.get("/sources")
def list_sources(p: Principal = Depends(require("sources:read")), db: Session = Depends(get_db)):
    return [_out(s) for s in db.query(DataSource).filter_by(org_id=p.org_id).order_by(DataSource.name)]


@router.post("/sources", status_code=201)
def create_source(body: SourceIn, p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    if body.kind not in KINDS:
        raise HTTPException(422, f"kind must be one of {KINDS}")
    if db.query(DataSource).filter_by(org_id=p.org_id, name=body.name).first():
        raise HTTPException(409, "A source with this name already exists")
    cfg = dict(body.config or {})
    secret = None
    if body.kind == "webhook":
        secret = secrets.token_urlsafe(32)
        cfg["webhook_secret"] = secret
    s = DataSource(org_id=p.org_id, name=body.name, kind=body.kind, authority_rank=body.authority_rank, reliability=body.reliability,
                   evidence_quality=body.evidence_quality, field_priority=body.field_priority, schedule_minutes=body.schedule_minutes,
                   config_enc=encrypt_secret(json.dumps(cfg)) if cfg else None)
    db.add(s)
    db.flush()
    audit(db, p.org_id, p.user_id, "source.created", "source", s.id, details={"name": s.name, "kind": s.kind})
    db.commit()
    out = _out(s)
    if secret:
        out["webhook_secret"] = secret  # shown once
        out["webhook_url"] = f"/api/v1/webhooks/ingest/{s.id}"
    return out


@router.patch("/sources/{source_id}")
def update_source(source_id: str, body: SourceUpdate, p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    s = _get(db, p, source_id)
    data = body.model_dump(exclude_none=True)
    cfg = data.pop("config", None)
    for k, v in data.items():
        setattr(s, k, v)
    if cfg is not None:
        old = source_config(s)
        old.update(cfg)
        s.config_enc = encrypt_secret(json.dumps(old))
    audit(db, p.org_id, p.user_id, "source.updated", "source", s.id, details={k: v for k, v in data.items()})
    db.commit()
    return _out(s)


@router.post("/sources/{source_id}/test")
def test_source(source_id: str, p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    s = _get(db, p, source_id)
    cls = REGISTRY.get(s.kind)
    if not cls:
        raise HTTPException(400, "This source type has no remote connector")
    try:
        return cls(source_config(s)).test()
    except ConnectorError as e:
        raise HTTPException(400, str(e))


@router.post("/sources/{source_id}/run", status_code=202)
def run_now(source_id: str, p: Principal = Depends(require("imports:create")), db: Session = Depends(get_db)):
    s = _get(db, p, source_id)
    try:
        job_id = run_source(s.id, p.user_id)
    except ConnectorError as e:
        raise HTTPException(400, str(e))
    return {"import_job_id": job_id}


@router.post("/webhooks/ingest/{source_id}", status_code=202, tags=["Webhooks"])
async def webhook_ingest(source_id: str, request: Request, db: Session = Depends(get_db)):
    """Public endpoint secured by HMAC-SHA256 (header X-PropIntel-Signature = hex hmac of the raw body with the source's secret)."""
    body = await request.body()
    s = db.get(DataSource, source_id)
    sig = request.headers.get("x-propintel-signature", "")
    if not s or s.kind != "webhook" or not s.active:
        raise HTTPException(404, "Unknown webhook")
    secret = source_config(s).get("webhook_secret", "")
    if not sig or not safe_equal(sig, hmac_sha256_hex(secret, body)):
        from app.modules.governance.audit import audit_standalone
        audit_standalone(s.org_id, None, "webhook.signature_invalid", "source", s.id, "denied")
        raise HTTPException(401, "Invalid signature")
    if len(body) > 5 * 1048576:
        raise HTTPException(413, "Payload too large")
    try:
        rows = json.loads(body)
        assert isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows)
    except (ValueError, AssertionError):
        raise HTTPException(400, "Body must be a non-empty JSON array of objects")
    try:
        job = create_job_from_rows(db, s.org_id, None, s, rows, "webhook")
    except HTTPException:
        raise
    audit(db, s.org_id, None, "webhook.received", "source", s.id, details={"rows": len(rows)})
    db.commit()
    jobs.submit("import.run", job.id)
    return {"import_job_id": job.id, "rows": len(rows)}
