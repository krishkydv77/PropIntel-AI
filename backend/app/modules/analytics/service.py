"""Portfolio analytics + report builders (all computed from trusted golden values and provenance, scoped by tenant and ABAC)."""
import re
import statistics
from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import allowed_cities
from app.core.security import utcnow
from app.models import (ApprovalRequest, Conflict, DataSource, Document, GoldenField, ImportJob, Property, PropertyRecord, ReviewTask, UsageCounter)
from app.modules.intelligence import quality


def _num(v: str | None):
    if not v:
        return None
    m = re.search(r"([0-9][0-9,]*\.?[0-9]*)", v)
    return float(m.group(1).replace(",", "")) if m else None


def _props(db, org_id, attributes):
    q = select(Property).where(Property.org_id == org_id, Property.status == "active")
    cities = allowed_cities(attributes)
    if cities is not None:
        q = q.where(func.lower(Property.city).in_(cities))
    return db.execute(q).scalars().all()


def portfolio(db: Session, org_id: str, attributes=None) -> dict:
    props = _props(db, org_id, attributes)
    ids = [p.id for p in props]
    golden = {}
    for g in db.query(GoldenField).filter(GoldenField.property_id.in_(ids)) if ids else []:
        golden.setdefault(g.property_id, {})[g.field] = g.value
    types = {}
    for r in db.query(PropertyRecord.property_id, PropertyRecord.property_type).filter(PropertyRecord.property_id.in_(ids), PropertyRecord.property_type.is_not(None)) if ids else []:
        types.setdefault(r[0], r[1])
    by_city, unresolved = {}, 0
    for p in props:
        g = golden.get(p.id, {})
        rent, area, occ = _num(g.get("rent")), _num(g.get("area_sqft")), g.get("occupancy")
        if rent is None:
            unresolved += 1
        by_city.setdefault(p.city or "Unknown", []).append({"rent": rent, "area": area, "occ": occ, "type": types.get(p.id)})
    rows = []
    for city, items in sorted(by_city.items()):
        rents = [i["rent"] for i in items if i["rent"] is not None]
        psf = [i["rent"] / i["area"] for i in items if i["rent"] and i["area"]]
        occ_known = [i for i in items if i["occ"]]
        rows.append({"city": city, "properties": len(items), "with_trusted_rent": len(rents), "avg_rent": round(statistics.mean(rents), 2) if rents else None,
                     "median_rent": round(statistics.median(rents), 2) if rents else None, "min_rent": min(rents) if rents else None, "max_rent": max(rents) if rents else None,
                     "total_monthly_rent": round(sum(rents), 2), "avg_rent_per_sqft": round(statistics.mean(psf), 2) if psf else None,
                     "occupancy_rate": round(sum(1 for i in occ_known if i["occ"].lower() == "occupied") / len(occ_known), 3) if occ_known else None})
    by_type = Counter(types.get(p.id) or "unknown" for p in props)
    return {"properties": len(props), "unresolved_rent": unresolved, "cities": rows, "by_type": dict(by_type),
            "total_monthly_rent": round(sum(r["total_monthly_rent"] for r in rows), 2)}


def rent_distribution(db: Session, org_id: str, attributes=None, buckets=6) -> list[dict]:
    props = _props(db, org_id, attributes)
    ids = [p.id for p in props]
    rents = [_num(g.value) for g in db.query(GoldenField).filter(GoldenField.property_id.in_(ids), GoldenField.field == "rent")] if ids else []
    rents = [r for r in rents if r]
    if not rents:
        return []
    lo, hi = min(rents), max(rents)
    step = (hi - lo) / buckets or 1
    out = [{"from": round(lo + i * step), "to": round(lo + (i + 1) * step), "count": 0} for i in range(buckets)]
    for r in rents:
        out[min(int((r - lo) / step), buckets - 1)]["count"] += 1
    return out


