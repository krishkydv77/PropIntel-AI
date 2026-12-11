from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.core.permissions import allowed_cities
from app.core.security import utcnow
from app.models import Comment, Conflict, ConflictEvent, MatchCandidate, MergeEvent, Membership, Property, QualityRule, QualitySnapshot
from app.modules.governance import service as gov
from app.modules.governance.audit import audit
from app.modules.intelligence import conflicts as engine
from app.modules.intelligence import matching, quality
from app.modules.intelligence.reindex import reindex_property
from app.modules.organizations.settings import org_setting
from app.modules.properties.router import get_property_or_404

router = APIRouter(tags=["Intelligence"])


# ================================================================== conflicts
def _c_out(c: Conflict, prop: Property | None = None, full=False):
    d = {"id": c.id, "property_id": c.property_id, "address": prop.display_address if prop else None, "city": prop.city if prop else None, "field": c.field,
         "severity": c.severity, "status": c.status, "assignee_id": c.assignee_id, "due_at": c.due_at, "overdue": bool(c.due_at and c.due_at < utcnow() and c.status in ("open", "needs_approval")),
         "candidates": c.candidates, "recommendation": c.recommendation, "resolved_value": c.resolved_value, "resolution_note": c.resolution_note,
         "resolved_by": c.resolved_by, "resolved_at": c.resolved_at, "created_at": c.created_at}
    return d


def _get_conflict(db, p, conflict_id) -> Conflict:
    c = db.query(Conflict).filter_by(id=conflict_id, org_id=p.org_id).first()
    if not c:
        raise HTTPException(404, "Conflict not found")
    get_property_or_404(db, p, c.property_id)  # ABAC
    return c


@router.get("/conflicts")
def list_conflicts(status: str | None = None, severity: str | None = None, field: str | None = None, property_id: str | None = None,
                   assignee_id: str | None = None, overdue: bool = False, page: int = 1, size: int = 25,
                   p: Principal = Depends(require("conflicts:read")), db: Session = Depends(get_db)):
    q = select(Conflict, Property).join(Property, Property.id == Conflict.property_id).where(Conflict.org_id == p.org_id)
    cities = allowed_cities(p.attributes)
    if cities is not None:
        q = q.where(func.lower(Property.city).in_(cities))
    for col, val in ((Conflict.status, status), (Conflict.severity, severity), (Conflict.field, field), (Conflict.property_id, property_id), (Conflict.assignee_id, assignee_id)):
        if val:
            q = q.where(col == val)
    if overdue:
        q = q.where(Conflict.due_at < utcnow(), Conflict.status.in_(["open", "needs_approval"]))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar()
    sev_order = func.field(Conflict.severity, "critical", "high", "medium", "low") if db.bind.dialect.name == "mysql" else Conflict.created_at.desc()
    rows = db.execute(q.order_by(Conflict.created_at.desc()).limit(min(size, 100)).offset((max(page, 1) - 1) * size)).all()
    return {"total": total, "items": [_c_out(c, pr) for c, pr in rows]}


@router.get("/conflicts/{conflict_id}")
def get_conflict(conflict_id: str, p: Principal = Depends(require("conflicts:read")), db: Session = Depends(get_db)):
    c = _get_conflict(db, p, conflict_id)
    prop = db.get(Property, c.property_id)
    events = db.query(ConflictEvent).filter_by(conflict_id=c.id).order_by(ConflictEvent.created_at).all()
    out = _c_out(c, prop, True)
    out["events"] = [{"action": e.action, "from": e.from_status, "to": e.to_status, "note": e.note, "actor_id": e.actor_id, "at": e.created_at} for e in events]
    out["comments"] = db.query(Comment).filter_by(resource_type="conflict", resource_id=c.id).count()
    return out


class AssignIn(BaseModel):
    assignee_id: str


@router.post("/conflicts/{conflict_id}/assign")
def assign(conflict_id: str, body: AssignIn, p: Principal = Depends(require("conflicts:assign")), db: Session = Depends(get_db)):
    c = _get_conflict(db, p, conflict_id)
    if not db.query(Membership).filter_by(org_id=p.org_id, user_id=body.assignee_id, status="active").first():
        raise HTTPException(422, "assignee is not an active member")
    c.assignee_id = body.assignee_id
    db.add(ConflictEvent(org_id=p.org_id, conflict_id=c.id, actor_id=p.user_id, action="assigned", note=body.assignee_id))
    gov.notify(db, p.org_id, [body.assignee_id], f"Conflict assigned to you ({c.field})", "#/conflicts")
    audit(db, p.org_id, p.user_id, "conflict.assigned", "conflict", c.id, details={"assignee": body.assignee_id})
    db.commit()
    return {"ok": True}


