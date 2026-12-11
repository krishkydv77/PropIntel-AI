"""PDF/image document intelligence: text extraction (PyMuPDF), OCR fallback (Tesseract), classification,
rule-based structured extraction with page-level evidence, validation, manual correction, publishing to property records."""
import re
import shutil
import uuid
import warnings
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logger import get_logger, log_operation
from app.core.security import utcnow
from app.models import (Chunk, DataSource, Document, DocumentPage, DocumentVersion, Extraction, Property, PropertyRecord)
from app.modules.billing import service as billing
from app.modules.governance.audit import audit
from app.modules.ingestion.service import clean_filename, file_hash, storage_path
from app.utils.normalize import address_similarity, canonical_address, number_tokens, parse_area_sqft, parse_datetime, parse_money

warnings.filterwarnings("ignore", category=FutureWarning)
log = get_logger("ai_workflow")
MAX_PAGES = 200
IMAGE_EXT = {".png", ".jpg", ".jpeg"}

DOC_KEYWORDS = {"lease": ["lease agreement", "lessor", "lessee", "monthly rent", "lease start", "tenancy", "landlord", "rent agreement"],
                "invoice": ["invoice", "amount due", "bill to", "gst", "invoice number", "total due"],
                "maintenance": ["maintenance", "work order", "repair", "service request", "contractor"],
                "ownership": ["title deed", "sale deed", "ownership", "registered owner", "survey number", "khasra", "mutation"]}
_AMT = r"(?:₹|rs\.?|inr|\$|usd)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)"
_DATE = r"([0-9]{1,2}[ /-][A-Za-z]{3,9}[ /-][0-9]{4}|[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2}|[A-Za-z]{3,9} [0-9]{1,2}, [0-9]{4})"
PATTERNS = {
    "lease": {"property_address": r"(?im)^\s*(?:property|premises|address|demised premises)\s*[:\-]\s*(.+)$",
              "monthly_rent": rf"(?i)(?:monthly\s+)?rent(?:al)?(?:\s+amount)?\s*[:\-]?\s*{_AMT}",
              "area_sqft": r"(?i)\barea\s*[:\-]?\s*([0-9][0-9,\.]*)\s*(sq\.?\s?ft|sqft|sft|sq\.?\s?m|sqm|square feet)",
              "lease_start": rf"(?i)(?:lease\s+start|commencement(?:\s+date)?|start\s+date)\s*[:\-]?\s*{_DATE}",
              "lease_end": rf"(?i)(?:lease\s+end|expiry(?:\s+date)?|end\s+date|termination)\s*[:\-]?\s*{_DATE}",
              "owner": r"(?im)^\s*(?:landlord|lessor|owner)\s*[:\-]\s*(.+)$",
              "tenant": r"(?im)^\s*(?:tenant|lessee)\s*[:\-]\s*(.+)$",
              "security_deposit": rf"(?i)(?:security\s+)?deposit\s*[:\-]?\s*{_AMT}"},
    "invoice": {"invoice_number": r"(?i)invoice\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Za-z0-9\-/]+)", "invoice_date": rf"(?i)(?:invoice\s+)?date\s*[:\-]?\s*{_DATE}",
                "amount": rf"(?i)(?:total\s+due|amount\s+due|grand\s+total|total)\s*[:\-]?\s*{_AMT}", "property_address": r"(?im)^\s*(?:property|site)\s*[:\-]\s*(.+)$"},
    "maintenance": {"work_order": r"(?i)(?:work\s+order|ticket)\s*(?:no\.?|#)?\s*[:\-]?\s*([A-Za-z0-9\-/]+)", "cost": rf"(?i)(?:cost|amount|total)\s*[:\-]?\s*{_AMT}",
                    "property_address": r"(?im)^\s*(?:property|site)\s*[:\-]\s*(.+)$"},
    "ownership": {"owner": r"(?im)^\s*(?:registered\s+owner|owner|name\s+of\s+owner)\s*[:\-]\s*(.+)$", "survey_number": r"(?i)(?:survey|khasra)\s*(?:no\.?|number)?\s*[:\-]?\s*([A-Za-z0-9\-/]+)",
                  "property_address": r"(?im)^\s*(?:property|address)\s*[:\-]\s*(.+)$"},
}


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def classify(text: str) -> tuple[str, float]:
    t = text.lower()
    scores = {k: sum(1 for w in ws if w in t) for k, ws in DOC_KEYWORDS.items()}
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "unknown", 0.0
    return best, round(min(1.0, scores[best] / 3), 2)


