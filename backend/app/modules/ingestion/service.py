"""CSV/Excel/JSON ingestion: safe upload, preview, column mapping, validated batch processing, retry/resume/cancel/rollback."""
import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException
from rapidfuzz import fuzz, process
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logger import get_logger, log_operation
from app.core.security import utcnow
from app.models import (Chunk, Conflict, DataSource, GoldenField, ImportJob, MatchCandidate, Organization, Property, PropertyIdentifier,
                        PropertyRecord)
from app.modules.billing import service as billing
from app.modules.governance.audit import audit
from app.modules.intelligence import conflicts as conflict_engine
from app.modules.intelligence import quality
from app.modules.properties.resolver import load_cache, resolve
from app.utils.normalize import (normalize_occupancy, normalize_owner, normalize_type, parse_area_sqft, parse_datetime, parse_money)
from app.workers.jobs import register

log = get_logger("ingestion")

TARGETS = ["source", "address", "city", "property_type", "rent", "currency", "area", "area_unit", "occupancy", "owner", "observed_at", "effective_date",
           "source_record_id", "parcel_id"]
REQUIRED_TARGETS = ["address"]
ALIASES = {
    "source": ["source", "source name", "data source", "origin", "system"],
    "address": ["address", "property address", "property_address", "full address", "location", "street address", "addr", "property"],
    "city": ["city", "town", "district", "municipality"],
    "property_type": ["type", "property type", "property_type", "asset type", "category", "use"],
    "rent": ["rent", "monthly rent", "monthly_rent", "rental", "lease amount", "rent amount", "price"],
    "currency": ["currency", "ccy"],
    "area": ["area", "size", "area sqft", "area_sqft", "sqft", "sq ft", "square feet", "built up area", "carpet area"],
    "area_unit": ["area unit", "unit", "uom"],
    "occupancy": ["occupancy", "status", "occupancy status", "occupied"],
    "owner": ["owner", "owner name", "landlord", "proprietor", "owned by"],
    "observed_at": ["updated", "updated at", "last updated", "observed at", "date", "as of", "as_of_date", "last_updated"],
    "effective_date": ["effective date", "lease start", "start date", "effective_date"],
    "source_record_id": ["id", "record id", "source id", "crm id", "external id", "listing id"],
    "parcel_id": ["parcel", "parcel id", "parcel_id", "apn", "survey no", "survey number", "property id"],
}
ALLOWED_EXT = {".csv": "csv", ".xlsx": "xlsx", ".json": "json"}


def storage_path(org_id: str, sub: str) -> Path:
    p = Path(settings.storage_dir) / org_id / sub
    p.mkdir(parents=True, exist_ok=True)
    return p


def clean_filename(name: str) -> str:
    base = Path(name or "upload").name
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:200] or "upload"


def validate_upload(filename: str, content: bytes) -> str:
    ext = Path(filename).suffix.lower()
    kind = ALLOWED_EXT.get(ext)
    if not kind:
        raise HTTPException(415, f"Unsupported file type '{ext}'. Allowed: {', '.join(ALLOWED_EXT)}")
    if len(content) == 0:
        raise HTTPException(400, "File is empty")
    if len(content) > settings.max_upload_mb * 1048576:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB limit")
    if kind == "xlsx" and not content.startswith(b"PK"):
        raise HTTPException(400, "File content is not a valid .xlsx workbook")
    if kind in ("csv", "json") and b"\x00" in content[:4096]:
        raise HTTPException(400, "File content is binary, not text")
    if kind == "json":
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Invalid JSON file")
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise HTTPException(400, "JSON must be an array of objects")
    return kind