class ResolveIn(BaseModel):
    record_id: str
    note: str = Field(min_length=5, max_length=2000)


@router.post("/conflicts/{conflict_id}/resolve")
def resolve(conflict_id: str, body: ResolveIn, p: Principal = Depends(require("conflicts:resolve")), db: Session = Depends(get_db)):
    c = _get_conflict(db, p, conflict_id)
    if c.status != "open":
        raise HTTPException(409, f"Conflict is '{c.status}'")
    if not any(x["record_id"] == body.record_id for x in c.candidates):
        raise HTTPException(422, "record_id is not one of the conflict candidates")
    if c.severity in ("high", "critical") and org_setting(p.org, "require_approval_high_conflicts"):
        a = gov.create_approval(db, p.org_id, p.user_id, "conflict_resolution", "conflict", c.id,
                                {"conflict_id": c.id, "record_id": body.record_id, "note": body.note}, f"resolve {c.severity} {c.field} conflict")
        c.status = "needs_approval"
        db.add(ConflictEvent(org_id=p.org_id, conflict_id=c.id, actor_id=p.user_id, action="approval_requested", from_status="open", to_status="needs_approval", note=body.note))
        db.commit()
        return _resp(202, {"status": "needs_approval", "approval_id": a.id})
    engine.resolve_conflict(db, p.org, c, p.user_id, body.record_id, body.note)
    gov._reindex_conflict(db, p.org, c)
    db.commit()
    return {"status": "resolved", "resolved_value": c.resolved_value}


def _resp(code, body):
    from fastapi.responses import JSONResponse
    return JSONResponse(body, status_code=code)


@router.post("/intelligence/recompute")
def recompute(p: Principal = Depends(require("conflicts:assign")), db: Session = Depends(get_db)):
    ids = [i for (i,) in db.execute(select(Property.id).where(Property.org_id == p.org_id, Property.status == "active"))]
    total = {"conflicts_opened": 0, "conflicts_updated": 0, "golden_set": 0, "closed": 0}
    for pid in ids:
        for k, v in engine.detect_for_property(db, p.org, pid).items():
            total[k] += v
    audit(db, p.org_id, p.user_id, "intelligence.recomputed", "organization", p.org_id, details=total)
    db.commit()
    return {"properties": len(ids), **total}


# ================================================================== entity resolution
@router.get("/entities/candidates")
def candidates(status: str = "pending", p: Principal = Depends(require("entities:read")), db: Session = Depends(get_db)):
    rows = db.query(MatchCandidate).filter_by(org_id=p.org_id, status=status).order_by(MatchCandidate.score.desc()).limit(200).all()
    props = {x.id: x for x in db.query(Property).filter(Property.id.in_([i for r in rows for i in (r.property_a, r.property_b)]))} if rows else {}
    return [{"id": r.id, "score": r.score, "rule": r.rule, "status": r.status,
             "a": {"id": r.property_a, "address": props[r.property_a].display_address, "city": props[r.property_a].city},
             "b": {"id": r.property_b, "address": props[r.property_b].display_address, "city": props[r.property_b].city}} for r in rows if r.property_a in props and r.property_b in props]


@router.post("/entities/scan")
def scan(p: Principal = Depends(require("entities:manage")), db: Session = Depends(get_db)):
    n = matching.scan_duplicates(db, p.org)
    audit(db, p.org_id, p.user_id, "entity.scanned", "organization", p.org_id, details={"new_candidates": n})
    db.commit()
    return {"new_candidates": n}


class MergeIn(BaseModel):
    survivor_id: str
    merged_id: str


class ConfirmIn(BaseModel):
    survivor_id: str | None = None


def _do_merge(db, p, survivor, merged, candidate=None):
    get_property_or_404(db, p, survivor)
    get_property_or_404(db, p, merged)
    if org_setting(p.org, "require_approval_merges"):
        a = gov.create_approval(db, p.org_id, p.user_id, "merge", "property", survivor, {"survivor_id": survivor, "merged_id": merged}, "merge duplicate properties")
        db.commit()
        return _resp(202, {"status": "needs_approval", "approval_id": a.id})
    try:
        ev = matching.merge_properties(db, p.org, survivor, merged, p.user_id)
    except (ValueError, LookupError) as e:
        raise HTTPException(409, str(e))
    reindex_property(db, p.org_id, survivor)
    if candidate:
        candidate.status, candidate.decided_by = "merged", p.user_id
    db.commit()
    return {"status": "merged", "merge_event_id": ev.id, "records_moved": len(ev.moved_record_ids)}


