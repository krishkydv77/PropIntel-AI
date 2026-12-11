from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimeMixin


def org_fk():
    return mapped_column(ForeignKey("organizations.id"), index=True)


class DataSource(Base, IdMixin, TimeMixin):
    __tablename__ = "data_sources"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_source_name"),)
    org_id: Mapped[str] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))  # csv|excel|pdf|rest_api|webhook|sftp|database
    authority_rank: Mapped[int] = mapped_column(Integer, default=50)  # 0-100, business authority (lease > CRM > scraper)
    reliability: Mapped[float] = mapped_column(Float, default=0.7)  # 0-1 configured prior
    field_priority: Mapped[dict] = mapped_column(JSON, default=dict)  # {"rent": 90, "owner": 40} overrides authority per field
    evidence_quality: Mapped[float] = mapped_column(Float, default=0.5)  # 0-1 (documents/contract-backed are higher)
    config_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet-encrypted JSON credentials
    schedule_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ImportJob(Base, IdMixin, TimeMixin):
    __tablename__ = "import_jobs"
    __table_args__ = (Index("ix_import_org_hash", "org_id", "file_hash"),)
    org_id: Mapped[str] = org_fk()
    source_id: Mapped[str | None] = mapped_column(ForeignKey("data_sources.id"), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    filename: Mapped[str] = mapped_column(String(300))
    file_hash: Mapped[str] = mapped_column(String(64))
    file_path: Mapped[str] = mapped_column(String(500))
    file_kind: Mapped[str] = mapped_column(String(10))  # csv|xlsx|json
    status: Mapped[str] = mapped_column(String(30), default="uploaded")
    # uploaded|queued|running|completed|completed_with_errors|failed|cancelled
    mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_processed: Mapped[int] = mapped_column(Integer, default=0)
    rows_ok: Mapped[int] = mapped_column(Integer, default=0)
    rows_failed: Mapped[int] = mapped_column(Integer, default=0)
    error_report: Mapped[list] = mapped_column(JSON, default=list)
    fatal_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retries: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Property(Base, IdMixin, TimeMixin):
    """Property master record (one per real-world property after entity resolution)."""
    __tablename__ = "properties"
    __table_args__ = (Index("ix_prop_org_key", "org_id", "normalized_key"), Index("ix_prop_org_city", "org_id", "city"))
    org_id: Mapped[str] = org_fk()
    display_address: Mapped[str] = mapped_column(String(500))
    normalized_key: Mapped[str] = mapped_column(String(300))
    city: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|merged|deleted
    merged_into: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PropertyIdentifier(Base, IdMixin, TimeMixin):
    __tablename__ = "property_identifiers"
    __table_args__ = (UniqueConstraint("org_id", "scheme", "value", name="uq_identifier"),)
    org_id: Mapped[str] = org_fk()
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    scheme: Mapped[str] = mapped_column(String(40))  # parcel_id|crm_id|source_record
    value: Mapped[str] = mapped_column(String(160))


class PropertyRecord(Base, IdMixin, TimeMixin):
    """Immutable source observation. Never overwritten; conflicts are computed across records."""
    __tablename__ = "property_records"
    __table_args__ = (Index("ix_rec_org_prop", "org_id", "property_id"), Index("ix_rec_job", "import_job_id"))
    org_id: Mapped[str] = org_fk()
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"))
    source_id: Mapped[str | None] = mapped_column(ForeignKey("data_sources.id"), nullable=True)
    import_job_id: Mapped[str | None] = mapped_column(ForeignKey("import_jobs.id"), nullable=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_record_id: Mapped[str] = mapped_column(String(160), default="")
    row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_address: Mapped[str] = mapped_column(String(500))
    city: Mapped[str] = mapped_column(String(120), default="")
    property_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    rent: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    area_sqft: Mapped[float | None] = mapped_column(Float, nullable=True)
    occupancy: Mapped[str | None] = mapped_column(String(30), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when source says it was updated
    effective_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    raw: Mapped[dict] = mapped_column(JSON, default=dict)


class GoldenField(Base, IdMixin, TimeMixin):
    """Trusted value of a property field + its provenance."""
    __tablename__ = "golden_fields"
    __table_args__ = (UniqueConstraint("property_id", "field", name="uq_golden"),)
    org_id: Mapped[str] = org_fk()
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    field: Mapped[str] = mapped_column(String(40))
    value: Mapped[str] = mapped_column(String(300))
    record_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    method: Mapped[str] = mapped_column(String(30))  # single_source|source_agreement|manual_resolution
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    conflict_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MatchCandidate(Base, IdMixin, TimeMixin):
    __tablename__ = "match_candidates"
    __table_args__ = (UniqueConstraint("property_a", "property_b", name="uq_match_pair"),)
    org_id: Mapped[str] = org_fk()
    property_a: Mapped[str] = mapped_column(String(32))
    property_b: Mapped[str] = mapped_column(String(32))
    score: Mapped[float] = mapped_column(Float)
    rule: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|merged|rejected
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class MergeEvent(Base, IdMixin, TimeMixin):
    __tablename__ = "merge_events"
    org_id: Mapped[str] = org_fk()
    survivor_id: Mapped[str] = mapped_column(String(32))
    merged_id: Mapped[str] = mapped_column(String(32))
    moved_record_ids: Mapped[list] = mapped_column(JSON, default=list)
    moved_identifier_ids: Mapped[list] = mapped_column(JSON, default=list)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reversed: Mapped[bool] = mapped_column(Boolean, default=False)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reversed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Conflict(Base, IdMixin, TimeMixin):
    __tablename__ = "conflicts"
    __table_args__ = (Index("ix_conf_org_status", "org_id", "status"), Index("ix_conf_prop", "property_id", "field"))
    org_id: Mapped[str] = org_fk()
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"))
    field: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))  # low|medium|high|critical
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|needs_approval|resolved|rejected
    candidates: Mapped[list] = mapped_column(JSON, default=list)
    recommendation: Mapped[dict] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64))
    assignee_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_value: Mapped[str | None] = mapped_column(String(300), nullable=True)
    resolved_record_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ConflictEvent(Base, IdMixin, TimeMixin):
    __tablename__ = "conflict_events"
    org_id: Mapped[str] = org_fk()
    conflict_id: Mapped[str] = mapped_column(ForeignKey("conflicts.id"), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class QualityRule(Base, IdMixin, TimeMixin):
    __tablename__ = "quality_rules"
    org_id: Mapped[str] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    field: Mapped[str] = mapped_column(String(40))
    rule_type: Mapped[str] = mapped_column(String(20))  # required|range|regex|enum
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class QualitySnapshot(Base, IdMixin, TimeMixin):
    __tablename__ = "quality_snapshots"
    org_id: Mapped[str] = org_fk()
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
