from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.core.permissions import can_access_city
from app.core.security import utcnow
from app.models import Document, DocumentPage, DocumentVersion, Extraction, Property
from app.modules.documents import service
from app.modules.governance.audit import audit

router = APIRouter(prefix="/documents", tags=["Documents"])
DOC_TYPES = ["lease", "invoice", "maintenance", "ownership", "unknown"]


def _get(db, p, doc_id) -> Document:
    d = db.query(Document).filter_by(id=doc_id, org_id=p.org_id).filter(Document.deleted_at.is_(None)).first()
    if not d:
        raise HTTPException(404, "Document not found")
    if d.property_id:
        prop = db.get(Property, d.property_id)
        if prop and not can_access_city(p.attributes, prop.city):
            raise HTTPException(404, "Document not found")
    return d


def _ext_out(e: Extraction):
    return {"id": e.id, "field": e.field, "value": e.value, "page": e.page_no, "confidence": e.confidence, "status": e.validation_status,
            "message": e.validation_message, "evidence": e.source_text, "original_value": e.original_value, "corrected_by": e.corrected_by}


def _doc_out(d: Document, db, full=False):
    v = db.query(DocumentVersion).filter_by(document_id=d.id, version=d.current_version).first()
    out = {"id": d.id, "name": d.name, "doc_type": d.doc_type, "status": d.status, "property_id": d.property_id, "version": d.current_version,
           "pages": v.page_count if v else 0, "ocr_used": v.ocr_used if v else False, "effective_date": d.effective_date, "created_at": d.created_at,
           "suggested_property": (d.meta or {}).get("suggested_property"), "classification_confidence": (d.meta or {}).get("classification_confidence")}
    if full and v:
        out["extractions"] = [_ext_out(e) for e in db.query(Extraction).filter_by(document_id=d.id, version_id=v.id, superseded=False).order_by(Extraction.field)]
        out["versions"] = [{"version": x.version, "size": x.size_bytes, "pages": x.page_count, "ocr": x.ocr_used, "created_at": x.created_at}
                           for x in db.query(DocumentVersion).filter_by(document_id=d.id).order_by(DocumentVersion.version)]
        out["error"] = (d.meta or {}).get("error")
    return out


