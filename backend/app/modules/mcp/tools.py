"""MCP tool layer: validated inputs, per-tool permissions, token scopes, rate limiting, audit logging and approval-gated writes.
The same Toolbox backs the stdio MCP server (server.py) and the HTTP endpoint (/api/v1/mcp/call)."""
import time
from collections import defaultdict, deque

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.permissions import allowed_cities
from app.core.logger import get_logger
from app.models import Conflict, Property
from app.modules.governance import service as gov
from app.modules.governance.audit import audit

log = get_logger("security")
_calls: dict[str, deque] = defaultdict(deque)
RATE_PER_MIN = 60


class ToolError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


class SearchProps(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    city: str | None = None
    limit: int = Field(default=10, ge=1, le=25)


class PropId(BaseModel):
    property_id: str = Field(min_length=8, max_length=40)


class ConflictsIn(BaseModel):
    status: str = "open"
    property_id: str | None = None
    limit: int = Field(default=10, ge=1, le=25)


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class SearchDocs(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=5, ge=1, le=10)


class EvidenceIn(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    property_id: str | None = None
    kind: str | None = None
    limit: int = Field(default=5, ge=1, le=10)


class ReportIn(BaseModel):
    kind: str
    max_rows: int = Field(default=20, ge=1, le=100)


class NoArgs(BaseModel):
    pass


class CreateTask(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=2000)
    priority: str = "medium"


TOOLS = {
    "search_properties": ("Search properties by address text (optionally filter by city).", SearchProps, "properties:read", False),
    "get_property": ("Get trusted (golden) values with provenance and open conflicts for a property.", PropId, "properties:read", False),
    "list_conflicts": ("List data conflicts (status open|resolved|needs_approval).", ConflictsIn, "conflicts:read", False),
    "ask_question": ("Ask a grounded question; returns an answer with citations or 'insufficient evidence'.", AskIn, "rag:query", False),
    "search_documents": ("Search document passages (leases etc.) and return cited excerpts.", SearchDocs, "rag:query", False),
    "retrieve_evidence": ("Retrieve ranked evidence (documents, source records, conflicts) with provenance, optionally for one property.", EvidenceIn, "rag:query", False),
    "generate_report": ("Preview a governed report (property_quality, conflict_analysis, source_reliability, data_freshness, portfolio_overview, monthly_intelligence).", ReportIn, "analytics:read", False),
    "data_quality_summary": ("Overall data quality metrics for the organization.", NoArgs, "analytics:read", False),
    "create_review_task": ("Propose a review task. WRITE: needs a token with 'write' scope and is created pending human approval.", CreateTask, "review:manage", True),
}


def describe() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": m.model_json_schema(), "write": w} for n, (d, m, _p, w) in TOOLS.items()]


def call(db: Session, p: Principal, scopes: list[str], tool: str, arguments: dict, token_key: str) -> dict:
    now = time.time()
    q = _calls[token_key]
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        raise ToolError(429, "MCP rate limit exceeded (60 calls/minute)")
    q.append(now)
    spec = TOOLS.get(tool)
    if not spec:
        raise ToolError(404, f"Unknown tool '{tool}'")
    desc, model, perm, is_write = spec
    if not p.can("mcp:use") or not p.can(perm):
        audit(db, p.org_id, p.user_id, "mcp.denied", "tool", tool, "denied", {"permission": perm})
        db.commit()
        raise ToolError(403, f"Your role lacks permission '{perm}' for this tool")
    if is_write and "write" not in scopes:
        audit(db, p.org_id, p.user_id, "mcp.denied", "tool", tool, "denied", {"reason": "missing write scope"})
        db.commit()
        raise ToolError(403, "This token is read-only (needs 'write' scope)")
    try:
        args = model(**(arguments or {}))
    except ValidationError as e:
        raise ToolError(422, "Invalid arguments: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    result = globals()[f"_t_{tool}"](db, p, args)
    audit(db, p.org_id, p.user_id, "mcp.tool_called", "tool", tool, details={"args": args.model_dump(), "write": is_write})
    db.commit()
    return result


def _scope(q, p):
    cities = allowed_cities(p.attributes)
    return q.where(func.lower(Property.city).in_(cities)) if cities is not None else q


def _t_search_properties(db, p, a):
    q = _scope(select(Property).where(Property.org_id == p.org_id, Property.status == "active", Property.display_address.ilike(f"%{a.query}%")), p)
    if a.city:
        q = q.where(func.lower(Property.city) == a.city.lower())
    return {"properties": [{"id": r.id, "address": r.display_address, "city": r.city, "verified": r.verified} for r in db.execute(q.limit(a.limit)).scalars()]}


def _t_get_property(db, p, a):
    from app.modules.properties.router import detail
    from fastapi import HTTPException
    try:
        d = detail(a.property_id, p, db)
    except HTTPException:
        raise ToolError(404, "Property not found")
    return {"id": d["id"], "address": d["address"], "city": d["city"], "verified": d["verified"], "trusted_values": d["golden_fields"], "open_conflicts": [c for c in d["conflicts"] if c["status"] in ("open", "needs_approval")]}


def _t_list_conflicts(db, p, a):
    q = _scope(select(Conflict, Property).join(Property, Property.id == Conflict.property_id).where(Conflict.org_id == p.org_id, Conflict.status == a.status), p)
    if a.property_id:
        q = q.where(Conflict.property_id == a.property_id)
    return {"conflicts": [{"id": c.id, "address": pr.display_address, "field": c.field, "severity": c.severity, "values": [{"source": x["source_name"], "value": x["display"]} for x in c.candidates]}
                          for c, pr in db.execute(q.limit(a.limit)).all()]}


def _t_ask_question(db, p, a):
    from app.modules.rag.answer import ask
    out = ask(db, p.org, p.user_id, a.question, p.attributes)
    return {"answer": out["answer"], "mode": out["mode"], "citations": [{"source": c["source"], "page": c["page"], "excerpt": c["excerpt"]} for c in out["citations"]], "warnings": out["warnings"]}


def _t_search_documents(db, p, a):
    from app.modules.rag.retrieval import hybrid_search
    hits = hybrid_search(db, p.org, a.query, a.limit, {"kind": "document"}, p.attributes)
    return {"results": [{"document": h.chunk.source_name, "page": h.chunk.page_no, "excerpt": h.chunk.text[:400], "score": h.evidence, "verification": h.chunk.verification} for h in hits]}


def _t_data_quality_summary(db, p, a):
    from app.modules.intelligence import quality
    m = quality.compute(db, p.org)
    return {k: m[k] for k in ("quality_score", "properties", "records", "completeness", "freshness", "consistency", "validity", "open_conflicts", "pending_duplicates")}


def _t_create_review_task(db, p, a):
    if a.priority not in ("low", "medium", "high", "critical"):
        raise ToolError(422, "priority must be low|medium|high|critical")
    t = gov.create_task(db, p.org, a.title, "mcp", "", "", a.priority, None, a.description, p.user_id, status="pending_approval")
    ap = gov.create_approval(db, p.org_id, p.user_id, "mcp_write", "review_task", t.id, {"task_id": t.id}, f"MCP-proposed task: {a.title}")
    return {"task_id": t.id, "status": "pending_approval", "approval_id": ap.id, "note": "A human must approve this task before it becomes active."}


def _t_retrieve_evidence(db, p, a):
    from app.modules.rag.answer import citation_for
    from app.modules.rag.retrieval import hybrid_search
    filters = {k: v for k, v in (("property_id", a.property_id), ("kind", a.kind)) if v}
    hits = hybrid_search(db, p.org, a.query, a.limit, filters, p.attributes)
    return {"evidence": [citation_for(i, h) for i, h in enumerate(hits, 1)]}


def _t_generate_report(db, p, a):
    from app.modules.analytics import service as an
    if a.kind not in an.REPORT_KINDS:
        raise ToolError(422, f"kind must be one of {sorted(an.REPORT_KINDS)}")
    rep = an.build_report(db, p.org, a.kind, p.attributes)
    return {"title": rep["title"], "summary": rep["summary"], "columns": rep["columns"], "rows": rep["rows"][: a.max_rows], "total_rows": len(rep["rows"])}
