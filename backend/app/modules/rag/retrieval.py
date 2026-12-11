"""Hybrid retrieval: semantic vector search (Chroma/FAISS) + keyword search (MySQL FULLTEXT, BM25 fallback), Reciprocal Rank Fusion,
metadata filters, tenant + ABAC isolation, lexical reranking, freshness / verification aware evidence scoring."""
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import allowed_cities
from app.core.security import utcnow
from app.models import Chunk, Property
from app.modules.rag.embeddings import _SYN, get_embedder
from app.modules.rag.vectorstore import get_vector_store

_TOK = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "is", "are", "what", "which", "who", "for", "in", "on", "to", "and", "or", "does", "do", "how", "much", "this", "that", "with", "at", "by", "me", "my", "tell", "about"}
VERIFICATION_WEIGHT = {"verified": 1.0, "source_reported": 0.8, "unverified": 0.6, "system_detected": 0.85, "ocr_unverified": 0.4}


def _norm(t: str) -> str:
    t = _SYN.get(t, t)
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    return _SYN.get(t, t)


def tokens(s: str) -> list[str]:
    return [_norm(t) for t in _TOK.findall(s.lower()) if t not in _STOP]


@dataclass
class Hit:
    chunk: Chunk
    sem_rank: int | None = None
    kw_rank: int | None = None
    rrf: float = 0.0
    rerank: float = 0.0
    evidence: float = 0.0
    stale: bool = False
    age_days: int | None = None
    reasons: list = field(default_factory=list)


def _filters_to_where(filters: dict) -> dict:
    return {k: v for k, v in (filters or {}).items() if v and k in ("kind", "property_id", "document_id", "doc_type", "city")}


def _chunk_query(org_id, filters):
    q = select(Chunk).where(Chunk.org_id == org_id)
    for k in ("kind", "property_id", "document_id"):
        if filters.get(k):
            q = q.where(getattr(Chunk, k) == filters[k])
    return q


def bm25_search(db: Session, org_id: str, query: str, k: int, filters: dict, restrict_ids: set | None = None) -> list[tuple[str, float]]:
    qt = tokens(query)
    if not qt:
        return []
    chunks = db.execute(_chunk_query(org_id, filters).limit(20000)).scalars().all()
    if filters.get("doc_type"):
        chunks = [c for c in chunks if c.meta.get("doc_type") == filters["doc_type"]]
    docs = [(c.id, tokens(c.title + " " + c.text)) for c in chunks]
    if not docs:
        return []
    n, avgdl = len(docs), sum(len(t) for _, t in docs) / len(docs)
    df = Counter(t for _, toks in docs for t in set(toks))
    scores = []
    for cid, toks in docs:
        tf = Counter(toks)
        s = 0.0
        for t in qt:
            if tf[t]:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * len(toks) / (avgdl or 1)))
        if s > 0:
            scores.append((cid, s))
    scores.sort(key=lambda x: x[1], reverse=True)
    return scores[:k]


def keyword_search(db: Session, org_id: str, query: str, k: int, filters: dict) -> list[tuple[str, float]]:
    if db.bind.dialect.name == "mysql" and not filters.get("doc_type"):
        terms = " ".join(tokens(query))
        if terms:
            sql = "SELECT id, MATCH(text) AGAINST (:q IN NATURAL LANGUAGE MODE) AS s FROM chunks WHERE org_id=:o AND MATCH(text) AGAINST (:q IN NATURAL LANGUAGE MODE)"
            params = {"q": terms, "o": org_id, "k": k}
            for f in ("kind", "property_id", "document_id"):
                if filters.get(f):
                    sql += f" AND {f}=:{f}"
                    params[f] = filters[f]
            rows = db.execute(text(sql + " ORDER BY s DESC LIMIT :k"), params).all()
            if rows:
                return [(r[0], float(r[1])) for r in rows]
    return bm25_search(db, org_id, query, k, filters)


