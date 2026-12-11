from sqlalchemy.orm import Session

from app.models import Conflict, DataSource, Property, PropertyRecord
from app.modules.rag import indexer


def reindex_property(db: Session, org_id: str, property_id: str):
    prop = db.get(Property, property_id)
    recs = db.query(PropertyRecord).filter_by(property_id=property_id).all()
    names = {s.id: s.name for s in db.query(DataSource).filter_by(org_id=org_id)}
    indexer.index_records(db, org_id, recs, names, {property_id: prop.display_address})
    for c in db.query(Conflict).filter_by(property_id=property_id):
        indexer.index_conflict(db, org_id, c, prop.display_address)
