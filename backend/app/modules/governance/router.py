import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require
from app.core.database import get_db
from app.core.security import utcnow
from app.models import (ApprovalRequest, AuditRecord, Comment, Conflict, DataSource, DeletionRequest, Document, GoldenField, ImportJob, Membership,
                        Notification, Property, PropertyRecord, ReviewTask, User)
from app.modules.governance import audit as audit_mod
from app.modules.governance import service
from app.modules.governance.audit import audit
from app.modules.organizations.settings import org_setting

router = APIRouter(tags=["Governance"])


# ------------------------------------------------------------------ review tasks
class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = ""
    priority: str = "medium"
    assignee_id: str | None = None
    resource_type: str = ""
    resource_id: str = ""


class TaskUpdate(BaseModel):
    status: str | None = None
    assignee_id: str | None = None
    priority: str | None = None


def _task(t: ReviewTask):
    return {"id": t.id, "title": t.title, "description": t.description, "task_type": t.task_type, "resource_type": t.resource_type, "resource_id": t.resource_id,
            "assignee_id": t.assignee_id, "status": t.status, "priority": t.priority, "due_at": t.due_at, "escalated": t.escalated,
            "overdue": bool(t.due_at and t.due_at < utcnow() and t.status in ("open", "in_progress")), "created_at": t.created_at}


@router.get("/review/tasks")
def list_tasks(status: str | None = None, mine: bool = False, p: Principal = Depends(require("review:read")), db: Session = Depends(get_db)):
    q = select(ReviewTask).where(ReviewTask.org_id == p.org_id)
    if status:
        q = q.where(ReviewTask.status == status)
    if mine:
        q = q.where(ReviewTask.assignee_id == p.user_id)
    return [_task(t) for t in db.execute(q.order_by(ReviewTask.created_at.desc()).limit(200)).scalars()]


def _member_check(db, p, user_id):
    if user_id and not db.query(Membership).filter_by(org_id=p.org_id, user_id=user_id, status="active").first():
        raise HTTPException(422, "assignee is not an active member of this organization")


@router.post("/review/tasks", status_code=201)
def create_task(body: TaskIn, p: Principal = Depends(require("review:manage")), db: Session = Depends(get_db)):
    if body.priority not in ("low", "medium", "high", "critical"):
        raise HTTPException(422, "invalid priority")
    _member_check(db, p, body.assignee_id)
    t = service.create_task(db, p.org, body.title, "general", body.resource_type, body.resource_id, body.priority, body.assignee_id, body.description, p.user_id)
    audit(db, p.org_id, p.user_id, "task.created", "review_task", t.id)
    db.commit()
    return _task(t)


@router.patch("/review/tasks/{task_id}")
def update_task(task_id: str, body: TaskUpdate, p: Principal = Depends(require("review:manage")), db: Session = Depends(get_db)):
    t = db.query(ReviewTask).filter_by(id=task_id, org_id=p.org_id).first()
    if not t:
        raise HTTPException(404, "Task not found")
    if body.status:
        if body.status not in ("open", "in_progress", "done", "cancelled"):
            raise HTTPException(422, "invalid status")
        t.status = body.status
        t.closed_at = utcnow() if body.status in ("done", "cancelled") else None
    if body.assignee_id is not None:
        _member_check(db, p, body.assignee_id)
        t.assignee_id = body.assignee_id
        service.notify(db, p.org_id, [body.assignee_id], f"Task assigned: {t.title}", "#/review")
    if body.priority:
        t.priority = body.priority
    audit(db, p.org_id, p.user_id, "task.updated", "review_task", t.id, details=body.model_dump(exclude_none=True))
    db.commit()
    return _task(t)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


@router.get("/comments/{resource_type}/{resource_id}")
def list_comments(resource_type: str, resource_id: str, p: Principal = Depends(require("review:read")), db: Session = Depends(get_db)):
    rows = db.execute(select(Comment, User.full_name, User.email).join(User, User.id == Comment.author_id)
                      .where(Comment.org_id == p.org_id, Comment.resource_type == resource_type, Comment.resource_id == resource_id).order_by(Comment.created_at)).all()
    return [{"id": c.id, "author": n or e, "body": c.body, "created_at": c.created_at} for c, n, e in rows]


@router.post("/comments/{resource_type}/{resource_id}", status_code=201)
def add_comment(resource_type: str, resource_id: str, body: CommentIn, p: Principal = Depends(require("review:manage")), db: Session = Depends(get_db)):
    if resource_type not in ("task", "conflict"):
        raise HTTPException(422, "resource_type must be task or conflict")
    model = ReviewTask if resource_type == "task" else Conflict
    if not db.query(model).filter_by(id=resource_id, org_id=p.org_id).first():
        raise HTTPException(404, "Resource not found")
    c = Comment(org_id=p.org_id, resource_type=resource_type, resource_id=resource_id, author_id=p.user_id, body=body.body)
    db.add(c)
    audit(db, p.org_id, p.user_id, "comment.added", resource_type, resource_id)
    db.commit()
    return {"id": c.id}


