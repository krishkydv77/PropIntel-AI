"""LangGraph agent workflows with persistent (MySQL) checkpoints, retries, per-node timeout, telemetry and human approval gates.

Each agent is a LangGraph StateGraph: START -> router -> node1 -> node2 ... -> END. After every node the full state is stored in
`agent_checkpoints`, so a run can be resumed after a failure (from the failed node) or after a human approval (from the node after the gate)."""
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from typing import Any, TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import (AgentCheckpoint, AgentRun, AgentStep, ApprovalRequest, Conflict, Document, MatchCandidate, Property, Report, ReviewTask)
from app.modules.billing import service as billing
from app.modules.governance import service as gov
from app.modules.governance.audit import audit
from app.modules.rag import llm as llm_mod

log = get_logger("ai_workflow")
NODE_TIMEOUT = 60
MAX_ATTEMPTS = 2


class State(TypedDict, total=False):
    run_id: str
    params: dict
    data: dict
    resume_from: str | None
    halt: bool
    approved: bool | None


class NodeFailure(Exception):
    def __init__(self, node, err):
        super().__init__(f"{node}: {err}")
        self.node, self.err = node, err


class Ctx:
    def __init__(self, db: Session, org, user_id: str, run: AgentRun, attributes: dict | None = None):
        self.db, self.org, self.user_id, self.run, self.attributes = db, org, user_id, run, attributes or {}
        self.tokens, self.model = 0, None

    def llm(self, system: str, prompt: str) -> str | None:
        """Optional LLM call; returns None when no provider is configured or it fails (callers fall back to deterministic text)."""
        prov = llm_mod.get_llm()
        if not prov:
            return None
        try:
            r = prov.generate(system, prompt, max_tokens=600)
        except llm_mod.LLMError as e:
            log.warning("agent llm call failed: %s", e)
            return None
        self.tokens += r.total_tokens
        self.model = f"{r.provider}:{r.model}"
        billing.incr(self.db, self.org.id, "ai_tokens", r.total_tokens)
        return r.text


# ------------------------------------------------------------------ node implementations
def n_plan(ctx, s):
    q = s["params"].get("question", "")
    if not q:
        raise ValueError("param 'question' is required")
    kind = "aggregate" if any(w in q.lower() for w in ("average", "total", "how many", "count", "portfolio")) else "lookup"
    return {"plan": {"question": q, "type": kind}}


def n_retrieve(ctx, s):
    from app.modules.rag.retrieval import hybrid_search
    hits = hybrid_search(ctx.db, ctx.org, s["data"]["plan"]["question"], 6, None, ctx.attributes)
    return {"evidence_count": len(hits), "best_evidence": hits[0].evidence if hits else 0}


def n_answer(ctx, s):
    from app.modules.rag.answer import ask
    out = ask(ctx.db, ctx.org, ctx.user_id, s["data"]["plan"]["question"], ctx.attributes)
    ctx.tokens += out.get("tokens", 0)
    return {"result": {"answer": out["answer"], "mode": out["mode"], "citations": out["citations"], "warnings": out["warnings"]}}


def n_scan(ctx, s):
    from app.modules.intelligence.matching import scan_duplicates
    new = scan_duplicates(ctx.db, ctx.org)
    pending = ctx.db.query(MatchCandidate).filter_by(org_id=ctx.org.id, status="pending").count()
    return {"new_candidates": new, "pending_candidates": pending}


def n_propose(ctx, s):
    from app.models import PropertyRecord
    props = []
    for c in ctx.db.query(MatchCandidate).filter_by(org_id=ctx.org.id, status="pending").order_by(MatchCandidate.score.desc()).limit(50):
        a, b = ctx.db.get(Property, c.property_a), ctx.db.get(Property, c.property_b)
        if not (a and b and a.status == "active" and b.status == "active"):
            continue
        na = ctx.db.query(PropertyRecord).filter_by(property_id=a.id).count()
        nb = ctx.db.query(PropertyRecord).filter_by(property_id=b.id).count()
        surv, merged = (a, b) if na >= nb else (b, a)
        props.append({"candidate_id": c.id, "survivor_id": surv.id, "merged_id": merged.id, "score": c.score, "survivor": surv.display_address, "merged": merged.display_address})
    return {"proposals": props}