def overview(db: Session, org, attributes=None) -> dict:
    org_id = org.id
    q = quality.compute(db, org)
    sev = dict(db.execute(select(Conflict.severity, func.count()).where(Conflict.org_id == org_id, Conflict.status.in_(["open", "needs_approval"])).group_by(Conflict.severity)).all())
    resolved = db.execute(select(Conflict).where(Conflict.org_id == org_id, Conflict.status == "resolved", Conflict.resolved_at.is_not(None))).scalars().all()
    hours = [(c.resolved_at - c.created_at).total_seconds() / 3600 for c in resolved if c.resolved_at]
    total_c = db.execute(select(func.count()).select_from(Conflict).where(Conflict.org_id == org_id)).scalar()
    since = utcnow() - timedelta(days=30)
    return {"quality": {k: q[k] for k in ("properties", "records", "verified_properties", "quality_score", "completeness", "freshness", "consistency", "validity", "pending_duplicates", "stale_properties")},
            "open_conflicts": sum(sev.values()), "open_by_severity": {s: sev.get(s, 0) for s in ("critical", "high", "medium", "low")},
            "resolution_rate": round(len(resolved) / total_c, 3) if total_c else None, "avg_resolution_hours": round(statistics.mean(hours), 2) if hours else None,
            "pending_approvals": db.execute(select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.org_id == org_id, ApprovalRequest.status == "pending")).scalar(),
            "imports_30d": db.execute(select(func.count()).select_from(ImportJob).where(ImportJob.org_id == org_id, ImportJob.created_at >= since)).scalar(),
            "documents": db.execute(select(func.count()).select_from(Document).where(Document.org_id == org_id, Document.deleted_at.is_(None))).scalar(),
            "anomalies": len(q["anomalies"]),
            "pending_tasks": db.execute(select(func.count()).select_from(ReviewTask).where(ReviewTask.org_id == org_id, ReviewTask.status.in_(["open", "in_progress"]))).scalar(),
            "import_success_rate": _import_success(db, org_id)}


def _import_success(db, org_id):
    done = dict(db.execute(select(ImportJob.status, func.count()).where(ImportJob.org_id == org_id, ImportJob.status.in_(["completed", "completed_with_errors", "failed"])).group_by(ImportJob.status)).all())
    total = sum(done.values())
    return round((done.get("completed", 0) + done.get("completed_with_errors", 0)) / total, 3) if total else None


def source_comparison(db: Session, org_id: str) -> list[dict]:
    """Per-source averages from raw observations, so analysts can see which source reports systematically higher/lower."""
    out = []
    for s in db.query(DataSource).filter_by(org_id=org_id):
        recs = db.query(PropertyRecord).filter_by(org_id=org_id, source_id=s.id).all()
        rents = [float(r.rent) for r in recs if r.rent is not None and r.currency == "INR"]
        psf = [float(r.rent) / r.area_sqft for r in recs if r.rent and r.area_sqft and r.currency == "INR"]
        confs = sum(1 for c in db.query(Conflict).filter_by(org_id=org_id) if any(x["source_id"] == s.id for x in c.candidates))
        out.append({"source": s.name, "kind": s.kind, "records": len(recs), "avg_rent": round(statistics.mean(rents), 2) if rents else None,
                    "avg_rent_per_sqft": round(statistics.mean(psf), 2) if psf else None, "conflicts": confs, "authority": s.authority_rank})
    return out


def conflict_trends(db: Session, org_id: str, days=30) -> list[dict]:
    since = utcnow() - timedelta(days=days)
    created = Counter(c.created_at.date().isoformat() for c in db.query(Conflict).filter(Conflict.org_id == org_id, Conflict.created_at >= since))
    resolved = Counter(c.resolved_at.date().isoformat() for c in db.query(Conflict).filter(Conflict.org_id == org_id, Conflict.resolved_at >= since))
    out = []
    for i in range(days, -1, -1):
        d = (utcnow() - timedelta(days=i)).date().isoformat()
        out.append({"date": d, "opened": created.get(d, 0), "resolved": resolved.get(d, 0)})
    return out


# ------------------------------------------------------------------ reports
REPORT_KINDS = {"property_quality": "Property data quality", "conflict_analysis": "Conflict analysis", "source_reliability": "Source reliability",
                "data_freshness": "Data freshness", "portfolio_overview": "Portfolio overview", "monthly_intelligence": "Monthly intelligence summary"}