def _decode(content: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("cannot decode file")


def read_rows(path: str, kind: str, limit: int | None = None):
    raw = Path(path).read_bytes()
    if kind == "csv":
        text = _decode(raw)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        cols = [c.strip() for c in (reader.fieldnames or [])]
        reader.fieldnames = cols
        rows = []
        for r in reader:
            rows.append({k: (v.strip() if isinstance(v, str) else v) for k, v in r.items() if k is not None})
            if limit and len(rows) >= limit:
                break
        return cols, rows
    if kind == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if not header:
            return [], []
        cols = [str(c).strip() if c is not None else f"column_{i + 1}" for i, c in enumerate(header)]
        rows = []
        for vals in it:
            if all(v is None for v in vals):
                continue
            rows.append(dict(zip(cols, vals)))
            if limit and len(rows) >= limit:
                break
        wb.close()
        return cols, rows
    data = json.loads(_decode(raw))
    cols = list(dict.fromkeys(k for r in data for k in r))
    return cols, (data[:limit] if limit else data)


def suggest_mapping(columns: list[str]) -> dict:
    """canonical field -> source column. Alias match first, then fuzzy header match (>= 82)."""
    norm = {c: re.sub(r"[^a-z0-9]+", " ", c.lower()).strip() for c in columns}
    used, mapping = set(), {}
    for target in TARGETS:
        for col, n in norm.items():
            if col not in used and n in ALIASES[target]:
                mapping[target] = col
                used.add(col)
                break
    for target in TARGETS:
        if target in mapping:
            continue
        cand = {c: n for c, n in norm.items() if c not in used}
        if not cand:
            break
        best = process.extractOne(target.replace("_", " "), cand, scorer=fuzz.WRatio, score_cutoff=82)
        if best:
            mapping[target] = best[2]
            used.add(best[2])
    return mapping


def validate_mapping(mapping: dict, columns: list[str]):
    bad = [t for t in mapping if t not in TARGETS]
    if bad:
        raise HTTPException(422, f"Unknown target fields: {bad}")
    missing_cols = [c for c in mapping.values() if c not in columns]
    if missing_cols:
        raise HTTPException(422, f"Mapped columns not found in file: {missing_cols}")
    for t in REQUIRED_TARGETS:
        if t not in mapping:
            raise HTTPException(422, f"Mapping must include '{t}'")


def _get(row, mapping, target):
    col = mapping.get(target)
    if not col:
        return None
    v = row.get(col)
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v).strip()
        return v or None
    return v


def validate_row(row: dict, mapping: dict, default_currency: str) -> tuple[dict | None, list[dict]]:
    errs, out = [], {}

    def err(field, msg):
        errs.append({"field": field, "message": msg})

    addr = _get(row, mapping, "address")
    if not addr or len(str(addr)) < 5:
        err("address", "address is required (min 5 characters)")
    out["address"] = str(addr)[:500] if addr else None
    out["city"] = str(_get(row, mapping, "city") or "")[:120]
    cur = str(_get(row, mapping, "currency") or default_currency).upper()
    from app.utils.normalize import FX_TO_INR
    if cur not in FX_TO_INR:
        err("currency", f"unsupported currency {cur!r}")
    out["currency"] = cur
    raw_rent = _get(row, mapping, "rent")
    out["rent"] = None
    if raw_rent is not None:
        try:
            amt, c2 = parse_money(raw_rent, cur)
            if amt <= 0:
                err("rent", "rent must be greater than 0")
            else:
                out["rent"], out["currency"] = amt, c2
        except ValueError as e:
            err("rent", str(e))
    raw_area = _get(row, mapping, "area")
    out["area_sqft"] = None
    if raw_area is not None:
        try:
            a = parse_area_sqft(raw_area, _get(row, mapping, "area_unit"))
            if not (1 <= a <= 50_000_000):
                err("area", "area out of plausible range")
            else:
                out["area_sqft"] = a
        except ValueError as e:
            err("area", str(e))
    for tgt in ("observed_at", "effective_date"):
        try:
            out[tgt] = parse_datetime(_get(row, mapping, tgt))
        except ValueError as e:
            err(tgt, str(e))
            out[tgt] = None
    out["property_type"] = normalize_type(_get(row, mapping, "property_type"))
    out["occupancy"] = normalize_occupancy(_get(row, mapping, "occupancy"))
    owner = _get(row, mapping, "owner")
    out["owner"] = str(owner)[:200] if owner else None
    out["source_name"] = str(_get(row, mapping, "source") or "")[:120]
    out["source_record_id"] = str(_get(row, mapping, "source_record_id") or "")[:160]
    out["parcel_id"] = str(_get(row, mapping, "parcel_id") or "")[:160]
    return (None, errs) if errs else (out, [])


def file_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def create_job_from_upload(db: Session, org_id: str, user_id: str, filename: str, content: bytes, force: bool = False) -> ImportJob:
    kind = validate_upload(filename, content)
    h = file_hash(content)
    dup = db.execute(select(ImportJob).where(ImportJob.org_id == org_id, ImportJob.file_hash == h, ImportJob.status.in_(["completed", "completed_with_errors", "running", "queued"]))).scalars().first()
    if dup and not force:
        raise HTTPException(409, f"This exact file was already imported (job {dup.id}). Re-upload with force=true to import it again.")
    billing.check_limit(db, org_id, "imports")
    billing.check_limit(db, org_id, "storage_bytes", len(content))
    path = storage_path(org_id, "imports") / f"{uuid.uuid4().hex}.{kind}"
    path.write_bytes(content)
    job = ImportJob(org_id=org_id, user_id=user_id, filename=clean_filename(filename), file_hash=h, file_path=str(path), file_kind=kind, status="uploaded")
    try:
        cols, rows = read_rows(str(path), kind)
    except Exception as e:  # noqa: BLE001
        path.unlink(missing_ok=True)
        raise HTTPException(400, f"Could not parse file: {e}")
    job.rows_total = len(rows)
    db.add(job)
    billing.incr(db, org_id, "storage_bytes", len(content))
    db.flush()
    return job