def n_approval(ctx, s):
    props = s["data"].get("proposals", [])
    if not props:
        return {"result": {"merged": 0, "message": "no duplicate candidates found"}, "skip_apply": True}
    if s.get("approved") is True:
        return {}
    a = gov.create_approval(ctx.db, ctx.org.id, ctx.user_id, "agent_merge_proposals", "agent_run", ctx.run.id, {"run_id": ctx.run.id, "proposals": props}, f"merge {len(props)} duplicate propert(ies) proposed by the Entity Resolution agent")
    ctx.run.approval_id = a.id
    return {"approval_id": a.id, "_halt": True}


def n_apply(ctx, s):
    if s["data"].get("skip_apply"):
        return {}
    from app.modules.intelligence.matching import merge_properties
    from app.modules.intelligence.reindex import reindex_property
    done = 0
    for pr in s["data"]["proposals"]:
        c = ctx.db.get(MatchCandidate, pr["candidate_id"])
        if not c or c.status != "pending":
            continue
        try:
            merge_properties(ctx.db, ctx.org, pr["survivor_id"], pr["merged_id"], ctx.user_id)
        except (ValueError, LookupError):
            continue
        c.status, c.decided_by = "merged", ctx.user_id
        reindex_property(ctx.db, ctx.org.id, pr["survivor_id"])
        done += 1
    return {"result": {"merged": done, "proposed": len(s["data"]["proposals"])}}


def n_detect(ctx, s):
    from app.modules.intelligence.conflicts import detect_for_property
    tot = {"conflicts_opened": 0, "conflicts_updated": 0, "golden_set": 0, "closed": 0}
    for (pid,) in ctx.db.query(Property.id).filter_by(org_id=ctx.org.id, status="active"):
        for k, v in detect_for_property(ctx.db, ctx.org, pid).items():
            tot[k] += v
    return {"detection": tot}


def n_summarize(ctx, s):
    top = ctx.db.query(Conflict).filter(Conflict.org_id == ctx.org.id, Conflict.status == "open", Conflict.severity.in_(["high", "critical"])).limit(10).all()
    lines = [f"{c.field} ({c.severity}): " + "; ".join(f"{x['source_name']}={x['display']}" for x in c.candidates) for c in top]
    text = ctx.llm("You summarize data conflicts for property analysts in 3 short bullet points. Use only the given facts.", "\n".join(lines)) if lines else None
    return {"high_conflicts": [c.id for c in top], "summary": text or (f"{len(top)} high/critical conflicts need review." if top else "No high-severity conflicts.")}


def n_create_tasks(ctx, s):
    n = 0
    for cid in s["data"].get("high_conflicts", []):
        if ctx.db.query(ReviewTask).filter_by(org_id=ctx.org.id, resource_type="conflict", resource_id=cid).filter(ReviewTask.status.in_(["open", "in_progress"])).first():
            continue
        c = ctx.db.get(Conflict, cid)
        gov.create_task(ctx.db, ctx.org, f"Resolve {c.severity} {c.field} conflict", "conflict", "conflict", cid, c.severity, c.assignee_id, created_by=ctx.user_id)
        n += 1
    return {"result": {**s["data"].get("detection", {}), "summary": s["data"].get("summary"), "tasks_created": n}}


def n_load_doc(ctx, s):
    d = ctx.db.query(Document).filter_by(id=s["params"].get("document_id"), org_id=ctx.org.id).first()
    if not d:
        raise ValueError("document not found in this organization")
    return {"document": {"id": d.id, "name": d.name}}


