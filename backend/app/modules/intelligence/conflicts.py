"""Conflict detection, explainable recommendations and golden-record (provenance) management.

Policy: the system NEVER auto-resolves a real disagreement. It computes an advisory recommendation with a score and
explanation; a human decision (and, for high severity, a second approver) is what creates the trusted value."""
import hashlib
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import Conflict, ConflictEvent, DataSource, GoldenField, Property, PropertyRecord
from app.modules.governance.audit import audit
from app.modules.organizations.settings import org_setting
from app.utils.normalize import normalize_owner, to_base_currency
from rapidfuzz import fuzz
from decimal import Decimal

log = get_logger("ai_workflow")
FIELDS = ["rent", "area_sqft", "occupancy", "owner", "property_type"]
FIELD_LABEL = {"rent": "Monthly rent", "area_sqft": "Area (sq ft)", "occupancy": "Occupancy", "owner": "Owner", "property_type": "Property type"}
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def field_value(rec: PropertyRecord, field: str):
    v = getattr(rec, field)
    if v is None or v == "":
        return None
    if field == "rent":
        return float(to_base_currency(Decimal(str(v)), rec.currency or "INR"))
    return v


def display(rec, field):
    v = getattr(rec, field)
    if field == "rent":
        return f"{rec.currency} {float(v):,.0f}"
    if field == "area_sqft":
        return f"{float(v):,.0f} sq ft"
    return str(v)


def equivalent(field, a, b) -> bool:
    if field == "rent":
        return abs(a - b) < 0.005
    if field == "area_sqft":
        return abs(a - b) <= 0.005 * max(a, b)  # 0.5% measurement tolerance
    if field == "owner":
        na, nb = normalize_owner(a), normalize_owner(b)
        return na == nb or fuzz.token_sort_ratio(na, nb) >= 94
    return str(a).strip().lower() == str(b).strip().lower()


def severity_for(field, values) -> str:
    if field in ("rent", "area_sqft"):
        lo, hi = min(values), max(values)
        rel = (hi - lo) / lo if lo else 1
        if field == "rent":
            return "critical" if rel >= 0.25 else "high" if rel >= 0.05 else "medium"
        return "high" if rel >= 0.10 else "medium"
    return {"occupancy": "high", "owner": "medium", "property_type": "low"}[field]


def _latest_per_source(records):
    best = {}
    for r in records:
        key = r.source_id or "none"
        ts = r.observed_at or r.created_at
        if key not in best or ts > (best[key].observed_at or best[key].created_at):
            best[key] = r
    return list(best.values())


def _candidate(rec, field, src: DataSource | None, now):
    auth = (src.field_priority or {}).get(field, src.authority_rank) if src else 30
    ev = src.evidence_quality if src else 0.3
    if rec.document_id:
        ev = max(ev, 0.95)
    rel = src.reliability if src else 0.5
    ts = rec.observed_at or rec.effective_date or rec.created_at
    age = max((now - ts).days, 0)
    recency = max(0.0, 1.0 - age / 365)
    score = 0.40 * auth / 100 + 0.30 * ev + 0.15 * recency + 0.15 * rel
    return {"record_id": rec.id, "source_id": rec.source_id, "source_name": src.name if src else "unknown", "value": field_value(rec, field),
            "display": display(rec, field), "observed_at": ts.isoformat() if ts else None, "authority": auth, "evidence_quality": round(ev, 2),
            "reliability": rel, "recency": round(recency, 2), "age_days": age, "document_id": rec.document_id, "document_page": rec.document_page,
            "score": round(score, 4)}


def _recommend(cands, field):
    ranked = sorted(cands, key=lambda c: c["score"], reverse=True)
    top, second = ranked[0], ranked[1]
    margin = round(top["score"] - second["score"], 4)
    why = [f"highest weighted trust score {top['score']:.2f} vs {second['score']:.2f}", f"supported by {', '.join(top.get('supporting_sources', [top['source_name']]))}",
           f"source authority {top['authority']}/100", f"evidence quality {top['evidence_quality']}", f"observed {top['age_days']} days ago"]
    return {"suggested_record_id": top["record_id"], "suggested_value": top["display"], "suggested_source": top["source_name"],
            "margin": margin, "confidence": "high" if margin >= 0.15 else "low",
            "explanation": f"Suggest '{top['display']}' from {top['source_name']}: " + "; ".join(why) +
                           (". Margin is small, so a careful manual review is recommended." if margin < 0.15 else "."),
            "auto_resolve_allowed": False, "requires_human_decision": True}


