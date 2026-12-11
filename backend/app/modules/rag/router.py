from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.config import settings
from app.core.database import get_db
from app.models import AIConversation, AIMessage, Chunk, Property
from app.modules.governance.audit import audit
from app.modules.rag import answer as answer_mod
from app.modules.rag import llm as llm_mod
from app.modules.rag.embeddings import get_embedder
from app.modules.rag.retrieval import hybrid_search
from app.modules.rag.vectorstore import get_vector_store

router = APIRouter(prefix="/rag", tags=["AI / RAG"])


class Filters(BaseModel):
    kind: str | None = None
    property_id: str | None = None
    document_id: str | None = None
    doc_type: str | None = None


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    filters: Filters = Filters()
    conversation_id: str | None = None
    top_k: int = Field(default=6, ge=1, le=12)


@router.post("/ask")
def ask(body: AskIn, p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    out = answer_mod.ask(db, p.org, p.user_id, body.question, p.attributes, body.filters.model_dump(exclude_none=True), body.conversation_id, body.top_k)
    audit(db, p.org_id, p.user_id, "rag.ask", "conversation", out["conversation_id"], details={"mode": out["mode"], "citations": len(out["citations"])})
    db.commit()
    return out


@router.post("/search")
def search(body: AskIn, p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    """Evidence explorer: retrieval only, with ranking diagnostics."""
    hits = hybrid_search(db, p.org, body.question, body.top_k, body.filters.model_dump(exclude_none=True), p.attributes)
    return {"results": [{**answer_mod.citation_for(i, h), "semantic_rank": h.sem_rank, "keyword_rank": h.kw_rank, "rrf": round(h.rrf, 4), "rerank": round(h.rerank, 3)}
                        for i, h in enumerate(hits, 1)]}


@router.get("/conversations")
def conversations(p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    rows = db.query(AIConversation).filter_by(org_id=p.org_id, user_id=p.user_id).order_by(AIConversation.created_at.desc()).limit(50).all()
    return [{"id": c.id, "title": c.title, "created_at": c.created_at} for c in rows]


@router.get("/conversations/{cid}")
def conversation(cid: str, p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    c = db.query(AIConversation).filter_by(id=cid, org_id=p.org_id, user_id=p.user_id).first()
    if not c:
        raise HTTPException(404, "Conversation not found")
    msgs = db.query(AIMessage).filter_by(conversation_id=cid).order_by(AIMessage.created_at, AIMessage.role.desc()).all()  # MySQL timestamps have 1 s resolution: 'user' sorts before 'assistant' within a turn
    return {"id": c.id, "title": c.title, "messages": [{"role": m.role, "content": m.content, "citations": m.citations, "meta": m.meta, "created_at": m.created_at} for m in msgs]}


class EvalCase(BaseModel):
    query: str
    expected_contains: list[str] = Field(min_length=1)


class EvalIn(BaseModel):
    cases: list[EvalCase] = Field(min_length=1, max_length=100)
    k: int = Field(default=5, ge=1, le=10)


@router.post("/evaluate")
def evaluate(body: EvalIn, p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    """Retrieval quality: recall@k and MRR against labelled queries (a hit = a retrieved chunk containing ALL expected strings)."""
    per, rr, hit = [], 0.0, 0
    for c in body.cases:
        hits = hybrid_search(db, p.org, c.query, body.k, None, p.attributes)
        rank = next((i for i, h in enumerate(hits, 1) if all(s.lower() in h.chunk.text.lower() for s in c.expected_contains)), None)
        hit += 1 if rank else 0
        rr += 1 / rank if rank else 0
        per.append({"query": c.query, "found_at_rank": rank})
    n = len(body.cases)
    return {"recall_at_k": round(hit / n, 3), "mrr": round(rr / n, 3), "k": body.k, "cases": per}


@router.get("/status")
def status(p: Principal = Depends(require("rag:query")), db: Session = Depends(get_db)):
    store = get_vector_store()
    counts = dict(db.execute(select(Chunk.kind, func.count()).where(Chunk.org_id == p.org_id).group_by(Chunk.kind)).all())
    prov = llm_mod.get_llm()
    return {"vector_backend": store.backend, "embedding": get_embedder().name, "vectors": store.count(p.org_id), "chunks": counts,
            "llm_provider": getattr(prov, "name", None), "llm_mode": "llm" if prov else "extractive (no API key configured)",
            "gemini_model": settings.gemini_model, "groq_model": settings.groq_model, "reranker": settings.reranker_backend}


@router.post("/reindex")
def reindex(p: Principal = Depends(require("sources:manage")), db: Session = Depends(get_db)):
    """Rebuilds every vector for this organization from the chunk table (e.g. after changing EMBEDDING_BACKEND / VECTOR_BACKEND)."""
    from app.modules.rag.indexer import embed_and_store
    store = get_vector_store()
    store.drop_org(p.org_id)
    ids = [i for (i,) in db.execute(select(Chunk.id).where(Chunk.org_id == p.org_id))]
    for i in range(0, len(ids), 200):
        embed_and_store(db, p.org_id, db.query(Chunk).filter(Chunk.id.in_(ids[i:i + 200])).all())
    audit(db, p.org_id, p.user_id, "rag.reindexed", "organization", p.org_id, details={"chunks": len(ids)})
    db.commit()
    return {"reindexed": len(ids)}