def n_extract(ctx, s):
    from app.models import DocumentVersion, Extraction
    from app.modules.documents import service as ds
    d = ctx.db.get(Document, s["data"]["document"]["id"])
    v = ctx.db.query(DocumentVersion).filter_by(document_id=d.id, version=d.current_version).one()
    for e in ctx.db.query(Extraction).filter(Extraction.document_id == d.id, Extraction.version_id == v.id, Extraction.validation_status != "verified"):
        ctx.db.delete(e)
    ctx.db.flush()
    ds.process_version(ctx.db, ctx.org, d, v, ds.ext_of(v.file_path))
    exts = ctx.db.query(Extraction).filter_by(document_id=d.id, version_id=v.id, superseded=False).all()
    return {"extractions": [{"field": e.field, "value": e.value, "status": e.validation_status, "confidence": e.confidence} for e in exts]}


def n_link(ctx, s):
    d = ctx.db.get(Document, s["data"]["document"]["id"])
    needs = [e for e in s["data"]["extractions"] if e["status"] in ("unverified", "invalid")]
    task = None
    if needs:
        task = gov.create_task(ctx.db, ctx.org, f"Verify extracted fields of {d.name}", "extraction", "document", d.id, "medium", created_by=ctx.user_id).id
    return {"result": {"document_id": d.id, "doc_type": d.doc_type, "suggested_property": (d.meta or {}).get("suggested_property"), "fields": len(s["data"]["extractions"]),
                       "needs_review": len(needs), "review_task": task}}


def n_metrics(ctx, s):
    from app.modules.intelligence import quality
    m = quality.compute(ctx.db, ctx.org)
    return {"metrics": {k: m[k] for k in ("quality_score", "completeness", "freshness", "consistency", "validity", "properties", "records", "open_conflicts", "stale_properties")}, "anomalies": m["anomalies"], "violations": m["rule_violations"]}


def n_snapshot(ctx, s):
    from app.modules.intelligence import quality
    quality.snapshot(ctx.db, ctx.org)
    return {}


def n_quality_tasks(ctx, s):
    n = 0
    for a in s["data"].get("anomalies", [])[:5]:
        if not ctx.db.query(ReviewTask).filter_by(org_id=ctx.org.id, resource_type="record", resource_id=a["record_id"]).first():
            gov.create_task(ctx.db, ctx.org, f"Check anomalous rent/sqft {a['rent_per_sqft']} (median {a['group_median']})", "extraction", "record", a["record_id"], "medium", created_by=ctx.user_id)
            n += 1
    return {"result": {"metrics": s["data"]["metrics"], "anomalies": len(s["data"].get("anomalies", [])), "rule_violations": s["data"]["violations"], "tasks_created": n}}


def n_aggregate(ctx, s):
    from app.modules.analytics import service as an
    return {"portfolio": an.portfolio(ctx.db, ctx.org.id, ctx.attributes), "overview": an.overview(ctx.db, ctx.org, ctx.attributes)}


def n_narrate(ctx, s):
    pf, ov = s["data"]["portfolio"], s["data"]["overview"]
    facts = f"properties={pf['properties']}, total_monthly_rent={pf['total_monthly_rent']}, open_conflicts={ov['open_conflicts']}, quality_score={ov['quality']['quality_score']}, cities={[(c['city'], c['properties'], c['avg_rent']) for c in pf['cities']]}"
    text = ctx.llm("You write a 4-sentence portfolio insight for a property manager. Use ONLY these facts; do not invent numbers.", facts)
    if text:
        from app.modules.rag.answer import guard
        if guard(text, facts):
            text = None
    det = (f"Your portfolio has {pf['properties']} properties with {pf['total_monthly_rent']:,.0f} total trusted monthly rent. "
           f"{ov['open_conflicts']} data conflicts are open and the data quality score is {ov['quality']['quality_score']}.")
    return {"result": {"narrative": text or det, "mode": "llm" if text else "deterministic", "portfolio": pf["cities"], "open_conflicts": ov["open_conflicts"]}}


def n_gather(ctx, s):
    from app.modules.analytics import service as an
    kind = s["params"].get("kind", "monthly_intelligence")
    if kind not in an.REPORT_KINDS:
        raise ValueError(f"unknown report kind {kind}")
    return {"report": an.build_report(ctx.db, ctx.org, kind, ctx.attributes), "kind": kind}


