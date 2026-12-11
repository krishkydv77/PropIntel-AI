"""Retention policy: removes operational data older than the organization's retention window.
Audit records are NEVER deleted by retention (they are the compliance record); documents/properties are only removed through approved deletion requests."""
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import AIConversation, AIMessage, Notification, Organization, QualitySnapshot, ReviewTask
from app.modules.governance.audit import audit
from app.workers.jobs import register

log = get_logger("audit")


def apply_retention(db: Session, org: Organization) -> dict:
    cutoff = utcnow() - timedelta(days=org.retention_days)
    conv_ids = [c for (c,) in db.execute(select(AIConversation.id).where(AIConversation.org_id == org.id, AIConversation.created_at < cutoff))]
    msgs = convs = 0
    if conv_ids:
        msgs = db.execute(delete(AIMessage).where(AIMessage.conversation_id.in_(conv_ids))).rowcount
        convs = db.execute(delete(AIConversation).where(AIConversation.id.in_(conv_ids))).rowcount
    notes = db.execute(delete(Notification).where(Notification.org_id == org.id, Notification.read.is_(True), Notification.created_at < cutoff)).rowcount
    tasks = db.execute(delete(ReviewTask).where(ReviewTask.org_id == org.id, ReviewTask.status.in_(["done", "cancelled"]), ReviewTask.closed_at < cutoff)).rowcount
    snaps = db.execute(delete(QualitySnapshot).where(QualitySnapshot.org_id == org.id, QualitySnapshot.created_at < cutoff)).rowcount
    res = {"cutoff": cutoff.isoformat(), "ai_conversations": convs, "ai_messages": msgs, "notifications": notes, "closed_tasks": tasks, "quality_snapshots": snaps}
    audit(db, org.id, None, "retention.applied", "organization", org.id, details=res)
    return res


@register("governance.retention")
def run_all():
    db = SessionLocal()
    try:
        for org in db.query(Organization).filter(Organization.status == "active"):
            apply_retention(db, org)
        db.commit()
    finally:
        db.close()
