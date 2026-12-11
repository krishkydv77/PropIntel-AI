from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimeMixin


class Document(Base, IdMixin, TimeMixin):
    __tablename__ = "documents"
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    property_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(30), default="unknown")  # lease|invoice|maintenance|ownership|unknown
    status: Mapped[str] = mapped_column(String(20), default="uploaded")  # uploaded|processed|failed
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    uploaded_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    effective_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class DocumentVersion(Base, IdMixin, TimeMixin):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version", name="uq_docver"),)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    file_path: Mapped[str] = mapped_column(String(500))
    file_hash: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)


class DocumentPage(Base, IdMixin, TimeMixin):
    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("version_id", "page_no", name="uq_page"),)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    ocr: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)


class Extraction(Base, IdMixin, TimeMixin):
    __tablename__ = "extractions"
    __table_args__ = (Index("ix_ext_doc", "document_id", "version_id"),)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"))
    version_id: Mapped[str] = mapped_column(String(32))
    page_no: Mapped[int] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    value: Mapped[str] = mapped_column(String(500))
    source_text: Mapped[str] = mapped_column(String(600), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    validation_status: Mapped[str] = mapped_column(String(20), default="unverified")  # unverified|valid|invalid|verified
    validation_message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    corrected_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    original_value: Mapped[str | None] = mapped_column(String(500), nullable=True)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)


class Chunk(Base, IdMixin, TimeMixin):
    """Retrieval unit (document passage / property record summary / conflict summary). Vector lives in Chroma/FAISS."""
    __tablename__ = "chunks"
    __table_args__ = (Index("ix_chunk_org_kind", "org_id", "kind"), Index("ix_chunk_ref", "org_id", "ref_id"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(String(20))  # document|record|conflict
    ref_id: Mapped[str] = mapped_column(String(32))  # document id / record id / conflict id
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    property_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_name: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    text: Mapped[str] = mapped_column(Text)
    effective_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verification: Mapped[str] = mapped_column(String(20), default="unverified")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
