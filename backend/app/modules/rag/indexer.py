"""Builds retrieval chunks (documents, property records, conflicts), embeds them and stores vectors in Chroma/FAISS."""
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.logger import get_logger
from app.models import Chunk
from app.modules.rag.embeddings import get_embedder
from app.modules.rag.vectorstore import get_vector_store

log = get_logger("ai_workflow")


def chunk_text(text: str, size: int = 800, overlap: int = 120) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?\n])\s+", text):
        if len(cur) + len(sent) + 1 > size and cur:
            parts.append(cur.strip())
            cur = cur[-overlap:] + " " + sent
        else:
            cur = (cur + " " + sent).strip()
        while len(cur) > size * 1.5:  # very long unbroken sentence
            parts.append(cur[:size])
            cur = cur[size - overlap:]
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _vmeta(c: Chunk) -> dict:
    m = {"kind": c.kind, "ref_id": c.ref_id, "doc_type": str(c.meta.get("doc_type", "")), "city": str(c.meta.get("city", ""))}
    if c.property_id:
        m["property_id"] = c.property_id
    if c.document_id:
        m["document_id"] = c.document_id
    return m


def embed_and_store(db: Session, org_id: str, chunks: list[Chunk]):
    if not chunks:
        return
    vecs = get_embedder().embed([f"{c.title}\n{c.text}" for c in chunks])
    get_vector_store().upsert(org_id, [c.id for c in chunks], vecs, [_vmeta(c) for c in chunks])


def remove_chunks(db: Session, org_id: str, kind: str | None = None, ref_ids: list[str] | None = None, document_id: str | None = None):
    q = select(Chunk.id).where(Chunk.org_id == org_id)
    if kind:
        q = q.where(Chunk.kind == kind)
    if ref_ids is not None:
        q = q.where(Chunk.ref_id.in_(ref_ids))
    if document_id:
        q = q.where(Chunk.document_id == document_id)
    ids = list(db.execute(q).scalars())
    if not ids:
        return 0
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        get_vector_store().delete(org_id, part)
        db.execute(delete(Chunk).where(Chunk.org_id == org_id, Chunk.id.in_(part)))
    db.flush()
    return len(ids)


def index_document(db: Session, org_id: str, document, version, pages: list, verification: str = "unverified") -> int:
    remove_chunks(db, org_id, kind="document", document_id=document.id)
    chunks = []
    for pg in pages:
        for piece in chunk_text(pg.text):
            chunks.append(Chunk(org_id=org_id, kind="document", ref_id=document.id, document_id=document.id, property_id=document.property_id,
                                page_no=pg.page_no, source_name=document.name, title=f"{document.name} (p.{pg.page_no})", text=piece,
                                effective_date=document.effective_date, verification="ocr_unverified" if pg.ocr else verification,
                                meta={"doc_type": document.doc_type, "version": version.version, "ocr": pg.ocr}))
    db.add_all(chunks)
    db.flush()
    embed_and_store(db, org_id, chunks)
    log.info("indexed document chunks=%s doc=%s", len(chunks), document.id, extra={"operation": "rag.index_document", "outcome": "success"})
    return len(chunks)


def record_text(rec, source_name: str, prop_address: str) -> str:
    bits = [f"Property record from source '{source_name}' for {prop_address}."]
    if rec.property_type:
        bits.append(f"Type: {rec.property_type}.")
    if rec.rent is not None:
        bits.append(f"Monthly rent: {rec.currency} {float(rec.rent):,.2f}.")
    if rec.area_sqft is not None:
        bits.append(f"Area: {rec.area_sqft:,.0f} sq ft.")
    if rec.occupancy:
        bits.append(f"Occupancy: {rec.occupancy}.")
    if rec.owner:
        bits.append(f"Owner: {rec.owner}.")
    if rec.observed_at:
        bits.append(f"Observed on {rec.observed_at:%Y-%m-%d}.")
    return " ".join(bits)


def index_records(db: Session, org_id: str, records: list, source_names: dict, prop_addresses: dict):
    remove_chunks(db, org_id, kind="record", ref_ids=[r.id for r in records])
    chunks = [Chunk(org_id=org_id, kind="record", ref_id=r.id, property_id=r.property_id, source_name=source_names.get(r.source_id, "unknown"),
                    title=f"Record {prop_addresses.get(r.property_id, r.raw_address)}", text=record_text(r, source_names.get(r.source_id, "unknown"), prop_addresses.get(r.property_id, r.raw_address)),
                    observed_at=r.observed_at, effective_date=r.effective_date, verification="source_reported",
                    meta={"city": r.city, "source_id": r.source_id}) for r in records]
    for i in range(0, len(chunks), 200):
        db.add_all(chunks[i:i + 200])
        db.flush()
        embed_and_store(db, org_id, chunks[i:i + 200])


def index_conflict(db: Session, org_id: str, conflict, address: str):
    remove_chunks(db, org_id, kind="conflict", ref_ids=[conflict.id])
    lines = [f"Data conflict on '{conflict.field}' for property {address} (severity {conflict.severity}, status {conflict.status})."]
    for c in conflict.candidates:
        lines.append(f"Source '{c['source_name']}' reports {c['display']}" + (f" (observed {c['observed_at'][:10]})" if c.get("observed_at") else "") + ".")
    if conflict.resolved_value:
        lines.append(f"Resolved value: {conflict.resolved_value}. Note: {conflict.resolution_note or ''}")
    ch = Chunk(org_id=org_id, kind="conflict", ref_id=conflict.id, property_id=conflict.property_id, source_name="PropIntel conflict engine",
               title=f"Conflict: {conflict.field} @ {address}", text=" ".join(lines), verification="system_detected",
               meta={"field": conflict.field, "severity": conflict.severity})
    db.add(ch)
    db.flush()
    embed_and_store(db, org_id, [ch])