def _set_golden(db, org_id, prop_id, field, rec, method, confidence, conflict_id=None, user_id=None):
    g = db.execute(select(GoldenField).where(GoldenField.property_id == prop_id, GoldenField.field == field)).scalar_one_or_none()
    val = display(rec, field) if field in ("rent", "area_sqft") else str(getattr(rec, field))
    if not g:
        g = GoldenField(org_id=org_id, property_id=prop_id, field=field, value=val)
        db.add(g)
    g.value, g.record_id, g.source_id, g.method, g.confidence = val, rec.id, rec.source_id, method, round(confidence, 3)
    g.conflict_id, g.resolved_by = conflict_id, user_id
    g.resolved_at = utcnow() if method == "manual_resolution" else None
    return g


def detect_for_property(db: Session, org, property_id: str, created_by=None) -> dict:
    """Recompute conflicts + golden fields for one property. Returns summary counters."""
    now = utcnow()
    prop = db.get(Property, property_id)
    records = db.execute(select(PropertyRecord).where(PropertyRecord.property_id == property_id)).scalars().all()
    sources = {s.id: s for s in db.execute(select(DataSource).where(DataSource.org_id == org.id)).scalars()}
    summary = {"conflicts_opened": 0, "conflicts_updated": 0, "golden_set": 0, "closed": 0}
    for field in FIELDS:
        latest = [r for r in _latest_per_source(records) if field_value(r, field) is not None]
        existing = db.execute(select(Conflict).where(Conflict.property_id == property_id, Conflict.field == field).order_by(Conflict.created_at.desc())).scalars().all()
        open_c = next((c for c in existing if c.status in ("open", "needs_approval")), None)
        if not latest:
            if open_c:
                open_c.status, open_c.resolution_note, open_c.resolved_at = "resolved", "Auto-closed: no remaining data for this field", now
                summary["closed"] += 1
            db.query(GoldenField).filter_by(property_id=property_id, field=field).delete()
            continue
        groups = []  # list[list[record]] equivalent values
        for r in latest:
            v = field_value(r, field)
            for g in groups:
                if equivalent(field, field_value(g[0], field), v):
                    g.append(r)
                    break
            else:
                groups.append([r])
        if len(groups) == 1:  # agreement (or single source)
            best = max(groups[0], key=lambda r: (sources.get(r.source_id).authority_rank if sources.get(r.source_id) else 0))
            n = len({r.source_id for r in groups[0]})
            keep = next((c for c in existing if c.status == "resolved" and c.resolved_by and c.resolved_value), None)
            manual = db.execute(select(GoldenField).where(GoldenField.property_id == property_id, GoldenField.field == field, GoldenField.method == "manual_resolution")).scalar_one_or_none()
            if manual and open_c is None and keep:
                continue  # keep the human decision
            _set_golden(db, org.id, property_id, field, best, "source_agreement" if n > 1 else "single_source", min(1.0, 0.55 + 0.12 * n))
            summary["golden_set"] += 1
            if open_c:
                open_c.status, open_c.resolution_note, open_c.resolved_at = "resolved", "Auto-closed: sources now agree", now
                db.add(ConflictEvent(org_id=org.id, conflict_id=open_c.id, action="auto_closed", from_status="open", to_status="resolved", note="Sources now agree"))
                summary["closed"] += 1
            continue
        # genuine disagreement: one candidate per distinct value; the representative record is the best-scored supporter
        cands = []
        for g in groups:
            scored = [_candidate(r, field, sources.get(r.source_id), now) for r in g]
            best = max(scored, key=lambda c: c["score"])
            names = sorted({c["source_name"] for c in scored})
            best["supporting_sources"] = names
            best["support_count"] = len({c["source_id"] for c in scored})
            best["score"] = round(min(1.0, best["score"] + min(0.15, 0.05 * (best["support_count"] - 1))), 4)  # corroboration bonus
            cands.append(best)
        vals = [c["value"] for c in cands]
        fp = hashlib.sha256("|".join(sorted(f"{c['value']}" for c in cands)).encode()).hexdigest()  # the SET of disputed values
        sev = severity_for(field, vals)
        rec = _recommend(cands, field)
        same_resolved = next((c for c in existing if c.status == "resolved" and c.fingerprint == fp and c.resolved_by), None)
        if same_resolved:  # this exact disagreement was already decided by a human: restore the decision
            chosen = db.get(PropertyRecord, same_resolved.resolved_record_id) if same_resolved.resolved_record_id else None
            have = db.execute(select(GoldenField).where(GoldenField.property_id == property_id, GoldenField.field == field)).scalar_one_or_none()
            if chosen and not have:
                _set_golden(db, org.id, property_id, field, chosen, "manual_resolution", 1.0, same_resolved.id, same_resolved.resolved_by)
            continue
        if open_c:
            # keep the open conflict's evidence current (new corroborating sources, newer observations) without re-opening anything
            if open_c.fingerprint != fp:
                summary["conflicts_updated"] += 1
            open_c.candidates, open_c.recommendation, open_c.fingerprint, open_c.severity = cands, rec, fp, sev
            continue
        db.query(GoldenField).filter_by(property_id=property_id, field=field).delete()  # value is disputed again
        sla = org_setting(org, "sla_hours")[sev]
        c = Conflict(org_id=org.id, property_id=property_id, field=field, severity=sev, status="open", candidates=cands, recommendation=rec,
                     fingerprint=fp, due_at=now + timedelta(hours=sla))
        db.add(c)
        db.flush()
        db.add(ConflictEvent(org_id=org.id, conflict_id=c.id, action="opened", to_status="open", note=f"{len(cands)} disagreeing sources"))
        summary["conflicts_opened"] += 1
    db.flush()
    has_open = db.query(Conflict).filter(Conflict.property_id == property_id, Conflict.status.in_(["open", "needs_approval"])).count() > 0
    golden = {g.field for g in db.query(GoldenField).filter_by(property_id=property_id)}
    prop.verified = (not has_open) and {"rent", "area_sqft"} <= golden
    return summary