def extract_pages(path: str, ext: str) -> list[dict]:
    """Returns [{page_no, text, ocr, ocr_confidence}]. Falls back to OCR for pages with (almost) no digital text."""
    import pymupdf
    pages = []
    if ext in IMAGE_EXT:
        text, conf = _ocr_image_bytes(Path(path).read_bytes())
        return [{"page_no": 1, "text": text, "ocr": True, "ocr_confidence": conf}]
    doc = pymupdf.open(path)
    if doc.page_count > MAX_PAGES:
        raise HTTPException(413, f"PDF has {doc.page_count} pages (limit {MAX_PAGES})")
    for i, page in enumerate(doc):
        text = page.get_text().strip()
        if len(text) >= 20:
            pages.append({"page_no": i + 1, "text": text, "ocr": False, "ocr_confidence": None})
            continue
        if ocr_available():
            pix = page.get_pixmap(dpi=200)
            t, conf = _ocr_image_bytes(pix.tobytes("png"))
            pages.append({"page_no": i + 1, "text": t, "ocr": True, "ocr_confidence": conf})
        else:
            log.warning("page %s has no text and OCR (tesseract) is not installed", i + 1)
            pages.append({"page_no": i + 1, "text": text, "ocr": False, "ocr_confidence": None})
    doc.close()
    return pages


def _ocr_image_bytes(data: bytes):
    import io
    import pytesseract
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    words = [(w, float(c)) for w, c in zip(d["text"], d["conf"]) if w.strip() and float(c) >= 0]
    text = pytesseract.image_to_string(img)
    conf = round(sum(c for _, c in words) / len(words), 1) if words else 0.0
    return text.strip(), conf


def validate_extraction(field: str, value: str, ctx: dict) -> tuple[bool, str | None, str]:
    """Returns (ok, message, normalized_value)."""
    try:
        if field in ("monthly_rent", "amount", "cost", "security_deposit"):
            amt, _ = parse_money(value)
            if amt <= 0:
                return False, f"{field} must be positive", value
            txt = format(amt, 'f')
            txt = txt.rstrip('0').rstrip('.') if '.' in txt else txt
            return True, None, txt
        if field == "area_sqft":
            a = parse_area_sqft(value)
            return (20 <= a <= 5_000_000), (None if 20 <= a <= 5_000_000 else "area out of plausible range"), str(a)
        if field in ("lease_start", "lease_end", "invoice_date"):
            dt = parse_datetime(value)
            if dt is None:
                return False, "date missing", value
            if field == "lease_end" and ctx.get("lease_start") and dt <= ctx["lease_start"]:
                return False, "lease end must be after lease start", dt.date().isoformat()
            return True, None, dt.date().isoformat()
    except ValueError as e:
        return False, str(e), value
    return (len(value.strip()) > 0), None, value.strip()


def run_extraction(db: Session, org_id: str, doc: Document, version: DocumentVersion, pages: list[dict]) -> list[Extraction]:
    kept = {e.field for e in db.query(Extraction).filter_by(document_id=doc.id, version_id=version.id, validation_status="verified", superseded=False)}
    pats = PATTERNS.get(doc.doc_type, {})
    out, ctx = [], {}
    for field, pat in pats.items():
        if field in kept:
            continue
        for pg in pages:
            m = re.search(pat, pg["text"])
            if not m:
                continue
            raw = m.group(1).strip()
            if field == "area_sqft":
                raw = f"{m.group(1)} {m.group(2)}"
            ok, msg, norm = validate_extraction(field, raw, ctx)
            if field == "lease_start" and ok:
                ctx["lease_start"] = parse_datetime(norm)
            base = 0.92 if not pg["ocr"] else min(0.85, 0.9 * (pg["ocr_confidence"] or 0) / 100)
            status = "invalid" if not ok else ("unverified" if pg["ocr"] else "valid")
            out.append(Extraction(org_id=org_id, document_id=doc.id, version_id=version.id, page_no=pg["page_no"], field=field, value=norm[:500],
                                  source_text=pg["text"][max(0, m.start() - 20): m.end() + 20].replace("\n", " ")[:600],
                                  confidence=round(base if ok else min(base, 0.3), 3), validation_status=status, validation_message=msg))
            break
    _schema_check(doc.doc_type, out)
    db.add_all(out)
    return out


