import pytest

from tests.test_ingestion_intelligence import SAMPLE, run_import


@pytest.fixture()
def loaded(org):
    run_import(org, SAMPLE.read_bytes(), "s.csv")
    return org


def run_agent(org, name, params=None, headers=None):
    r = org.client.post(f"/api/v1/agents/{name}/run", headers=headers or org.h, json={"params": params or {}})
    assert r.status_code == 201, r.text
    return r.json()


def test_catalog_lists_seven_agents(org):
    names = {a["name"] for a in org.get("/agents").json()}
    assert names == {"property_analyst", "entity_resolution", "conflict_detection", "document_intelligence", "data_quality", "portfolio_insights", "report_generation"}


def test_property_analyst_returns_cited_answer(loaded):
    r = run_agent(loaded, "property_analyst", {"question": "What is the occupancy of 44 Lake View Road?"})
    assert r["status"] == "completed" and r["result"]["citations"] and [s["node"] for s in r["steps"]] == ["plan", "retrieve", "answer"]
    detail = loaded.get(f"/agents/runs/{r['id']}").json()
    assert len(detail["checkpoints"]) == 3 and detail["thread_id"].startswith(loaded.org_id)  # state persisted per node, tenant-scoped thread


def test_agent_missing_param_fails_then_resume_after_nothing(loaded):
    r = run_agent(loaded, "property_analyst", {})
    assert r["status"] == "failed" and r["failed_node"] == "plan" and "question" in r["error"]
    assert [s["status"] for s in r["steps"]] == ["retry", "error"]  # retried once, then failed


def test_conflict_detection_creates_review_tasks(loaded):
    r = run_agent(loaded, "conflict_detection")
    assert r["status"] == "completed" and r["result"]["tasks_created"] >= 1
    tasks = loaded.get("/review/tasks").json()
    assert any(t["task_type"] == "conflict" for t in tasks)
    again = run_agent(loaded, "conflict_detection")
    assert again["result"]["tasks_created"] == 0  # idempotent: no duplicate tasks


def test_data_quality_and_portfolio_and_report_agents(loaded):
    q = run_agent(loaded, "data_quality")
    assert q["status"] == "completed" and q["result"]["metrics"]["properties"] == 6
    p = run_agent(loaded, "portfolio_insights")
    assert p["status"] == "completed" and "properties" in p["result"]["narrative"] and p["result"]["mode"] == "deterministic"
    rep = run_agent(loaded, "report_generation", {"kind": "conflict_analysis"})
    assert rep["status"] == "completed" and rep["result"]["rows"] > 0
    bad = run_agent(loaded, "report_generation", {"kind": "nope"})
    assert bad["status"] == "failed"


def test_entity_resolution_requires_approval_then_merges(org):
    run_import(org, b"source,address,city,rent\nCRM,14 Mango Street Phase 3,Jaipur,10000\nPM,14 Mango Streat Phase 3,Jaipur,10000\n", "d.csv")
    rev, _ = org.add_user("reviewer")
    # reviewer runs the agent (has entities:manage + agents:run via analyst? reviewer lacks agents:run) -> use data_admin
    da, _ = org.add_user("data_admin")
    r = run_agent(org, "entity_resolution", headers=da)
    assert r["status"] == "awaiting_approval" and r["approval_id"]
    assert org.get("/properties").json()["total"] == 2  # nothing merged before approval
    # requester cannot self-approve
    assert org.client.post(f"/api/v1/approvals/{r['approval_id']}/decide", headers=da, json={"approve": True}).status_code == 403
    assert org.client.post(f"/api/v1/approvals/{r['approval_id']}/decide", headers=rev, json={"approve": True}).status_code == 200
    done = org.get(f"/agents/runs/{r['id']}").json()
    assert done["status"] == "completed" and done["result"]["merged"] == 1
    assert org.get("/properties").json()["total"] == 1


def test_entity_resolution_rejection_changes_nothing(org):
    run_import(org, b"source,address,city,rent\nCRM,14 Mango Street Phase 3,Jaipur,10000\nPM,14 Mango Streat Phase 3,Jaipur,10000\n", "d.csv")
    da, _ = org.add_user("data_admin")
    r = run_agent(org, "entity_resolution", headers=da)
    assert org.post(f"/approvals/{r['approval_id']}/decide", json={"approve": False, "note": "not duplicates"}).status_code == 200
    assert org.get(f"/agents/runs/{r['id']}").json()["status"] == "rejected"
    assert org.get("/properties").json()["total"] == 2


def test_node_failure_retry_and_resume_from_checkpoint(loaded, monkeypatch):
    from app.modules.agents import service
    calls = {"n": 0}
    real = service.n_summarize

    def flaky(ctx, s):
        calls["n"] += 1
        if calls["n"] <= service.MAX_ATTEMPTS:
            raise RuntimeError("transient LLM outage")
        return real(ctx, s)
    spec = service.AGENTS["conflict_detection"]
    monkeypatch.setitem(service.AGENTS, "conflict_detection", {**spec, "nodes": [("detect", service.n_detect), ("summarize", flaky), ("create_tasks", service.n_create_tasks)]})
    r = run_agent(loaded, "conflict_detection")
    assert r["status"] == "failed" and r["failed_node"] == "summarize"
    assert [s["node"] for s in r["steps"]] == ["detect", "summarize", "summarize"]
    resumed = loaded.post(f"/agents/runs/{r['id']}/resume").json()
    assert resumed["status"] == "completed" and resumed["steps"][-1]["node"] == "create_tasks"
    assert sum(1 for s in resumed["steps"] if s["node"] == "detect") == 1  # detect was NOT re-run


def test_node_timeout(loaded, monkeypatch):
    import time
    from app.modules.agents import service
    monkeypatch.setattr(service, "NODE_TIMEOUT", 0.2)
    monkeypatch.setattr(service, "MAX_ATTEMPTS", 1)
    spec = service.AGENTS["data_quality"]
    monkeypatch.setitem(service.AGENTS, "data_quality", {**spec, "nodes": [("metrics", lambda c, s: time.sleep(1) or {})]})
    r = run_agent(loaded, "data_quality")
    assert r["status"] == "failed" and "timed out" in r["error"]


def test_agent_permission_and_isolation(loaded, client):
    viewer, _ = loaded.add_user("viewer")
    assert loaded.client.post("/api/v1/agents/data_quality/run", headers=viewer, json={}).status_code == 403
    analyst, _ = loaded.add_user("analyst")
    assert loaded.client.post("/api/v1/agents/entity_resolution/run", headers=analyst, json={}).status_code == 403  # lacks entities:manage
    r = run_agent(loaded, "data_quality")
    from tests.conftest import Org
    other = Org(client)
    assert other.get(f"/agents/runs/{r['id']}").status_code == 404
    assert other.get("/agents/runs").json() == []


def test_document_intelligence_agent(loaded):
    from tests.pdfs import LEASE, digital_pdf
    d = loaded.client.post("/api/v1/documents", headers=loaded.h, files={"file": ("l.pdf", digital_pdf(LEASE), "application/pdf")}).json()
    r = run_agent(loaded, "document_intelligence", {"document_id": d["id"]})
    assert r["status"] == "completed" and r["result"]["fields"] >= 5
    assert run_agent(loaded, "document_intelligence", {"document_id": "nope"})["status"] == "failed"