def resolve_conflict(db: Session, org, conflict: Conflict, actor_id: str, record_id: str, note: str, via_approval: bool = False):
    cand = next((c for c in conflict.candidates if c["record_id"] == record_id), None)
    if not cand:
        raise ValueError("record_id is not one of this conflict's candidates")
    rec = db.get(PropertyRecord, record_id)
    prev = conflict.status
    conflict.status, conflict.resolved_value, conflict.resolved_record_id = "resolved", cand["display"], record_id
    conflict.resolution_note, conflict.resolved_by, conflict.resolved_at = note, actor_id, utcnow()
    _set_golden(db, org.id, conflict.property_id, conflict.field, rec, "manual_resolution", 1.0, conflict.id, actor_id)
    db.add(ConflictEvent(org_id=org.id, conflict_id=conflict.id, actor_id=actor_id, action="resolved", from_status=prev, to_status="resolved",
                         note=note + (" (approved)" if via_approval else "")))
    audit(db, org.id, actor_id, "conflict.resolved", "conflict", conflict.id,
          details={"field": conflict.field, "value": cand["display"], "source": cand["source_name"], "approved": via_approval})
    db.flush()
    prop = db.get(Property, conflict.property_id)
    has_open = db.query(Conflict).filter(Conflict.property_id == prop.id, Conflict.status.in_(["open", "needs_approval"])).count() > 0
    golden = {g.field for g in db.query(GoldenField).filter_by(property_id=prop.id)}
    prop.verified = (not has_open) and {"rent", "area_sqft"} <= golden