def n_render(ctx, s):
    r = Report(org_id=ctx.org.id, kind=s["data"]["kind"], created_by=ctx.user_id, params={"agent_run": ctx.run.id}, content={"summary": s["data"]["report"]["summary"], "rows": len(s["data"]["report"]["rows"])})
    ctx.db.add(r)
    ctx.db.flush()
    return {"result": {"report_id": r.id, "title": s["data"]["report"]["title"], "rows": len(s["data"]["report"]["rows"]), "summary": s["data"]["report"]["summary"]}}


AGENTS = {
    "property_analyst": {"title": "Property Analyst", "desc": "Answers questions about your properties using retrieved, cited evidence.", "perm": "rag:query",
                         "nodes": [("plan", n_plan), ("retrieve", n_retrieve), ("answer", n_answer)], "approval": None},
    "entity_resolution": {"title": "Entity Resolution", "desc": "Finds duplicate properties and proposes merges. Merges are applied only after another person approves.", "perm": "entities:manage",
                          "nodes": [("scan", n_scan), ("propose", n_propose), ("approval", n_approval), ("apply", n_apply)], "approval": "approval"},
    "conflict_detection": {"title": "Conflict Detection", "desc": "Re-evaluates all properties, summarizes high-severity conflicts and creates review tasks.", "perm": "conflicts:assign",
                           "nodes": [("detect", n_detect), ("summarize", n_summarize), ("create_tasks", n_create_tasks)], "approval": None},
    "document_intelligence": {"title": "Document Intelligence", "desc": "Re-extracts a document, validates fields and opens a review task for uncertain values.", "perm": "documents:write",
                              "nodes": [("load", n_load_doc), ("extract", n_extract), ("link", n_link)], "approval": None},
    "data_quality": {"title": "Data Quality", "desc": "Computes quality metrics, detects anomalies, stores a snapshot and opens tasks.", "perm": "analytics:read",
                     "nodes": [("metrics", n_metrics), ("snapshot", n_snapshot), ("tasks", n_quality_tasks)], "approval": None},
    "portfolio_insights": {"title": "Portfolio Insights", "desc": "Aggregates trusted portfolio data and writes a short narrative (LLM optional).", "perm": "analytics:read",
                           "nodes": [("aggregate", n_aggregate), ("narrate", n_narrate)], "approval": None},
    "report_generation": {"title": "Report Generation", "desc": "Builds a governed report (params: kind) and stores it.", "perm": "reports:export",
                          "nodes": [("gather", n_gather), ("render", n_render)], "approval": None},
}


# ------------------------------------------------------------------ engine
def _json_safe(o):
    import json
    return json.loads(json.dumps(o, default=str))


def _wrap(ctx: Ctx, agent: str, name: str, fn, seq):
    def node(state: State) -> dict:
        last = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            t0 = time.perf_counter()
            tok0 = ctx.tokens
            try:
                ex = ThreadPoolExecutor(max_workers=1)
                fut = ex.submit(fn, ctx, state)
                try:
                    upd = fut.result(timeout=NODE_TIMEOUT)
                finally:
                    ex.shutdown(wait=False)
            except FutTimeout:
                last = f"timed out after {NODE_TIMEOUT}s"
            except HTTPException as e:
                last = str(e.detail)
                break
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
            else:
                seq[0] += 1
                halt = bool(upd.pop("_halt", False))
                data = {**state.get("data", {}), **_json_safe(upd)}
                ctx.db.add(AgentStep(org_id=ctx.org.id, run_id=ctx.run.id, seq=seq[0], node=name, status="waiting" if halt else "ok", attempt=attempt,
                                     duration_ms=(time.perf_counter() - t0) * 1000, tokens=ctx.tokens - tok0, model=ctx.model))
                ctx.db.add(AgentCheckpoint(org_id=ctx.org.id, run_id=ctx.run.id, seq=seq[0], node=name, state={"data": data, "halt": halt}))
                ctx.run.state = {"data": data, "last_node": name}
                ctx.db.commit()
                log.info("agent=%s node=%s ok attempt=%s", agent, name, attempt, extra={"operation": f"agent.{agent}.{name}", "outcome": "success", "duration_ms": (time.perf_counter() - t0) * 1000})
                return {"data": data, "halt": halt, "resume_from": None}
            ctx.db.rollback()
            seq[0] += 1
            ctx.db.add(AgentStep(org_id=ctx.org.id, run_id=ctx.run.id, seq=seq[0], node=name, status="retry" if attempt < MAX_ATTEMPTS else "error", attempt=attempt,
                                 duration_ms=(time.perf_counter() - t0) * 1000, message=str(last)[:500]))
            ctx.db.commit()
            time.sleep(0.05 * attempt)
        raise NodeFailure(name, last)
    return node


