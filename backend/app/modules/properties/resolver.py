"""Entity resolution at ingestion time: identifier match -> exact normalized key -> guarded fuzzy match."""
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import MatchCandidate, Property, PropertyIdentifier
from app.modules.organizations.settings import org_setting
from app.utils.normalize import address_similarity, canonical_address, clean_text, number_tokens, property_key


@dataclass
class ResolverCache:
    by_key: dict = field(default_factory=dict)
    by_ident: dict = field(default_factory=dict)
    by_city: dict = field(default_factory=dict)  # city -> list[(prop_id, canon, nums, display)]
    loaded: bool = False


def load_cache(db: Session, org_id: str) -> ResolverCache:
    c = ResolverCache()
    for p in db.execute(select(Property).where(Property.org_id == org_id, Property.status == "active")).scalars():
        c.by_key[p.normalized_key] = p.id
        canon = canonical_address(p.display_address)
        c.by_city.setdefault(clean_text(p.city), []).append((p.id, canon, number_tokens(canon), p.display_address))
    for i in db.execute(select(PropertyIdentifier).where(PropertyIdentifier.org_id == org_id)).scalars():
        c.by_ident[(i.scheme, i.value)] = i.property_id
    c.loaded = True
    return c


def resolve(db: Session, org, address: str, city: str, identifiers: dict, cache: ResolverCache):
    """Returns (property_id, method, score). Creates a Property when nothing matches (never silently merges ambiguous ones)."""
    auto_t = org_setting(org, "match_auto_threshold")
    review_t = org_setting(org, "match_review_threshold")
    for scheme, val in identifiers.items():
        pid = cache.by_ident.get((scheme, val))
        if pid:
            return pid, "identifier", 1.0
    key = property_key(address, city)
    if key in cache.by_key:
        return cache.by_key[key], "exact", 1.0
    canon, nums = canonical_address(address), number_tokens(canonical_address(address))
    best, best_score = None, 0.0
    for pid, c2, n2, disp in cache.by_city.get(clean_text(city), []):
        if n2 != nums:  # different street number / unit => never the same property
            continue
        s = address_similarity(address, disp)
        if s > best_score:
            best, best_score = pid, s
    if best and best_score >= auto_t:
        cache.by_key[key] = best
        return best, "fuzzy_auto", best_score
    prop = Property(org_id=org.id, display_address=address.strip()[:500], normalized_key=key, city=city.strip()[:120])
    db.add(prop)
    db.flush()
    cache.by_key[key] = prop.id
    cache.by_city.setdefault(clean_text(city), []).append((prop.id, canon, nums, prop.display_address))
    if best and best_score >= review_t:
        a, b = sorted([best, prop.id])
        db.add(MatchCandidate(org_id=org.id, property_a=a, property_b=b, score=round(best_score, 4), rule="fuzzy_address"))
    for scheme, val in identifiers.items():
        db.add(PropertyIdentifier(org_id=org.id, property_id=prop.id, scheme=scheme, value=val))
        cache.by_ident[(scheme, val)] = prop.id
    return prop.id, "new", best_score
