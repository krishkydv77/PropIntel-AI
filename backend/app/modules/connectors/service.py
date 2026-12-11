import json
import uuid

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import decrypt_secret, hash_password, utcnow
from app.models import DataSource, ImportJob
from app.modules.connectors.base import REGISTRY, ConnectorError
from app.modules.ingestion import service as ing
from app.workers import jobs


def source_config(src: DataSource) -> dict:
    return json.loads(decrypt_secret(src.config_enc)) if src.config_enc else {}


def create_job_from_rows(db: Session, org_id: str, user_id, source: DataSource, rows: list[dict], label: str) -> ImportJob:
    from app.modules.billing import service as billing
    billing.check_limit(db, org_id, "imports")
    content = json.dumps(rows, default=str).encode()
    path = ing.storage_path(org_id, "imports") / f"{uuid.uuid4().hex}.json"
    path.write_bytes(content)
    cols = list(dict.fromkeys(k for r in rows for k in r))
    job = ImportJob(org_id=org_id, user_id=user_id, source_id=source.id, filename=f"{label}-{utcnow():%Y%m%d%H%M%S}.json", file_hash=ing.file_hash(content),
                    file_path=str(path), file_kind="json", status="queued", rows_total=len(rows), mapping=ing.suggest_mapping(cols))
    ing.validate_mapping(job.mapping, cols)
    db.add(job)
    db.flush()
    return job


def run_source(source_id: str, user_id):
    """Fetch rows from a connector and enqueue an import job."""
    db = SessionLocal()
    try:
        src = db.get(DataSource, source_id)
        if not src or not src.active:
            return None
        cls = REGISTRY.get(src.kind)
        if not cls:
            raise ConnectorError(f"source kind '{src.kind}' has no connector (upload files or use webhook)")
        rows = cls(source_config(src)).fetch_rows()
        if not rows:
            return None
        job = create_job_from_rows(db, src.org_id, user_id, src, rows, src.name.replace(" ", "_"))
        src.last_run_at = utcnow()
        db.commit()
        jobs.submit("import.run", job.id)
        return job.id
    finally:
        db.close()