# ------------------------------------------------------------------ approvals
class DecisionIn(BaseModel):
    approve: bool
    note: str = ""


@router.get("/approvals")
def list_approvals(status: str | None = None, p: Principal = Depends(require("approvals:read")), db: Session = Depends(get_db)):
    q = select(ApprovalRequest).where(ApprovalRequest.org_id == p.org_id)
    if status:
        q = q.where(ApprovalRequest.status == status)
    return [{"id": a.id, "kind": a.kind, "resource_type": a.resource_type, "resource_id": a.resource_id, "payload": a.payload, "status": a.status,
             "requested_by": a.requested_by, "decided_by": a.decided_by, "decided_at": a.decided_at, "decision_note": a.decision_note,
             "created_at": a.created_at, "can_decide": p.can("approvals:decide") and a.requested_by != p.user_id and a.status == "pending"}
            for a in db.execute(q.order_by(ApprovalRequest.created_at.desc()).limit(200)).scalars()]


@router.post("/approvals/{approval_id}/decide")
def decide(approval_id: str, body: DecisionIn, p: Principal = Depends(require("approvals:decide")), db: Session = Depends(get_db)):
    a = db.query(ApprovalRequest).filter_by(id=approval_id, org_id=p.org_id).first()
    if not a:
        raise HTTPException(404, "Approval not found")
    service.decide_approval(db, p.org, a, p.user_id, body.approve, body.note)
    db.commit()
    return {"status": a.status}


# ------------------------------------------------------------------ notifications
@router.get("/notifications")
def notifications(unread: bool = False, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    q = select(Notification).where(Notification.org_id == p.org_id, Notification.user_id == p.user_id)
    if unread:
        q = q.where(Notification.read.is_(False))
    rows = db.execute(q.order_by(Notification.created_at.desc()).limit(50)).scalars().all()
    return [{"id": n.id, "message": n.message, "link": n.link, "read": n.read, "created_at": n.created_at} for n in rows]


@router.post("/notifications/read-all")
def read_all(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    db.query(Notification).filter_by(org_id=p.org_id, user_id=p.user_id, read=False).update({"read": True})
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ audit explorer
def _audit_query(p, action, actor_id, resource_type, since, until, outcome):
    q = select(AuditRecord).where(AuditRecord.org_id == p.org_id)
    for col, val in ((AuditRecord.actor_id, actor_id), (AuditRecord.resource_type, resource_type), (AuditRecord.outcome, outcome)):
        if val:
            q = q.where(col == val)
    if action:
        q = q.where(AuditRecord.action.like(f"{action}%"))
    if since:
        q = q.where(AuditRecord.created_at >= since)
    if until:
        q = q.where(AuditRecord.created_at <= until)
    return q


@router.get("/audit")
def audit_list(action: str | None = None, actor_id: str | None = None, resource_type: str | None = None, outcome: str | None = None,
               since: datetime | None = None, until: datetime | None = None, page: int = 1, size: int = 50,
               p: Principal = Depends(require("audit:read")), db: Session = Depends(get_db)):
    q = _audit_query(p, action, actor_id, resource_type, since, until, outcome)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar()
    rows = db.execute(q.order_by(AuditRecord.id.desc()).limit(min(size, 200)).offset((max(page, 1) - 1) * size)).scalars().all()
    return {"total": total, "items": [{"id": r.id, "action": r.action, "actor_id": r.actor_id, "resource_type": r.resource_type, "resource_id": r.resource_id,
                                       "outcome": r.outcome, "details": r.details, "correlation_id": r.correlation_id, "created_at": r.created_at} for r in rows]}


@router.get("/audit/verify")
def audit_verify(p: Principal = Depends(require("audit:read")), db: Session = Depends(get_db)):
    return audit_mod.verify_chain(db, p.org_id)


def _csv_safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


@router.get("/audit/export.csv")
def audit_export(action: str | None = None, since: datetime | None = None, until: datetime | None = None,
                 p: Principal = Depends(require("audit:export")), db: Session = Depends(get_db)):
    rows = db.execute(_audit_query(p, action, None, None, since, until, None).order_by(AuditRecord.id).limit(50000)).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "time", "actor", "action", "resource_type", "resource_id", "outcome", "correlation_id"])
    for r in rows:
        w.writerow([_csv_safe(x) for x in (r.id, r.created_at, r.actor_id, r.action, r.resource_type, r.resource_id, r.outcome, r.correlation_id)])
    audit(db, p.org_id, p.user_id, "audit.exported", "audit", "", details={"rows": len(rows)})
    db.commit()
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="audit_export.csv"'})