def _schema_check(doc_type: str, exts: list) -> None:
    """Second validation pass with the Pydantic schema for the document type (types, ranges, cross-field rules)."""
    from app.modules.documents.schemas import validate_set
    values = {e.field: e.value for e in exts if e.validation_status != "invalid"}
    problems = validate_set(doc_type, values)
    for e in exts:
        msg = problems.get(e.field) or (problems.get("__root__") if e.field in ("lease_end",) else None)
        if msg and e.validation_status != "invalid":
            e.validation_status, e.validation_message, e.confidence = "invalid", msg, min(e.confidence, 0.3)


def suggest_property(db: Session, org_id: str, address: str | None, city_hint: str | None = None) -> dict | None:
    if not address:
        return None
    nums = number_tokens(canonical_address(address))
    best, score = None, 0.0
    for p in db.query(Property).filter_by(org_id=org_id, status="active"):
        if number_tokens(canonical_address(p.display_address)) != nums:
            continue
        s = address_similarity(address, p.display_address)
        if s > score:
            best, score = p, s
    return {"property_id": best.id, "address": best.display_address, "score": round(score, 3)} if best and score >= 0.8 else None


def process_version(db: Session, org, doc: Document, version: DocumentVersion, ext: str):
    from app.modules.rag import indexer
    with log_operation("ai_workflow", "document.process", doc=doc.id):
        pages = extract_pages(version.file_path, ext)
        for old in db.query(DocumentPage).filter_by(version_id=version.id):
            db.delete(old)
        db.flush()
        page_rows = [DocumentPage(org_id=org.id, version_id=version.id, page_no=p["page_no"], text=p["text"], ocr=p["ocr"], ocr_confidence=p["ocr_confidence"]) for p in pages]
        db.add_all(page_rows)
        version.page_count, version.ocr_used = len(pages), any(p["ocr"] for p in pages)
        full = "\n".join(p["text"] for p in pages)
        dtype, conf = classify(full)
        doc.doc_type = dtype if doc.doc_type == "unknown" else doc.doc_type
        doc.meta = {**(doc.meta or {}), "classification_confidence": conf, "ocr_used": version.ocr_used}
        db.flush()
        for e in db.query(Extraction).filter(Extraction.document_id == doc.id, Extraction.version_id != version.id, Extraction.superseded.is_(False)):
            e.superseded = True
        exts = run_extraction(db, org.id, doc, version, pages)
        addr = next((e.value for e in exts if e.field == "property_address"), None)
        sug = suggest_property(db, org.id, addr)
        doc.meta = {**doc.meta, "suggested_property": sug, "detected_address": addr}
        lease_start = next((e.value for e in exts if e.field in ("lease_start", "invoice_date")), None)
        if lease_start and not doc.effective_date:
            doc.effective_date = parse_datetime(lease_start)
        doc.status = "processed"
        db.flush()
        indexer.index_document(db, org.id, doc, version, page_rows)


def ext_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def validate_document_upload(filename: str, content: bytes) -> str:
    ext = ext_of(filename)
    if ext not in (".pdf", *IMAGE_EXT):
        raise HTTPException(415, "Only PDF, PNG and JPG documents are supported")
    if not content:
        raise HTTPException(400, "File is empty")
    if len(content) > settings.max_pdf_mb * 1048576:
        raise HTTPException(413, f"File exceeds {settings.max_pdf_mb} MB")
    magic = {".pdf": b"%PDF", ".png": b"\x89PNG", ".jpg": b"\xff\xd8", ".jpeg": b"\xff\xd8"}[ext]
    if not content.startswith(magic):
        raise HTTPException(400, f"File content does not look like a valid {ext[1:].upper()}")
    return ext


def store_version(db: Session, org, doc: Document, filename: str, content: bytes, ext: str) -> DocumentVersion:
    h = file_hash(content)
    last = db.query(DocumentVersion).filter_by(document_id=doc.id).order_by(DocumentVersion.version.desc()).first()
    if last and last.file_hash == h:
        raise HTTPException(409, "This file is identical to the current version")
    billing.check_limit(db, org.id, "storage_bytes", len(content))
    path = storage_path(org.id, "documents") / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(content)
    v = DocumentVersion(org_id=org.id, document_id=doc.id, version=(last.version + 1) if last else 1, file_path=str(path), file_hash=h, size_bytes=len(content))
    db.add(v)
    billing.incr(db, org.id, "storage_bytes", len(content))
    doc.current_version = v.version
    db.flush()
    return v