@router.post("/entities/merge")
def merge(body: MergeIn, p: Principal = Depends(require("entities:manage")), db: Session = Depends(get_db)):
    return _do_merge(db, p, body.survivor_id, body.merged_id)


@router.post("/entities/candidates/{cid}/confirm")
def confirm(cid: str, body: ConfirmIn, p: Principal = Depends(require("entities:manage")), db: Session = Depends(get_db)):
    c = db.query(MatchCandidate).filter_by(id=cid, org_id=p.org_id, status="pending").first()
    if not c:
        raise HTTPException(404, "Pending candidate not found")
    survivor = body.survivor_id or c.property_a
    if survivor not in (c.property_a, c.property_b):
        raise HTTPException(422, "survivor must be one of the candidate properties")
    merged = c.property_b if survivor == c.property_a else c.property_a
    return _do_merge(db, p, survivor, merged, c)


@router.post("/entities/candidates/{cid}/reject")
def reject(cid: str, p: Principal = Depends(require("entities:manage")), db: Session = Depends(get_db)):
    c = db.query(MatchCandidate).filter_by(id=cid, org_id=p.org_id, status="pending").first()
    if not c:
        raise HTTPException(404, "Pending candidate not found")
    c.status, c.decided_by = "rejected", p.user_id
    audit(db, p.org_id, p.user_id, "entity.match_rejected", "match_candidate", c.id)
    db.commit()
    return {"status": "rejected"}


@router.get("/entities/merges")
def merges(p: Principal = Depends(require("entities:read")), db: Session = Depends(get_db)):
    return [{"id": m.id, "survivor_id": m.survivor_id, "merged_id": m.merged_id, "records_moved": len(m.moved_record_ids), "reversed": m.reversed, "created_at": m.created_at}
            for m in db.query(MergeEvent).filter_by(org_id=p.org_id).order_by(MergeEvent.created_at.desc()).limit(100)]


@router.post("/entities/merges/{event_id}/unmerge")
def unmerge(event_id: str, p: Principal = Depends(require("entities:manage")), db: Session = Depends(get_db)):
    try:
        ev = matching.unmerge(db, p.org, event_id, p.user_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    reindex_property(db, p.org_id, ev.survivor_id)
    reindex_property(db, p.org_id, ev.merged_id)
    db.commit()
    return {"status": "unmerged", "restored_property_id": ev.merged_id}


# ================================================================== data quality
@router.get("/quality")
def quality_overview(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return quality.compute(db, p.org)


@router.get("/quality/snapshots")
def snapshots(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    rows = db.query(QualitySnapshot).filter_by(org_id=p.org_id).order_by(QualitySnapshot.created_at.desc()).limit(60).all()
    return [{"at": s.created_at, **s.metrics} for s in reversed(rows)]


@router.get("/quality/sources")
def source_scores(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return quality.source_reliability(db, p.org)


class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    field: str
    rule_type: str
    params: dict = {}
    severity: str = "medium"


@router.get("/quality/rules")
def list_rules(p: Principal = Depends(require("analytics:read")), db: Session = Depends(get_db)):
    return [{"id": r.id, "name": r.name, "field": r.field, "rule_type": r.rule_type, "params": r.params, "severity": r.severity, "active": r.active}
            for r in db.query(QualityRule).filter_by(org_id=p.org_id)]


@router.post("/quality/rules", status_code=201)
def create_rule(body: RuleIn, p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    if body.field not in ("rent", "area_sqft", "owner", "occupancy", "property_type", "city", "raw_address"):
        raise HTTPException(422, "unsupported field")
    if body.rule_type not in ("required", "range", "regex", "enum"):
        raise HTTPException(422, "rule_type must be required|range|regex|enum")
    if body.rule_type == "regex":
        import re
        try:
            re.compile(body.params.get("pattern", ""))
        except re.error:
            raise HTTPException(422, "invalid regex")
    r = QualityRule(org_id=p.org_id, **body.model_dump())
    db.add(r)
    audit(db, p.org_id, p.user_id, "quality.rule_created", "quality_rule", r.id)
    db.commit()
    return {"id": r.id}


@router.delete("/quality/rules/{rule_id}")
def delete_rule(rule_id: str, p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    r = db.query(QualityRule).filter_by(id=rule_id, org_id=p.org_id).first()
    if not r:
        raise HTTPException(404, "Rule not found")
    db.delete(r)
    audit(db, p.org_id, p.user_id, "quality.rule_deleted", "quality_rule", rule_id)
    db.commit()
    return {"ok": True}
