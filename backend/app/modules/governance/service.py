"""Review tasks, approvals (separation of duties), notifications, SLA escalation, controlled deletion."""
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logger import get_logger
from app.core.permissions import ROLE_PERMISSIONS, can_decide_approval
from app.core.security import utcnow
from app.models import (ApprovalRequest, Conflict, ConflictEvent, DeletionRequest, Document, ImportJob, Membership, Notification, Organization,
                        Property, ReviewTask)
from app.modules.governance.audit import audit
from app.modules.organizations.settings import org_setting
from app.workers.jobs import register

log = get_logger("audit")


def notify(db: Session, org_id: str, user_ids, message: str, link: str = ""):
    for uid in set(user_ids):
        if uid:
            db.add(Notification(org_id=org_id, user_id=uid, message=message[:500], link=link))


def users_with_permission(db: Session, org_id: str, perm: str) -> list[str]:
    roles = [r for r, perms in ROLE_PERMISSIONS.items() if perm in perms]
    return [m.user_id for m in db.query(Membership).filter(Membership.org_id == org_id, Membership.status == "active", Membership.role.in_(roles))]


def create_task(db: Session, org, title: str, task_type="general", resource_type="", resource_id="", priority="medium", assignee_id=None,
                description="", created_by=None, status="open") -> ReviewTask:
    hours = org_setting(org, "sla_hours").get(priority, 72)
    t = ReviewTask(org_id=org.id, title=title[:300], description=description, task_type=task_type, resource_type=resource_type, resource_id=resource_id,
                   priority=priority, assignee_id=assignee_id, created_by=created_by, status=status, due_at=utcnow() + timedelta(hours=hours))
    db.add(t)
    db.flush()
    if assignee_id:
        notify(db, org.id, [assignee_id], f"Task assigned: {title}", "#/review")
    return t


def create_approval(db: Session, org_id: str, requester_id: str, kind: str, resource_type: str, resource_id: str, payload: dict, message: str) -> ApprovalRequest:
    a = ApprovalRequest(org_id=org_id, kind=kind, resource_type=resource_type, resource_id=resource_id, payload=payload, requested_by=requester_id)
    db.add(a)
    db.flush()
    approvers = [u for u in users_with_permission(db, org_id, "approvals:decide") if u != requester_id]
    notify(db, org_id, approvers, f"Approval needed: {message}", "#/approvals")
    audit(db, org_id, requester_id, "approval.requested", "approval", a.id, details={"kind": kind, "resource": resource_id})
    return a


def decide_approval(db: Session, org, approval: ApprovalRequest, decider_id: str, approve: bool, note: str = ""):
    if approval.status != "pending":
        raise HTTPException(409, f"Approval already {approval.status}")
    if not can_decide_approval(decider_id, approval.requested_by):
        raise HTTPException(403, "Separation of duties: you cannot decide your own request")
    approval.status = "approved" if approve else "rejected"
    approval.decided_by, approval.decided_at, approval.decision_note = decider_id, utcnow(), note
    audit(db, org.id, decider_id, f"approval.{approval.status}", "approval", approval.id, details={"kind": approval.kind, "note": note})
    handler = _HANDLERS.get(approval.kind)
    if handler:
        handler(db, org, approval, approve, decider_id)
    notify(db, org.id, [approval.requested_by], f"Your request ({approval.kind}) was {approval.status}", "#/approvals")


def _h_conflict(db, org, a, approve, decider):
    from app.modules.intelligence.conflicts import resolve_conflict
    c = db.get(Conflict, a.payload["conflict_id"])
    if not c or c.org_id != org.id:
        return
    if approve:
        resolve_conflict(db, org, c, a.requested_by, a.payload["record_id"], a.payload.get("note", ""), via_approval=True)
        _reindex_conflict(db, org, c)
    else:
        c.status = "open"
        db.add(ConflictEvent(org_id=org.id, conflict_id=c.id, actor_id=decider, action="approval_rejected", from_status="needs_approval", to_status="open", note=a.decision_note))


def _reindex_conflict(db, org, c):
    from app.modules.rag.indexer import index_conflict
    prop = db.get(Property, c.property_id)
    index_conflict(db, org.id, c, prop.display_address if prop else "")


def _h_merge(db, org, a, approve, decider):
    if approve:
        from app.modules.intelligence.matching import merge_properties
        merge_properties(db, org, a.payload["survivor_id"], a.payload["merged_id"], a.requested_by)


def _h_deletion(db, org, a, approve, decider):
    dr = db.query(DeletionRequest).filter_by(approval_id=a.id).first()
    if not dr:
        return
    if approve:
        execute_deletion(db, org, dr, decider)
    else:
        dr.status = "rejected"


def _h_agent(db, org, a, approve, decider):
    from app.modules.agents.service import resume_after_approval
    resume_after_approval(db, org, a, approve)


def _h_mcp(db, org, a, approve, decider):
    t = db.get(ReviewTask, a.payload.get("task_id"))
    if t and t.org_id == org.id:
        t.status = "open" if approve else "cancelled"


_HANDLERS = {"conflict_resolution": _h_conflict, "merge": _h_merge, "deletion": _h_deletion, "agent_merge_proposals": _h_agent, "mcp_write": _h_mcp}


def execute_deletion(db: Session, org, dr: DeletionRequest, actor_id: str):
    """Hard-deletes an approved target (document files + vectors, import records, or soft-deletes a property)."""
    from app.modules.documents.service import delete_document
    from app.modules.ingestion.service import purge_job_records
    if dr.target_type == "document":
        d = db.query(Document).filter_by(id=dr.target_id, org_id=org.id).first()
        if d:
            delete_document(db, org, d)
    elif dr.target_type == "import":
        j = db.query(ImportJob).filter_by(id=dr.target_id, org_id=org.id).first()
        if j:
            purge_job_records(db, j)
            j.status = "cancelled"
    elif dr.target_type == "property":
        p = db.query(Property).filter_by(id=dr.target_id, org_id=org.id).first()
        if p:
            p.status, p.deleted_at = "deleted", utcnow()
    dr.status, dr.executed_at = "executed", utcnow()
    audit(db, org.id, actor_id, "data.deleted", dr.target_type, dr.target_id, details={"request": dr.id, "reason": dr.reason})


@register("governance.escalate")
def escalate_overdue(org_id: str | None = None):
    """Marks overdue tasks/conflicts as escalated, raises priority and notifies admins."""
    db = SessionLocal()
    try:
        n = 0
        q = select(ReviewTask).where(ReviewTask.status.in_(["open", "in_progress"]), ReviewTask.due_at < utcnow(), ReviewTask.escalated.is_(False))
        if org_id:
            q = q.where(ReviewTask.org_id == org_id)
        for t in db.execute(q).scalars():
            t.escalated = True
            t.priority = {"low": "medium", "medium": "high", "high": "critical"}.get(t.priority, t.priority)
            notify(db, t.org_id, users_with_permission(db, t.org_id, "governance:manage"), f"SLA breached: {t.title}", "#/review")
            audit(db, t.org_id, None, "task.escalated", "review_task", t.id)
            n += 1
        db.commit()
        return n
    finally:
        db.close()
