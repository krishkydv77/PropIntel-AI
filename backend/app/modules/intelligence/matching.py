"""Duplicate scanning, human-confirmed merges and fully reversible unmerge."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import Conflict, GoldenField, MatchCandidate, MergeEvent, Property, PropertyIdentifier, PropertyRecord
from app.modules.governance.audit import audit
from app.modules.intelligence.conflicts import detect_for_property
from app.modules.organizations.settings import org_setting
from app.utils.normalize import address_similarity, canonical_address, clean_text, number_tokens

log = get_logger("ai_workflow")


def scan_duplicates(db: Session, org) -> int:
    props = db.execute(select(Property).where(Property.org_id == org.id, Property.status == "active")).scalars().all()
    review_t = org_setting(org, "match_review_threshold")
    by_city = {}
    for p in props:
        by_city.setdefault(clean_text(p.city), []).append(p)
    created = 0
    for plist in by_city.values():
        for i, a in enumerate(plist):
            na = number_tokens(canonical_address(a.display_address))
            for b in plist[i + 1:]:
                if number_tokens(canonical_address(b.display_address)) != na:
                    continue
                s = address_similarity(a.display_address, b.display_address)
                if s < review_t:
                    continue
                x, y = sorted([a.id, b.id])
                if db.execute(select(MatchCandidate).where(MatchCandidate.property_a == x, MatchCandidate.property_b == y)).first():
                    continue
                db.add(MatchCandidate(org_id=org.id, property_a=x, property_b=y, score=round(s, 4), rule="fuzzy_address_scan"))
                created += 1
    db.flush()
    return created


def merge_properties(db: Session, org, survivor_id: str, merged_id: str, actor_id: str) -> MergeEvent:
    if survivor_id == merged_id:
        raise ValueError("cannot merge a property into itself")
    s = db.query(Property).filter_by(id=survivor_id, org_id=org.id, status="active").first()
    m = db.query(Property).filter_by(id=merged_id, org_id=org.id, status="active").first()
    if not s or not m:
        raise LookupError("both properties must exist, belong to your organization and be active")
    rec_ids = [r.id for r in db.query(PropertyRecord).filter_by(property_id=m.id)]
    ident_ids = [i.id for i in db.query(PropertyIdentifier).filter_by(property_id=m.id)]
    db.query(PropertyRecord).filter_by(property_id=m.id).update({"property_id": s.id})
    db.query(PropertyIdentifier).filter_by(property_id=m.id).update({"property_id": s.id})
    db.query(GoldenField).filter_by(property_id=m.id).delete()
    for c in db.query(Conflict).filter(Conflict.property_id == m.id, Conflict.status.in_(["open", "needs_approval"])):
        c.status, c.resolution_note = "rejected", "Property merged"
    m.status, m.merged_into = "merged", s.id
    ev = MergeEvent(org_id=org.id, survivor_id=s.id, merged_id=m.id, moved_record_ids=rec_ids, moved_identifier_ids=ident_ids, actor_id=actor_id)
    db.add(ev)
    db.query(MatchCandidate).filter(MatchCandidate.org_id == org.id, MatchCandidate.status == "pending",
                                    MatchCandidate.property_a.in_([s.id, m.id]), MatchCandidate.property_b.in_([s.id, m.id])).update({"status": "merged", "decided_by": actor_id}, synchronize_session=False)
    db.flush()
    detect_for_property(db, org, s.id)
    audit(db, org.id, actor_id, "entity.merged", "property", s.id, details={"merged": m.id, "records_moved": len(rec_ids)})
    return ev


def unmerge(db: Session, org, event_id: str, actor_id: str) -> MergeEvent:
    ev = db.query(MergeEvent).filter_by(id=event_id, org_id=org.id).first()
    if not ev:
        raise LookupError("merge event not found")
    if ev.reversed:
        raise ValueError("merge already reversed")
    m = db.get(Property, ev.merged_id)
    if ev.moved_record_ids:
        db.query(PropertyRecord).filter(PropertyRecord.id.in_(ev.moved_record_ids)).update({"property_id": m.id}, synchronize_session=False)
    if ev.moved_identifier_ids:
        db.query(PropertyIdentifier).filter(PropertyIdentifier.id.in_(ev.moved_identifier_ids)).update({"property_id": m.id}, synchronize_session=False)
    m.status, m.merged_into = "active", None
    ev.reversed, ev.reversed_at, ev.reversed_by = True, utcnow(), actor_id
    db.flush()
    detect_for_property(db, org, ev.survivor_id)
    detect_for_property(db, org, m.id)
    audit(db, org.id, actor_id, "entity.unmerged", "property", ev.survivor_id, details={"restored": m.id, "merge_event": ev.id})
    return ev