def build_graph(ctx: Ctx, agent: str, seq):
    spec = AGENTS[agent]
    names = [n for n, _ in spec["nodes"]]
    g = StateGraph(State)
    g.add_node("route", lambda s: {})
    for n, fn in spec["nodes"]:
        g.add_node(n, _wrap(ctx, agent, n, fn, seq))
    g.add_edge(START, "route")
    g.add_conditional_edges("route", lambda s: s.get("resume_from") or names[0], {n: n for n in names})
    for a, b in zip(names, names[1:]):
        g.add_conditional_edges(a, lambda s, b=b: END if s.get("halt") else b, {b: b, END: END})
    g.add_edge(names[-1], END)
    return g.compile()


def execute(db: Session, org, user_id: str, run: AgentRun, attributes=None, resume_from: str | None = None, approved=None):
    ctx = Ctx(db, org, user_id, run, attributes)
    seq = [db.query(AgentStep).filter_by(run_id=run.id).count()]
    graph = build_graph(ctx, run.agent, seq)
    run.status, run.started_at, run.error, run.failed_node = "running", run.started_at or utcnow(), None, None
    db.commit()
    state: State = {"run_id": run.id, "params": run.params, "data": (run.state or {}).get("data", {}), "resume_from": resume_from, "halt": False, "approved": approved}
    try:
        final = graph.invoke(state)
        data = final.get("data", {})
        if final.get("halt"):
            run.status = "awaiting_approval"
        else:
            run.status, run.result, run.finished_at = "completed", data.get("result", {}), utcnow()
    except NodeFailure as e:
        db.rollback()
        run = db.get(AgentRun, run.id)
        run.status, run.error, run.failed_node, run.finished_at = "failed", str(e.err)[:1000], e.node, utcnow()
        log.error("agent=%s failed at node=%s: %s", run.agent, e.node, e.err, extra={"operation": f"agent.{run.agent}", "outcome": "failure"})
    run.total_tokens = (run.total_tokens or 0) + ctx.tokens
    audit(db, org.id, user_id, f"agent.{run.status}", "agent_run", run.id, "failure" if run.status == "failed" else "success", {"agent": run.agent})
    db.commit()
    return run


def start_run(db: Session, org, user_id: str, agent: str, params: dict, attributes=None) -> AgentRun:
    if agent not in AGENTS:
        raise HTTPException(404, "Unknown agent")
    run = AgentRun(org_id=org.id, user_id=user_id, agent=agent, thread_id="", params=params or {}, state={})
    db.add(run)
    db.flush()
    run.thread_id = f"{org.id}:{run.id}"
    db.commit()
    return execute(db, org, user_id, run, attributes)


def resume_failed(db: Session, org, user_id: str, run: AgentRun, attributes=None) -> AgentRun:
    if run.status != "failed" or not run.failed_node:
        raise HTTPException(409, "Only failed runs can be resumed")
    return execute(db, org, user_id, run, attributes, resume_from=run.failed_node)


def resume_after_approval(db: Session, org, approval: ApprovalRequest, approve: bool):
    run = db.query(AgentRun).filter_by(id=approval.payload.get("run_id"), org_id=org.id).first()
    if not run:
        return
    if not approve:
        run.status, run.finished_at, run.result = "rejected", utcnow(), {"message": "approval rejected; nothing was changed"}
        return
    execute(db, org, run.user_id, run, resume_from="apply", approved=True)