@router.post("", status_code=201)
async def upload(file: UploadFile = File(...), property_id: str | None = Form(None), doc_type: str | None = Form(None),
                 p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    if doc_type and doc_type not in DOC_TYPES:
        raise HTTPException(422, f"doc_type must be one of {DOC_TYPES}")
    content = await file.read(service.settings.max_pdf_mb * 1048576 + 1)
    doc, _ = service.create_document(db, p.org, p.user_id, file.filename or "document.pdf", content, property_id, doc_type)
    db.commit()
    return _doc_out(doc, db, full=True)


@router.get("")
def list_documents(doc_type: str | None = None, property_id: str | None = None, page: int = 1, size: int = 25,
                   p: Principal = Depends(require("documents:read")), db: Session = Depends(get_db)):
    q = select(Document).where(Document.org_id == p.org_id, Document.deleted_at.is_(None))
    if doc_type:
        q = q.where(Document.doc_type == doc_type)
    if property_id:
        q = q.where(Document.property_id == property_id)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar()
    rows = db.execute(q.order_by(Document.created_at.desc()).limit(min(size, 100)).offset((max(page, 1) - 1) * size)).scalars().all()
    return {"total": total, "items": [_doc_out(d, db) for d in rows]}


@router.get("/{doc_id}")
def get_doc(doc_id: str, p: Principal = Depends(require("documents:read")), db: Session = Depends(get_db)):
    return _doc_out(_get(db, p, doc_id), db, full=True)


@router.get("/{doc_id}/pages/{page_no}")
def get_page(doc_id: str, page_no: int, p: Principal = Depends(require("documents:read")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    v = db.query(DocumentVersion).filter_by(document_id=d.id, version=d.current_version).one()
    pg = db.query(DocumentPage).filter_by(version_id=v.id, page_no=page_no).first()
    if not pg:
        raise HTTPException(404, "Page not found")
    return {"page": pg.page_no, "text": pg.text, "ocr": pg.ocr, "ocr_confidence": pg.ocr_confidence}


@router.get("/{doc_id}/file")
def download(doc_id: str, p: Principal = Depends(require("documents:read")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    v = db.query(DocumentVersion).filter_by(document_id=d.id, version=d.current_version).one()
    audit(db, p.org_id, p.user_id, "document.downloaded", "document", d.id)
    db.commit()
    return FileResponse(v.file_path, filename=d.name, headers={"X-Content-Type-Options": "nosniff"})


@router.post("/{doc_id}/versions", status_code=201)
async def new_version(doc_id: str, file: UploadFile = File(...), p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    content = await file.read(service.settings.max_pdf_mb * 1048576 + 1)
    ext = service.validate_document_upload(file.filename or d.name, content)
    v = service.store_version(db, p.org, d, file.filename or d.name, content, ext)
    service.process_version(db, p.org, d, v, ext)
    audit(db, p.org_id, p.user_id, "document.version_added", "document", d.id, details={"version": v.version})
    db.commit()
    return _doc_out(d, db, full=True)


class DocUpdate(BaseModel):
    property_id: str | None = None
    doc_type: str | None = None
    effective_date: datetime | None = None


@router.patch("/{doc_id}")
def update_doc(doc_id: str, body: DocUpdate, p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    if body.property_id:
        prop = db.query(Property).filter_by(id=body.property_id, org_id=p.org_id).first()
        if not prop or not can_access_city(p.attributes, prop.city):
            raise HTTPException(404, "Property not found")
        d.property_id = body.property_id
    if body.doc_type:
        if body.doc_type not in DOC_TYPES:
            raise HTTPException(422, f"doc_type must be one of {DOC_TYPES}")
        d.doc_type = body.doc_type
    if body.effective_date:
        d.effective_date = body.effective_date
    audit(db, p.org_id, p.user_id, "document.updated", "document", d.id, details=body.model_dump(mode="json", exclude_none=True))
    db.commit()
    return _doc_out(d, db)


class CorrectIn(BaseModel):
    value: str = Field(min_length=1, max_length=500)
    note: str = ""


def _get_ext(db, p, ext_id) -> Extraction:
    e = db.query(Extraction).filter_by(id=ext_id, org_id=p.org_id).first()
    if not e:
        raise HTTPException(404, "Extraction not found")
    _get(db, p, e.document_id)
    return e


@router.post("/extractions/{ext_id}/correct")
def correct(ext_id: str, body: CorrectIn, p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    e = _get_ext(db, p, ext_id)
    ok, msg, norm = service.validate_extraction(e.field, body.value, {})
    if not ok:
        raise HTTPException(422, f"Corrected value is invalid: {msg}")
    e.original_value = e.original_value or e.value
    e.value, e.validation_status, e.validation_message, e.corrected_by, e.confidence = norm, "verified", None, p.user_id, 1.0
    audit(db, p.org_id, p.user_id, "extraction.corrected", "extraction", e.id, details={"field": e.field, "from": e.original_value, "to": norm})
    db.commit()
    return _ext_out(e)


@router.post("/extractions/{ext_id}/verify")
def verify(ext_id: str, p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    e = _get_ext(db, p, ext_id)
    ok, msg, _ = service.validate_extraction(e.field, e.value, {})
    if not ok:
        raise HTTPException(422, f"Cannot verify an invalid value: {msg}")
    e.validation_status, e.corrected_by, e.confidence = "verified", p.user_id, max(e.confidence, 0.95)
    audit(db, p.org_id, p.user_id, "extraction.verified", "extraction", e.id, details={"field": e.field})
    db.commit()
    return _ext_out(e)


@router.post("/{doc_id}/reprocess")
def reprocess(doc_id: str, p: Principal = Depends(require("documents:write")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    v = db.query(DocumentVersion).filter_by(document_id=d.id, version=d.current_version).one()
    for e in db.query(Extraction).filter(Extraction.document_id == d.id, Extraction.version_id == v.id, Extraction.validation_status != "verified"):
        db.delete(e)  # human-verified values are preserved
    db.flush()
    service.process_version(db, p.org, d, v, service.ext_of(v.file_path))
    audit(db, p.org_id, p.user_id, "document.reprocessed", "document", d.id)
    db.commit()
    return _doc_out(d, db, full=True)


@router.post("/{doc_id}/publish", status_code=201)
def publish(doc_id: str, p: Principal = Depends(require("documents:write", "properties:write")), db: Session = Depends(get_db)):
    d = _get(db, p, doc_id)
    rec = service.publish_to_record(db, p.org, d, p.user_id)
    db.commit()
    return {"record_id": rec.id, "property_id": rec.property_id}