# ------------------------------------------------------------------ lineage / deletion / compliance
@router.get("/governance/lineage/{property_id}")
def lineage(property_id: str, p: Principal = Depends(require("properties:read")), db: Session = Depends(get_db)):
    prop = db.query(Property).filter_by(id=property_id, org_id=p.org_id).first()
    if not prop:
        raise HTTPException(404, "Property not found")
    sources = {s.id: s for s in db.query(DataSource).filter_by(org_id=p.org_id)}
    recs = db.query(PropertyRecord).filter_by(property_id=property_id).order_by(PropertyRecord.created_at).all()
    jobs = {j.id: j for j in db.query(ImportJob).filter(ImportJob.id.in_([r.import_job_id for r in recs if r.import_job_id]))} if recs else {}
    nodes = [{"record_id": r.id, "source": sources[r.source_id].name if r.source_id in sources else None,
              "import_job": jobs[r.import_job_id].filename if r.import_job_id in jobs else None, "row": r.row_number, "document_id": r.document_id,
              "observed_at": r.observed_at, "ingested_at": r.created_at} for r in recs]
    golden = [{"field": g.field, "value": g.value, "method": g.method, "record_id": g.record_id, "source": sources[g.source_id].name if g.source_id in sources else None,
               "resolved_by": g.resolved_by, "resolved_at": g.resolved_at, "confidence": g.confidence} for g in db.query(GoldenField).filter_by(property_id=property_id)]
    return {"property_id": property_id, "records": nodes, "golden_fields": golden}


class DeletionIn(BaseModel):
    target_type: str
    target_id: str
    reason: str = Field(min_length=5, max_length=500)


@router.post("/governance/deletions", status_code=202)
def request_deletion(body: DeletionIn, p: Principal = Depends(require("governance:manage")), db: Session = Depends(get_db)):
    model = {"document": Document, "import": ImportJob, "property": Property}.get(body.target_type)
    if not model:
        raise HTTPException(422, "target_type must be document, import or property")
    if not db.query(model).filter_by(id=body.target_id, org_id=p.org_id).first():
        raise HTTPException(404, "Target not found")
    dr = DeletionRequest(org_id=p.org_id, target_type=body.target_type, target_id=body.target_id, requested_by=p.user_id, reason=body.reason)
    db.add(dr)
    db.flush()
    if org_setting(p.org, "require_approval_deletions"):
        a = service.create_approval(db, p.org_id, p.user_id, "deletion", body.target_type, body.target_id, {"reason": body.reason}, f"delete {body.target_type}")
        dr.approval_id = a.id
        db.commit()
        return {"status": "pending_approval", "approval_id": a.id, "request_id": dr.id}
    service.execute_deletion(db, p.org, dr, p.user_id)
    db.commit()
    return {"status": "executed", "request_id": dr.id}


@router.get("/governance/deletions")
def list_deletions(p: Principal = Depends(require("governance:manage")), db: Session = Depends(get_db)):
    return [{"id": d.id, "target_type": d.target_type, "target_id": d.target_id, "status": d.status, "reason": d.reason, "created_at": d.created_at}
            for d in db.query(DeletionRequest).filter_by(org_id=p.org_id).order_by(DeletionRequest.created_at.desc()).limit(100)]


@router.get("/governance/compliance")
def compliance(p: Principal = Depends(require("governance:manage")), db: Session = Depends(get_db)):
    def cnt(model, *conds):
        return db.execute(select(func.count()).select_from(model).where(model.org_id == p.org_id, *conds)).scalar()
    members = db.query(Membership, User).join(User, User.id == Membership.user_id).filter(Membership.org_id == p.org_id, Membership.status == "active").all()
    return {"audit_chain": audit_mod.verify_chain(db, p.org_id), "audit_records": cnt(AuditRecord),
            "denied_actions": cnt(AuditRecord, AuditRecord.outcome == "denied"),
            "approvals": {"pending": cnt(ApprovalRequest, ApprovalRequest.status == "pending"), "approved": cnt(ApprovalRequest, ApprovalRequest.status == "approved"),
                          "rejected": cnt(ApprovalRequest, ApprovalRequest.status == "rejected")},
            "overdue_tasks": cnt(ReviewTask, ReviewTask.status.in_(["open", "in_progress"]), ReviewTask.due_at < utcnow()),
            "deletions_executed": cnt(DeletionRequest, DeletionRequest.status == "executed"),
            "access_review": [{"email": u.email, "role": m.role, "mfa": u.mfa_enabled, "last_login": u.last_login_at} for m, u in members],
            "members_without_mfa": sum(1 for _, u in members if not u.mfa_enabled), "retention_days": p.org.retention_days}


@router.post("/governance/escalate")
def escalate_now(p: Principal = Depends(require("governance:manage"))):
    return {"escalated": service.escalate_overdue(p.org_id)}


@router.post("/governance/retention/run")
def run_retention(p: Principal = Depends(require("governance:manage")), db: Session = Depends(get_db)):
    from app.modules.governance.retention import apply_retention
    res = apply_retention(db, p.org)
    db.commit()
    return res