def get_default_source(db: Session, org_id: str, kind: str) -> DataSource:
    name = {"csv": "CSV uploads", "xlsx": "Excel uploads", "json": "JSON uploads"}.get(kind, "Uploads")
    s = db.execute(select(DataSource).where(DataSource.org_id == org_id, DataSource.name == name)).scalar_one_or_none()
    if not s:
        s = DataSource(org_id=org_id, name=name, kind="excel" if kind == "xlsx" else "csv", authority_rank=50, reliability=0.7, evidence_quality=0.4)
        db.add(s)
        db.flush()
    return s


# --------------------------------------------------------------------------------------------------------------------
def purge_job_records(db: Session, job: ImportJob):
    """Compensating delete: removes everything this job created (records, orphan properties, their conflicts/golden/chunks/vectors)."""
    from app.modules.rag.indexer import remove_chunks
    rec_ids = [r for (r,) in db.execute(select(PropertyRecord.id).where(PropertyRecord.import_job_id == job.id))]
    touched = {p for (p,) in db.execute(select(PropertyRecord.property_id).where(PropertyRecord.import_job_id == job.id))}
    for i in range(0, len(rec_ids), 500):
        remove_chunks(db, job.org_id, kind="record", ref_ids=rec_ids[i:i + 500])
    db.query(PropertyRecord).filter(PropertyRecord.import_job_id == job.id).delete()
    db.flush()
    org = db.get(Organization, job.org_id)
    for pid in touched:
        left = db.query(PropertyRecord).filter_by(property_id=pid).count()
        if left == 0:
            c_ids = [c for (c,) in db.execute(select(Conflict.id).where(Conflict.property_id == pid))]
            remove_chunks(db, job.org_id, kind="conflict", ref_ids=c_ids)
            for model in (Conflict,):
                from app.models import ConflictEvent
                db.query(ConflictEvent).filter(ConflictEvent.conflict_id.in_(c_ids)).delete(synchronize_session=False)
                db.query(model).filter_by(property_id=pid).delete()
            db.query(GoldenField).filter_by(property_id=pid).delete()
            db.query(PropertyIdentifier).filter_by(property_id=pid).delete()
            db.query(MatchCandidate).filter((MatchCandidate.property_a == pid) | (MatchCandidate.property_b == pid)).delete(synchronize_session=False)
            db.query(Property).filter_by(id=pid).delete()
        else:
            conflict_engine.detect_for_property(db, org, pid)
    job.rows_ok = 0
    db.flush()


@register("import.run")
def run_import(job_id: str):
    db = SessionLocal()
    try:
        _run_import(db, job_id)
    finally:
        db.close()