def create_document(db: Session, org, user_id: str, filename: str, content: bytes, property_id: str | None, doc_type: str | None) -> tuple[Document, DocumentVersion]:
    ext = validate_document_upload(filename, content)
    billing.check_limit(db, org.id, "documents")
    if property_id and not db.query(Property).filter_by(id=property_id, org_id=org.id).first():
        raise HTTPException(404, "Property not found")
    doc = Document(org_id=org.id, name=clean_filename(filename), property_id=property_id, doc_type=doc_type or "unknown", uploaded_by=user_id)
    db.add(doc)
    db.flush()
    v = store_version(db, org, doc, filename, content, ext)
    try:
        process_version(db, org, doc, v, ext)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        doc.status = "failed"
        doc.meta = {**(doc.meta or {}), "error": f"{type(e).__name__}: {e}"[:300]}
        log.error("document processing failed doc=%s", doc.id, exc_info=True)
    billing.incr(db, org.id, "documents", 1)
    audit(db, org.id, user_id, "document.uploaded", "document", doc.id, details={"name": doc.name, "type": doc.doc_type, "status": doc.status})
    return doc, v


def publish_to_record(db: Session, org, doc: Document, user_id: str) -> PropertyRecord:
    from app.modules.intelligence.conflicts import detect_for_property
    from app.modules.intelligence.reindex import reindex_property
    if not doc.property_id:
        raise HTTPException(409, "Link the document to a property before publishing")
    v = db.query(DocumentVersion).filter_by(document_id=doc.id, version=doc.current_version).one()
    exts = {e.field: e for e in db.query(Extraction).filter_by(document_id=doc.id, version_id=v.id, superseded=False)}
    usable = {f: e for f, e in exts.items() if e.validation_status in ("valid", "verified")}
    if v.ocr_used:
        usable = {f: e for f, e in usable.items() if e.validation_status == "verified"}  # OCR output must be human-verified
    if not any(f in usable for f in ("monthly_rent", "area_sqft")):
        raise HTTPException(409, "No valid (or, for OCR documents, verified) rent/area extraction to publish")
    src = db.execute(select(DataSource).where(DataSource.org_id == org.id, DataSource.name == "Document: " + doc.doc_type)).scalar_one_or_none()
    if not src:
        src = DataSource(org_id=org.id, name="Document: " + doc.doc_type, kind="pdf", authority_rank=90, reliability=0.9, evidence_quality=0.95)
        db.add(src)
        db.flush()
    prop = db.get(Property, doc.property_id)
    g = lambda f: usable[f].value if f in usable else None  # noqa: E731
    rec = PropertyRecord(org_id=org.id, property_id=prop.id, source_id=src.id, document_id=doc.id, document_page=(usable.get("monthly_rent") or usable.get("area_sqft")).page_no,
                         source_record_id=f"doc:{doc.id}:v{v.version}", raw_address=prop.display_address, city=prop.city,
                         rent=float(g("monthly_rent")) if g("monthly_rent") else None, area_sqft=float(g("area_sqft")) if g("area_sqft") else None,
                         owner=g("owner"), observed_at=doc.effective_date or utcnow(), effective_date=parse_datetime(g("lease_start")), raw={"document": doc.name})
    db.add(rec)
    db.flush()
    detect_for_property(db, org, prop.id)
    reindex_property(db, org.id, prop.id)
    audit(db, org.id, user_id, "document.published", "document", doc.id, details={"record_id": rec.id})
    return rec


def delete_document(db: Session, org, doc: Document):
    from app.modules.rag.indexer import remove_chunks
    from app.modules.intelligence.conflicts import detect_for_property
    remove_chunks(db, org.id, document_id=doc.id)
    rec_ids = [r.id for r in db.query(PropertyRecord).filter_by(document_id=doc.id)]
    pids = {r.property_id for r in db.query(PropertyRecord).filter_by(document_id=doc.id)}
    remove_chunks(db, org.id, kind="record", ref_ids=rec_ids)
    db.query(PropertyRecord).filter_by(document_id=doc.id).delete()
    for v in db.query(DocumentVersion).filter_by(document_id=doc.id):
        Path(v.file_path).unlink(missing_ok=True)
        db.query(DocumentPage).filter_by(version_id=v.id).delete()
    db.query(Extraction).filter_by(document_id=doc.id).delete()
    db.query(DocumentVersion).filter_by(document_id=doc.id).delete()
    db.delete(doc)
    db.flush()
    for pid in pids:
        detect_for_property(db, org, pid)
