"""Data quality: completeness, freshness, consistency, validity rules, anomalies, source reliability, snapshots."""
import statistics
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import utcnow
from app.models import Conflict, DataSource, GoldenField, MatchCandidate, Property, PropertyRecord, QualityRule, QualitySnapshot
from app.modules.intelligence.conflicts import field_value
from app.modules.organizations.settings import org_setting

REQUIRED = ["rent", "area_sqft", "owner", "occupancy", "property_type"]
DEFAULT_RULES = [("rent_positive", "rent", "range", {"min": 1, "max": 1e9}, "high"), ("area_range", "area_sqft", "range", {"min": 20, "max": 5_000_000}, "medium")]


def evaluate_rule(rule_type, params, value) -> bool:
    """True when the value PASSES."""
    if rule_type == "required":
        return value not in (None, "")
    if value in (None, ""):
        return True  # absent values are the job of 'required'
    if rule_type == "range":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return False
        return params.get("min", float("-inf")) <= v <= params.get("max", float("inf"))
    if rule_type == "enum":
        return str(value).lower() in [str(x).lower() for x in params.get("values", [])]
    if rule_type == "regex":
        import re
        return re.fullmatch(params.get("pattern", ".*"), str(value)) is not None
    return True


def anomalies(records, min_group=5, z=3.5):
    """Robust (MAD-based modified z-score) outliers of rent per sq ft within city+type groups."""
    groups = {}
    for r in records:
        if r.rent and r.area_sqft and float(r.area_sqft) > 0:
            groups.setdefault((r.city.lower(), (r.property_type or "").lower()), []).append((r, float(field_value(r, "rent")) / float(r.area_sqft)))
    out = []
    for (city, typ), items in groups.items():
        if len(items) < min_group:
            continue
        vals = [v for _, v in items]
        med = statistics.median(vals)
        mad = statistics.median([abs(v - med) for v in vals]) or 1e-9
        for r, v in items:
            mz = 0.6745 * (v - med) / mad
            if abs(mz) > z:
                out.append({"record_id": r.id, "property_id": r.property_id, "city": city, "type": typ, "rent_per_sqft": round(v, 2),
                            "group_median": round(med, 2), "modified_z": round(mz, 1)})
    return out


def compute(db: Session, org) -> dict:
    now = utcnow()
    fresh_days = org_setting(org, "freshness_days")
    records = db.execute(select(PropertyRecord).where(PropertyRecord.org_id == org.id)).scalars().all()
    props = db.execute(select(Property).where(Property.org_id == org.id, Property.status == "active")).scalars().all()
    n_rec, n_prop = len(records), len(props)
    filled = sum(1 for r in records for f in REQUIRED if getattr(r, f) not in (None, ""))
    completeness = filled / (n_rec * len(REQUIRED)) if n_rec else 0.0
    latest = {}
    for r in records:
        ts = r.observed_at or r.created_at
        if r.property_id not in latest or ts > latest[r.property_id]:
            latest[r.property_id] = ts
    stale = [pid for pid, ts in latest.items() if (now - ts) > timedelta(days=fresh_days)]
    freshness = 1 - (len(stale) / len(latest)) if latest else 0.0
    open_conf = db.execute(select(func.count()).select_from(Conflict).where(Conflict.org_id == org.id, Conflict.status.in_(["open", "needs_approval"]))).scalar()
    conf_props = db.execute(select(func.count(func.distinct(Conflict.property_id))).where(Conflict.org_id == org.id, Conflict.status.in_(["open", "needs_approval"]))).scalar()
    consistency = 1 - (conf_props / n_prop) if n_prop else 0.0
    rules = [(r.name, r.field, r.rule_type, r.params, r.severity) for r in db.query(QualityRule).filter_by(org_id=org.id, active=True)] or DEFAULT_RULES
    violations = []
    for r in records:
        for name, field, rtype, params, sev in rules:
            val = getattr(r, field, None)
            if not evaluate_rule(rtype, params, val):
                violations.append({"rule": name, "field": field, "severity": sev, "record_id": r.id, "value": str(val)})
    validity = 1 - (len({v["record_id"] for v in violations}) / n_rec) if n_rec else 0.0
    dup = db.execute(select(func.count()).select_from(MatchCandidate).where(MatchCandidate.org_id == org.id, MatchCandidate.status == "pending")).scalar()
    verified = sum(1 for p in props if p.verified)
    score = round(100 * (0.3 * completeness + 0.2 * freshness + 0.3 * consistency + 0.2 * validity), 1) if n_rec else 0.0
    return {"properties": n_prop, "records": n_rec, "verified_properties": verified, "open_conflicts": open_conf, "pending_duplicates": dup,
            "completeness": round(completeness, 4), "freshness": round(freshness, 4), "consistency": round(consistency, 4), "validity": round(validity, 4),
            "stale_properties": len(stale), "rule_violations": len(violations), "violation_samples": violations[:25],
            "anomalies": anomalies(records), "quality_score": score, "computed_at": now.isoformat()}


def snapshot(db: Session, org) -> QualitySnapshot:
    m = compute(db, org)
    s = QualitySnapshot(org_id=org.id, metrics={k: v for k, v in m.items() if k not in ("violation_samples", "anomalies")} | {"anomaly_count": len(m["anomalies"])})
    db.add(s)
    db.flush()
    return s


def source_reliability(db: Session, org) -> list[dict]:
    """Observed reliability = share of this source's records that agree with trusted (golden) values; blended with the prior."""
    sources = db.query(DataSource).filter_by(org_id=org.id).all()
    golden = {(g.property_id, g.field): g for g in db.query(GoldenField).filter_by(org_id=org.id)}
    out = []
    for s in sources:
        recs = db.query(PropertyRecord).filter_by(org_id=org.id, source_id=s.id).all()
        checks = agree = 0
        for r in recs:
            for f in ("rent", "area_sqft", "owner", "occupancy"):
                g = golden.get((r.property_id, f))
                if g and getattr(r, f) is not None:
                    checks += 1
                    agree += 1 if g.source_id == s.id or g.value.lower().replace(",", "") in (str(getattr(r, f)).lower(), ) or _same(f, g, r) else 0
        conf = db.query(Conflict).filter(Conflict.org_id == org.id).all()
        involved = sum(1 for c in conf if any(cd["source_id"] == s.id for cd in c.candidates))
        observed = agree / checks if checks else None
        blended = round(0.5 * s.reliability + 0.5 * observed, 3) if observed is not None else s.reliability
        out.append({"source_id": s.id, "name": s.name, "kind": s.kind, "records": len(recs), "configured_reliability": s.reliability,
                    "observed_agreement": None if observed is None else round(observed, 3), "effective_reliability": blended, "conflicts_involved": involved})
    return out


def _same(field, g, r) -> bool:
    try:
        if field in ("rent", "area_sqft"):
            gv = float(g.value.replace(",", "").split()[-2] if field == "area_sqft" else g.value.replace(",", "").split()[-1])
            rv = float(getattr(r, field))
            return abs(gv - rv) <= 0.005 * max(gv, rv)
    except (ValueError, IndexError):
        return False
    return str(getattr(r, field)).lower() == g.value.lower()