def _run_import(db: Session, job_id: str):
    job = db.get(ImportJob, job_id)
    if not job or job.status != "queued":
        return
    from app.core import context
    context.set_context(org_id=job.org_id, user_id=job.user_id or "-")
    org = db.get(Organization, job.org_id)
    job.status, job.started_at, job.fatal_error = "running", job.started_at or utcnow(), None
    db.commit()
    try:
        with log_operation("ingestion", "import.run", job=job.id, file=job.filename):
            cols, rows = read_rows(job.file_path, job.file_kind)
            mapping, opts = job.mapping, job.options or {}
            source = db.get(DataSource, job.source_id)
            cache = load_cache(db, org.id)
            src_cache = {}
            batch = settings.import_batch_size
            seen = set()
            for r in rows[: job.rows_processed]:  # rebuild duplicate-detection state when resuming
                seen.add(_dedupe_key(r, mapping))
            idx = job.rows_processed
            while idx < len(rows):
                db.refresh(job)
                if job.cancel_requested:
                    if opts.get("rollback_on_cancel"):
                        purge_job_records(db, job)
                        job.rows_processed = 0
                    job.status, job.completed_at = "cancelled", utcnow()
                    audit(db, org.id, job.user_id, "import.cancelled", "import_job", job.id)
                    db.commit()
                    return
                for off, row in enumerate(rows[idx: idx + batch]):
                    rownum = idx + off + 2
                    data, errs = validate_row(row, mapping, org_default_currency(org))
                    if not errs:
                        key = _dedupe_key(row, mapping)
                        if key in seen:
                            errs = [{"field": "row", "message": "duplicate row in this file"}]
                        seen.add(key)
                    if errs:
                        job.rows_failed += 1
                        if len(job.error_report) < 1000:
                            job.error_report = job.error_report + [{"row": rownum, "errors": errs}]
                        continue
                    idents = {}
                    if data["parcel_id"]:
                        idents["parcel_id"] = data["parcel_id"]
                    pid, _, _ = resolve(db, org, data["address"], data["city"], idents, cache)
                    row_source = job.source_id
                    if data["source_name"]:
                        row_source = row_source_id(db, org.id, data["source_name"], src_cache)
                    db.add(PropertyRecord(org_id=org.id, property_id=pid, source_id=row_source, import_job_id=job.id, source_record_id=data["source_record_id"],
                                          row_number=rownum, raw_address=data["address"], city=data["city"], property_type=data["property_type"], rent=data["rent"],
                                          currency=data["currency"], area_sqft=data["area_sqft"], occupancy=data["occupancy"], owner=data["owner"],
                                          observed_at=data["observed_at"], effective_date=data["effective_date"],
                                          raw={k: (str(v)[:200] if v is not None else None) for k, v in row.items()}))
                    job.rows_ok += 1
                idx = min(idx + batch, len(rows))
                job.rows_processed = idx
                db.commit()
            if opts.get("strict") and job.rows_failed:
                purge_job_records(db, job)
                job.status, job.fatal_error = "failed", f"strict mode: {job.rows_failed} invalid rows; nothing was imported"
                job.completed_at = utcnow()
                db.commit()
                return
            _finalize(db, org, job, source)
            job.status = "completed_with_errors" if job.rows_failed else "completed"
            job.completed_at = utcnow()
            audit(db, org.id, job.user_id, "import.completed", "import_job", job.id, details={"ok": job.rows_ok, "failed": job.rows_failed})
            billing.incr(db, org.id, "imports", 1)
            db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        job = db.get(ImportJob, job_id)
        job.status, job.fatal_error, job.completed_at = "failed", f"{type(e).__name__}: {e}"[:1000], utcnow()
        audit(db, job.org_id, job.user_id, "import.failed", "import_job", job.id, "failure", {"error": type(e).__name__})
        db.commit()
    from app.core.telemetry import IMPORT_JOBS
    IMPORT_JOBS.labels(job.status).inc()


_SOURCE_HINTS = [("lease", 90, 0.9, 0.9), ("contract", 90, 0.9, 0.9), ("crm", 70, 0.75, 0.5), ("manager", 65, 0.7, 0.5), ("erp", 75, 0.8, 0.5),
                 ("api", 40, 0.55, 0.3), ("scrap", 25, 0.4, 0.2), ("web", 30, 0.45, 0.2)]


def row_source_id(db: Session, org_id: str, name: str, cache: dict) -> str:
    """Per-row source (file with a 'source' column). Unknown names are created with heuristic trust defaults an admin can tune."""
    if name in cache:
        return cache[name]
    s = db.execute(select(DataSource).where(DataSource.org_id == org_id, DataSource.name == name)).scalar_one_or_none()
    if not s:
        rank, rel, ev = 50, 0.7, 0.4
        for hint, a, r, e in _SOURCE_HINTS:
            if hint in name.lower():
                rank, rel, ev = a, r, e
                break
        s = DataSource(org_id=org_id, name=name, kind="csv", authority_rank=rank, reliability=rel, evidence_quality=ev)
        db.add(s)
        db.flush()
    cache[name] = s.id
    return s.id


def org_default_currency(org) -> str:
    return (org.settings or {}).get("default_currency", settings.base_currency)


def _dedupe_key(row, mapping):
    return (str(_get(row, mapping, "source_record_id") or ""), str(_get(row, mapping, "address") or "").lower(), str(_get(row, mapping, "city") or "").lower(),
            str(_get(row, mapping, "observed_at") or ""), str(_get(row, mapping, "rent") or ""))


def _finalize(db: Session, org, job: ImportJob, source: DataSource):
    from app.modules.rag import indexer
    pids = [p for (p,) in db.execute(select(PropertyRecord.property_id).where(PropertyRecord.import_job_id == job.id).distinct())]
    for pid in pids:
        conflict_engine.detect_for_property(db, org, pid)
    db.flush()
    props = {p.id: p.display_address for p in db.query(Property).filter(Property.id.in_(pids))} if pids else {}
    recs = db.query(PropertyRecord).filter_by(import_job_id=job.id).all()
    names = {s.id: s.name for s in db.query(DataSource).filter_by(org_id=org.id)}
    indexer.index_records(db, org.id, recs, names, props)
    for c in db.query(Conflict).filter(Conflict.property_id.in_(pids), Conflict.status.in_(["open"])) if pids else []:
        indexer.index_conflict(db, org.id, c, props.get(c.property_id, ""))
    quality.snapshot(db, org)
    db.flush()