def semantic_search(org_id: str, query: str, k: int, filters: dict) -> list[tuple[str, float]]:
    vec = get_embedder().embed([query])[0]
    return get_vector_store().query(org_id, vec, k, _filters_to_where(filters) or None)


def lexical_rerank(query: str, chunk: Chunk) -> float:
    qt = set(tokens(query))
    if not qt:
        return 0.0
    ct = set(tokens(chunk.title + " " + chunk.text))
    coverage = len(qt & ct) / len(qt)
    nums = set(re.findall(r"\d[\d,\.]*", query))
    num_hit = 1.0 if nums and all(n.replace(",", "") in chunk.text.replace(",", "") for n in nums) else 0.0
    phrase = 1.0 if query.lower().strip(" ?.") in chunk.text.lower() else 0.0
    return min(1.0, 0.7 * coverage + 0.2 * num_hit + 0.1 * phrase)


_cross = None


def rerank_score(query: str, chunk: Chunk) -> float:
    global _cross
    if settings.reranker_backend == "cross-encoder":
        try:
            if _cross is None:
                from sentence_transformers import CrossEncoder
                _cross = CrossEncoder(settings.cross_encoder_model)
            return float(1 / (1 + math.exp(-_cross.predict([(query, chunk.text)])[0])))
        except Exception:  # noqa: BLE001 - fall back silently to lexical reranker
            pass
    return lexical_rerank(query, chunk)


def hybrid_search(db: Session, org, query: str, k: int = 6, filters: dict | None = None, attributes: dict | None = None, pool: int = 30) -> list[Hit]:
    filters = filters or {}
    sem = semantic_search(org.id, query, pool, filters)
    kw = keyword_search(db, org.id, query, pool, filters)
    rrf, hits = {}, {}
    for rank, (cid, _s) in enumerate(sem, 1):
        rrf[cid] = rrf.get(cid, 0) + 1 / (60 + rank)
        hits.setdefault(cid, Hit(chunk=None)).sem_rank = rank
    for rank, (cid, _s) in enumerate(kw, 1):
        rrf[cid] = rrf.get(cid, 0) + 1 / (60 + rank)
        hits.setdefault(cid, Hit(chunk=None)).kw_rank = rank
    if not hits:
        return []
    chunks = {c.id: c for c in db.execute(select(Chunk).where(Chunk.org_id == org.id, Chunk.id.in_(list(hits)))).scalars()}  # tenant filter again at DB level
    cities = allowed_cities(attributes)
    allowed_props = None
    if cities is not None:
        allowed_props = {pid for (pid,) in db.execute(select(Property.id).where(Property.org_id == org.id, func.lower(Property.city).in_(cities)))}
    now, out = utcnow(), []
    max_rrf = max(rrf.values()) or 1
    for cid, h in hits.items():
        c = chunks.get(cid)
        if not c:
            continue  # vector exists but chunk row was deleted / belongs to another tenant
        if allowed_props is not None and (c.property_id not in allowed_props):
            continue  # ABAC: restricted users never retrieve out-of-scope evidence
        h.chunk, h.rrf = c, rrf[cid]
        h.rerank = rerank_score(query, c)
        ts = c.observed_at or c.effective_date or c.created_at
        h.age_days = max((now - ts).days, 0) if ts else None
        h.stale = bool(h.age_days is not None and h.age_days > settings.freshness_days)
        fresh = 0.5 if h.stale else 1.0
        vw = VERIFICATION_WEIGHT.get(c.verification, 0.6)
        # relevance-gated: provenance/freshness can only scale a relevant hit, never make an irrelevant one look good
        h.evidence = round(h.rerank * (0.55 + 0.25 * vw + 0.2 * fresh) * (0.85 + 0.15 * h.rrf / max_rrf), 4)
        out.append(h)
    out.sort(key=lambda h: h.evidence, reverse=True)
    return out[:k]