def build_report(db: Session, org, kind: str, attributes=None) -> dict:
    now = utcnow()
    if kind == "property_quality":
        props = _props(db, org.id, attributes)
        open_c = dict(db.execute(select(Conflict.property_id, func.count()).where(Conflict.org_id == org.id, Conflict.status.in_(["open", "needs_approval"])).group_by(Conflict.property_id)).all())
        gcount = dict(db.execute(select(GoldenField.property_id, func.count()).where(GoldenField.org_id == org.id).group_by(GoldenField.property_id)).all())
        rows = [[p.display_address, p.city, "yes" if p.verified else "no", f"{gcount.get(p.id, 0)}/5", open_c.get(p.id, 0)] for p in props]
        return {"title": REPORT_KINDS[kind], "summary": {"properties": len(props), "verified": sum(1 for p in props if p.verified)}, "columns": ["Address", "City", "Verified", "Trusted fields", "Open conflicts"], "rows": rows}
    if kind == "conflict_analysis":
        cs = db.execute(select(Conflict, Property).join(Property, Property.id == Conflict.property_id).where(Conflict.org_id == org.id)).all()
        allowed = allowed_cities(attributes)
        rows = [[pr.display_address, c.field, c.severity, c.status, (now - c.created_at).days, ", ".join(sorted({x["source_name"] for x in c.candidates}))]
                for c, pr in cs if allowed is None or (pr.city or "").lower() in allowed]
        return {"title": REPORT_KINDS[kind], "summary": {"total": len(rows), "open": sum(1 for r in rows if r[3] in ("open", "needs_approval"))}, "columns": ["Property", "Field", "Severity", "Status", "Age (days)", "Sources"], "rows": rows}
    if kind == "source_reliability":
        sr = quality.source_reliability(db, org)
        return {"title": REPORT_KINDS[kind], "summary": {"sources": len(sr)}, "columns": ["Source", "Kind", "Records", "Configured", "Observed agreement", "Effective", "Conflicts"],
                "rows": [[s["name"], s["kind"], s["records"], s["configured_reliability"], s["observed_agreement"], s["effective_reliability"], s["conflicts_involved"]] for s in sr]}
    if kind == "data_freshness":
        props = _props(db, org.id, attributes)
        last = dict(db.execute(select(PropertyRecord.property_id, func.max(PropertyRecord.observed_at)).where(PropertyRecord.org_id == org.id).group_by(PropertyRecord.property_id)).all())
        fd = org.settings.get("freshness_days", 90) if org.settings else 90
        rows = []
        for p in props:
            ts = last.get(p.id)
            age = (now - ts).days if ts else None
            rows.append([p.display_address, p.city, ts.date().isoformat() if ts else "-", age if age is not None else "-", "STALE" if age is None or age > fd else "fresh"])
        return {"title": REPORT_KINDS[kind], "summary": {"stale": sum(1 for r in rows if r[4] == "STALE"), "freshness_days": fd}, "columns": ["Property", "City", "Last observed", "Age (days)", "Status"], "rows": rows}
    if kind == "portfolio_overview":
        pf = portfolio(db, org.id, attributes)
        return {"title": REPORT_KINDS[kind], "summary": {"properties": pf["properties"], "total_monthly_rent": pf["total_monthly_rent"], "unresolved_rent": pf["unresolved_rent"]},
                "columns": ["City", "Properties", "With trusted rent", "Avg rent", "Median rent", "Total monthly rent", "Avg rent/sqft", "Occupancy rate"],
                "rows": [[c["city"], c["properties"], c["with_trusted_rent"], c["avg_rent"], c["median_rent"], c["total_monthly_rent"], c["avg_rent_per_sqft"], c["occupancy_rate"]] for c in pf["cities"]]}
    if kind == "monthly_intelligence":
        ov = overview(db, org, attributes)
        used = {m: v for m, v in db.execute(select(UsageCounter.metric, UsageCounter.value).where(UsageCounter.org_id == org.id, UsageCounter.period == now.strftime("%Y-%m")))}
        rows = [["Quality score", ov["quality"]["quality_score"]], ["Properties", ov["quality"]["properties"]], ["Verified properties", ov["quality"]["verified_properties"]],
                ["Open conflicts", ov["open_conflicts"]], ["Resolution rate", ov["resolution_rate"]], ["Avg resolution hours", ov["avg_resolution_hours"]],
                ["Imports (30d)", ov["imports_30d"]], ["Documents", ov["documents"]], ["AI tokens this month", used.get("ai_tokens", 0)], ["Pending approvals", ov["pending_approvals"]]]
        return {"title": REPORT_KINDS[kind], "summary": {"generated": now.date().isoformat()}, "columns": ["Metric", "Value"], "rows": rows}
    raise KeyError(kind)


def csv_safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") and not re.fullmatch(r"-?\d+(\.\d+)?", s) else s


def to_csv(report: dict) -> bytes:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([report["title"]])
    w.writerow(report["columns"])
    for r in report["rows"]:
        w.writerow([csv_safe(x) for x in r])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(report: dict) -> bytes:
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = report["title"][:30]
    ws.append(report["columns"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in report["rows"]:
        ws.append([csv_safe(x) if isinstance(x, str) else x for x in r])
    for i, col in enumerate(ws.columns):
        ws.column_dimensions[col[0].column_letter].width = min(48, max(12, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(report: dict) -> bytes:
    import io
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), title=report["title"])
    st = getSampleStyleSheet()
    els = [Paragraph(report["title"], st["Title"]), Paragraph(", ".join(f"{k}: {v}" for k, v in report["summary"].items()), st["Normal"]), Spacer(1, 12)]
    data = [report["columns"]] + [[Paragraph(str(x if x is not None else "-"), st["BodyText"]) for x in r] for r in report["rows"][:500]]
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b2a3a")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                           ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    els.append(t)
    doc.build(els)
    return buf.getvalue()
