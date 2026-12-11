from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.core.permissions import allowed_cities, can_access_city
from app.models import Conflict, DataSource, Document, GoldenField, MergeEvent, Property, PropertyRecord
from app.modules.governance.audit import audit
from app.utils.normalize import clean_text, property_key

router = APIRouter(prefix="/properties", tags=["Properties"])


def scoped(q, p: Principal):
    cities = allowed_cities(p.attributes)
    if cities is not None:
        q = q.where(func.lower(Property.city).in_(cities))
    return q


def get_property_or_404(db: Session, p: Principal, property_id: str) -> Property:
    prop = db.query(Property).filter_by(id=property_id, org_id=p.org_id).filter(Property.status != "deleted").first()
    if not prop or not can_access_city(p.attributes, prop.city):  # ABAC: out-of-scope looks like "not found"
        raise HTTPException(404, "Property not found")
    return prop


def golden_map(db, ids):
    out = {}
    for g in db.query(GoldenField).filter(GoldenField.property_id.in_(ids)):
        out.setdefault(g.property_id, {})[g.field] = g.value
    return out


@router.get("")
def list_properties(q: str | None = None, city: str | None = None, verified: bool | None = None, has_conflict: bool | None = None,
                    status: str = "active", page: int = 1, size: int = 25, sort: str = "address",
                    p: Principal = Depends(require("properties:read")), db: Session = Depends(get_db)):
    query = scoped(select(Property).where(Property.org_id == p.org_id, Property.status == status), p)
    if q:
        query = query.where(Property.display_address.ilike(f"%{q.strip()[:100]}%"))
    if city:
        query = query.where(func.lower(Property.city) == city.lower())
    if verified is not None:
        query = query.where(Property.verified.is_(verified))
    if has_conflict is not None:
        sub = select(Conflict.property_id).where(Conflict.org_id == p.org_id, Conflict.status.in_(["open", "needs_approval"]))
        query = query.where(Property.id.in_(sub) if has_conflict else Property.id.not_in(sub))
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar()
    order = {"address": Property.display_address, "city": Property.city, "newest": Property.created_at.desc()}.get(sort, Property.display_address)
    rows = db.execute(query.order_by(order).limit(min(size, 100)).offset((max(page, 1) - 1) * size)).scalars().all()
    ids = [r.id for r in rows]
    gm = golden_map(db, ids)
    conf = dict(db.execute(select(Conflict.property_id, func.count()).where(Conflict.property_id.in_(ids), Conflict.status.in_(["open", "needs_approval"])).group_by(Conflict.property_id)).all()) if ids else {}
    nrec = dict(db.execute(select(PropertyRecord.property_id, func.count()).where(PropertyRecord.property_id.in_(ids)).group_by(PropertyRecord.property_id)).all()) if ids else {}
    return {"total": total, "page": page, "items": [{"id": r.id, "address": r.display_address, "city": r.city, "verified": r.verified, "golden": gm.get(r.id, {}),
                                                    "open_conflicts": conf.get(r.id, 0), "records": nrec.get(r.id, 0)} for r in rows]}


@router.get("/cities")
def cities(p: Principal = Depends(require("properties:read")), db: Session = Depends(get_db)):
    q = scoped(select(distinct(Property.city)).where(Property.org_id == p.org_id, Property.status == "active"), p)
    return sorted(c for (c,) in db.execute(q) if c)


class PropertyUpdate(BaseModel):
    display_address: str | None = Field(default=None, min_length=5, max_length=500)
    city: str | None = Field(default=None, max_length=120)


@router.get("/{property_id}")
def detail(property_id: str, p: Principal = Depends(require("properties:read")), db: Session = Depends(get_db)):
    prop = get_property_or_404(db, p, property_id)
    sources = {s.id: s.name for s in db.query(DataSource).filter_by(org_id=p.org_id)}
    recs = db.query(PropertyRecord).filter_by(property_id=prop.id).order_by(PropertyRecord.created_at.desc()).all()
    golden = db.query(GoldenField).filter_by(property_id=prop.id).all()
    conflicts = db.query(Conflict).filter_by(property_id=prop.id).order_by(Conflict.created_at.desc()).all()
    docs = db.query(Document).filter_by(property_id=prop.id, org_id=p.org_id).filter(Document.deleted_at.is_(None)).all()
    merges = db.query(MergeEvent).filter((MergeEvent.survivor_id == prop.id) | (MergeEvent.merged_id == prop.id)).all()
    return {"id": prop.id, "address": prop.display_address, "city": prop.city, "verified": prop.verified, "status": prop.status, "created_at": prop.created_at,
            "golden_fields": [{"field": g.field, "value": g.value, "method": g.method, "source": sources.get(g.source_id), "record_id": g.record_id,
                               "confidence": g.confidence, "resolved_by": g.resolved_by, "resolved_at": g.resolved_at} for g in golden],
            "records": [{"id": r.id, "source": sources.get(r.source_id), "rent": float(r.rent) if r.rent is not None else None, "currency": r.currency, "area_sqft": r.area_sqft,
                         "occupancy": r.occupancy, "owner": r.owner, "property_type": r.property_type, "observed_at": r.observed_at, "document_id": r.document_id,
                         "created_at": r.created_at} for r in recs],
            "conflicts": [{"id": c.id, "field": c.field, "severity": c.severity, "status": c.status, "resolved_value": c.resolved_value} for c in conflicts],
            "documents": [{"id": d.id, "name": d.name, "doc_type": d.doc_type} for d in docs],
            "merge_history": [{"id": m.id, "survivor_id": m.survivor_id, "merged_id": m.merged_id, "reversed": m.reversed, "created_at": m.created_at} for m in merges]}


@router.get("/{property_id}/timeline")
def timeline(property_id: str, p: Principal = Depends(require("properties:read")), db: Session = Depends(get_db)):
    """Chronological history of source observations for a property (rent/area/occupancy changes over time)."""
    prop = get_property_or_404(db, p, property_id)
    sources = {s.id: s.name for s in db.query(DataSource).filter_by(org_id=p.org_id)}
    recs = db.query(PropertyRecord).filter_by(property_id=prop.id).all()
    recs.sort(key=lambda r: r.observed_at or r.created_at)
    return [{"at": (r.observed_at or r.created_at), "source": sources.get(r.source_id), "rent": float(r.rent) if r.rent is not None else None, "currency": r.currency,
             "area_sqft": r.area_sqft, "occupancy": r.occupancy, "owner": r.owner} for r in recs]


@router.patch("/{property_id}")
def update_property(property_id: str, body: PropertyUpdate, p: Principal = Depends(require("properties:write")), db: Session = Depends(get_db)):
    prop = get_property_or_404(db, p, property_id)
    before = {"address": prop.display_address, "city": prop.city}
    if body.display_address:
        prop.display_address = body.display_address.strip()
    if body.city is not None:
        prop.city = body.city.strip()
    prop.normalized_key = property_key(prop.display_address, prop.city)
    audit(db, p.org_id, p.user_id, "property.updated", "property", prop.id, details={"before": before, "after": body.model_dump(exclude_none=True)})
    db.commit()
    return {"ok": True}
