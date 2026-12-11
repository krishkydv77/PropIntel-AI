from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_db
from app.models import AgentCheckpoint, AgentRun, AgentStep
from app.modules.agents import service

router = APIRouter(prefix="/agents", tags=["Agents"])


class RunIn(BaseModel):
    params: dict = {}


def _run(r: AgentRun, steps=None):
    d = {"id": r.id, "agent": r.agent, "status": r.status, "params": r.params, "result": r.result, "error": r.error, "failed_node": r.failed_node, "approval_id": r.approval_id,
         "total_tokens": r.total_tokens, "started_at": r.started_at, "finished_at": r.finished_at, "created_at": r.created_at, "thread_id": r.thread_id}
    if steps is not None:
        d["steps"] = [{"seq": s.seq, "node": s.node, "status": s.status, "attempt": s.attempt, "duration_ms": round(s.duration_ms, 1), "tokens": s.tokens, "model": s.model, "message": s.message} for s in steps]
    return d


@router.get("")
def catalog(p: Principal = Depends(require("agents:read"))):
    return [{"name": n, "title": s["title"], "description": s["desc"], "nodes": [x for x, _ in s["nodes"]], "requires_approval": bool(s["approval"]), "permission": s["perm"]} for n, s in service.AGENTS.items()]


@router.post("/{name}/run", status_code=201)
def run(name: str, body: RunIn, p: Principal = Depends(require("agents:run")), db: Session = Depends(get_db)):
    spec = service.AGENTS.get(name)
    if not spec:
        raise HTTPException(404, "Unknown agent")
    if not p.can(spec["perm"]):
        raise HTTPException(403, f"Agent '{name}' requires permission '{spec['perm']}'")
    r = service.start_run(db, p.org, p.user_id, name, body.params, p.attributes)
    return _run(r, db.query(AgentStep).filter_by(run_id=r.id).order_by(AgentStep.seq).all())


@router.get("/runs")
def runs(p: Principal = Depends(require("agents:read")), db: Session = Depends(get_db)):
    return [_run(r) for r in db.query(AgentRun).filter_by(org_id=p.org_id).order_by(AgentRun.created_at.desc()).limit(50)]


def _get(db, p, run_id) -> AgentRun:
    r = db.query(AgentRun).filter_by(id=run_id, org_id=p.org_id).first()
    if not r:
        raise HTTPException(404, "Run not found")
    return r


@router.get("/runs/{run_id}")
def get_run(run_id: str, p: Principal = Depends(require("agents:read")), db: Session = Depends(get_db)):
    r = _get(db, p, run_id)
    out = _run(r, db.query(AgentStep).filter_by(run_id=r.id).order_by(AgentStep.seq).all())
    out["checkpoints"] = [{"seq": c.seq, "node": c.node, "halted": c.state.get("halt")} for c in db.query(AgentCheckpoint).filter_by(run_id=r.id).order_by(AgentCheckpoint.seq)]
    return out


@router.post("/runs/{run_id}/resume")
def resume(run_id: str, p: Principal = Depends(require("agents:run")), db: Session = Depends(get_db)):
    r = service.resume_failed(db, p.org, p.user_id, _get(db, p, run_id), p.attributes)
    return _run(r, db.query(AgentStep).filter_by(run_id=r.id).order_by(AgentStep.seq).all())
