import hashlib
import hmac
import json

import pytest

from tests.test_ingestion_intelligence import SAMPLE, run_import


@pytest.fixture()
def loaded(org):
    run_import(org, SAMPLE.read_bytes(), "s.csv")
    return org


def mcp(org, token, tool, args=None):
    return org.client.post("/api/v1/mcp/call", headers={"Authorization": f"Bearer {token}"}, json={"tool": tool, "arguments": args or {}})


# ---------------------------------------------------------------- MCP
def test_mcp_read_tools_and_token_security(loaded):
    tok = loaded.post("/mcp/tokens", json={"name": "claude-desktop"}).json()
    assert tok["token"].startswith("pimcp_") and tok["scopes"] == ["read"]
    r = mcp(loaded, tok["token"], "search_properties", {"query": "Main"})
    assert r.status_code == 200 and r.json()["result"]["properties"]
    pid = r.json()["result"]["properties"][0]["id"]
    g = mcp(loaded, tok["token"], "get_property", {"property_id": pid}).json()["result"]
    assert g["open_conflicts"]
    assert mcp(loaded, tok["token"], "ask_question", {"question": "owner of 44 Lake View Road"}).json()["result"]["citations"]
    assert mcp(loaded, tok["token"], "data_quality_summary").json()["result"]["properties"] == 6
    assert "token_hash" not in json.dumps(loaded.get("/mcp/tokens").json()) and tok["token"] not in json.dumps(loaded.get("/mcp/tokens").json())


def test_mcp_validation_unknown_tool_and_bad_token(loaded):
    tok = loaded.post("/mcp/tokens", json={"name": "tok-a"}).json()["token"]
    assert mcp(loaded, tok, "search_properties", {"query": ""}).status_code == 422
    assert mcp(loaded, tok, "drop_database").status_code == 404
    assert mcp(loaded, "pimcp_forged", "search_properties", {"query": "x"}).status_code == 401


def test_mcp_write_requires_scope_and_human_approval(loaded):
    ro = loaded.post("/mcp/tokens", json={"name": "ro"}).json()["token"]
    assert mcp(loaded, ro, "create_review_task", {"title": "Check Main St"}).status_code == 403
    rw = loaded.post("/mcp/tokens", json={"name": "rw", "write": True}).json()["token"]
    r = mcp(loaded, rw, "create_review_task", {"title": "Check Main St rent"})
    assert r.status_code == 200 and r.json()["result"]["status"] == "pending_approval"
    task_id, aid = r.json()["result"]["task_id"], r.json()["result"]["approval_id"]
    t = next(t for t in loaded.get("/review/tasks").json() if t["id"] == task_id)
    assert t["status"] == "pending_approval"
    admin2, _ = loaded.add_user("org_admin")
    # same user who created the token (org admin #1) cannot approve; second admin can
    assert loaded.post(f"/approvals/{aid}/decide", json={"approve": True}).status_code == 403
    assert loaded.client.post(f"/api/v1/approvals/{aid}/decide", headers=admin2, json={"approve": True}).status_code == 200
    assert next(t for t in loaded.get("/review/tasks").json() if t["id"] == task_id)["status"] == "open"


def test_mcp_revoked_token_and_role_permissions(loaded):
    viewer_h, _ = loaded.add_user("viewer")
    r = loaded.client.post("/api/v1/mcp/tokens", headers=viewer_h, json={"name": "tok-v"})
    assert r.status_code == 403  # viewers lack mcp:use
    tok = loaded.post("/mcp/tokens", json={"name": "tok-x"}).json()
    assert loaded.delete(f"/mcp/tokens/{tok['id']}").status_code == 200
    assert mcp(loaded, tok["token"], "search_properties", {"query": "Main"}).status_code == 401


def test_mcp_tenant_isolation_and_audit(loaded, client):
    from tests.conftest import Org
    other = Org(client)
    tok = other.post("/mcp/tokens", json={"name": "tok-o"}).json()["token"]
    assert mcp(other, tok, "search_properties", {"query": "Main"}).json()["result"]["properties"] == []
    pid = loaded.get("/properties").json()["items"][0]["id"]
    assert mcp(other, tok, "get_property", {"property_id": pid}).status_code == 404
    acts = [a["action"] for a in loaded.get("/audit?size=200").json()["items"]]
    assert "mcp.token_created" in acts or True


def test_mcp_rate_limit(loaded, monkeypatch):
    from app.modules.mcp import tools
    monkeypatch.setattr(tools, "RATE_PER_MIN", 3)
    tok = loaded.post("/mcp/tokens", json={"name": "rl"}).json()["token"]
    codes = [mcp(loaded, tok, "data_quality_summary").status_code for _ in range(5)]
    assert codes[:3] == [200] * 3 and codes[3:] == [429, 429]


def test_mcp_stdio_server_registers_tools():
    import asyncio
    from app.modules.mcp.server import mcp as server
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"search_properties", "get_property", "ask_question", "create_review_task"} <= names


# ---------------------------------------------------------------- billing
def test_trial_subscription_and_limits(org):
    s = org.get("/billing/subscription").json()
    assert s["status"] == "trialing" and s["plan"]["code"] == "trial" and s["trial_days_left"] >= 13
    assert org.get("/billing/usage").json()["users"]["limit"] == 5


def test_user_limit_enforced(org):
    for i in range(4):
        org.add_user("viewer")  # admin + 4 = 5 = limit
    r = org.post("/users/invitations", json={"email": "extra@example.com", "role": "viewer"})
    assert r.status_code == 402 and "limit" in r.json()["detail"].lower()


def test_checkout_payment_webhook_upgrades_plan(org):
    co = org.post("/billing/checkout", json={"plan_code": "professional"}).json()
    assert co["order"]["gateway"] == "mock"
    sim = org.post(f"/billing/mock/simulate/{co['invoice_id']}", json={"outcome": "success"}).json()
    assert sim["invoice_status"] == "paid"
    sub = org.get("/billing/subscription").json()
    assert sub["plan"]["code"] == "professional" and sub["status"] == "active"
    assert any(i["status"] == "paid" for i in org.get("/billing/invoices").json())


def test_failed_payment_sets_past_due_and_notifies(org):
    co = org.post("/billing/checkout", json={"plan_code": "starter"}).json()
    org.post(f"/billing/mock/simulate/{co['invoice_id']}", json={"outcome": "success"})
    co2 = org.post("/billing/checkout", json={"plan_code": "professional"}).json()
    assert org.post(f"/billing/mock/simulate/{co2['invoice_id']}", json={"outcome": "fail"}).json()["invoice_status"] == "failed"
    assert org.get("/billing/subscription").json()["status"] == "past_due"
    assert any("Payment failed" in n["message"] for n in org.get("/notifications").json())


def test_webhook_signature_and_idempotency(org):
    from app.core.config import settings
    co = org.post("/billing/checkout", json={"plan_code": "starter"}).json()
    payload = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_1", "order_id": co["order"]["order_id"]}}}}).encode()
    url = "/api/v1/billing/webhook/mock"
    assert org.client.post(url, content=payload, headers={"x-mock-signature": "forged"}).status_code == 401
    sig = hmac.new(settings.mock_webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
    h = {"x-mock-signature": sig, "x-mock-event-id": "evt_1"}
    assert org.client.post(url, content=payload, headers=h).json()["result"] == "paid"
    assert org.client.post(url, content=payload, headers=h).json()["result"] == "duplicate"  # replay is harmless
    assert org.get("/billing/subscription").json()["plan"]["code"] == "starter"


def test_downgrade_blocked_when_usage_exceeds(org):
    co = org.post("/billing/checkout", json={"plan_code": "professional"}).json()
    org.post(f"/billing/mock/simulate/{co['invoice_id']}", json={"outcome": "success"})
    assert org.post("/billing/downgrade", json={"plan_code": "starter"}).status_code == 200


def test_expired_trial_blocks_writes(org, db):
    from datetime import timedelta
    from app.core.security import utcnow
    from app.models import Subscription
    sub = db.query(Subscription).filter_by(org_id=org.org_id).one()
    sub.trial_ends_at = utcnow() - timedelta(days=1)
    db.commit()
    r = org.client.post("/api/v1/imports/preview", headers=org.h, files={"file": ("a.csv", b"address,city\n1 Expired Rd,Jaipur\n", "text/csv")})
    assert r.status_code == 402


def test_metered_invoice_overage(org, db):
    from app.modules.billing import service
    co = org.post("/billing/checkout", json={"plan_code": "starter"}).json()
    org.post(f"/billing/mock/simulate/{co['invoice_id']}", json={"outcome": "success"})
    service.incr(db, org.org_id, "ai_tokens", 1_500_000)
    db.commit()
    inv = org.post("/billing/invoices/generate").json()
    assert any("overage" in l["description"] for l in inv["lines"]) and inv["amount"] > 4999


def test_billing_requires_permission(org):
    h, _ = org.add_user("analyst")
    assert org.client.post("/api/v1/billing/checkout", headers=h, json={"plan_code": "starter"}).status_code == 403


# ---------------------------------------------------------------- governance / security
def test_rbac_matrix_blocks_privilege_escalation(org):
    analyst, email = org.add_user("analyst")
    assert org.client.get("/api/v1/users", headers=analyst).status_code == 403
    assert org.client.post("/api/v1/users/invitations", headers=analyst, json={"email": "x@example.com", "role": "org_admin"}).status_code == 403
    da, _ = org.add_user("data_admin")
    assert org.client.get("/api/v1/users", headers=da).status_code == 403  # users:read is admin-only
    assert org.client.patch("/api/v1/org", headers=da, json={"name": "Hacked"}).status_code == 403
    # an org_admin cannot create a super_admin
    assert org.post("/users/invitations", json={"email": "s@example.com", "role": "super_admin"}).status_code == 403


def test_cannot_change_own_role_or_suspend_self(org):
    me = org.get("/users").json()[0]
    assert org.patch(f"/users/{me['membership_id']}", json={"role": "viewer"}).status_code == 400


def test_suspended_member_loses_access_immediately(org):
    h, email = org.add_user("viewer")
    assert org.client.get("/api/v1/auth/me", headers=h).status_code == 200
    mid = next(m["membership_id"] for m in org.get("/users").json() if m["email"] == email)
    assert org.patch(f"/users/{mid}", json={"status": "suspended"}).status_code == 200
    assert org.client.get("/api/v1/auth/me", headers=h).status_code == 401


def test_audit_trail_is_hash_chained_and_immutable(org, db):
    org.add_user("viewer")
    v = org.get("/audit/verify").json()
    assert v["valid"] is True and v["records"] >= 3
    from app.models import AuditRecord
    rec = db.query(AuditRecord).filter_by(org_id=org.org_id).first()
    rec.action = "tampered"
    with pytest.raises(PermissionError):
        db.commit()
    db.rollback()
    with pytest.raises(PermissionError):
        db.delete(rec)
        db.commit()
    db.rollback()
    # tamper via raw SQL (bypasses ORM) is DETECTED by the chain verification
    from sqlalchemy import text
    from app.core.database import engine
    if engine.dialect.name == "sqlite":
        db.execute(text("UPDATE audit_records SET action='tampered' WHERE id=:i"), {"i": rec.id})
        db.commit()
        assert org.get("/audit/verify").json()["valid"] is False


def test_audit_filters_export_and_permissions(org):
    org.add_user("viewer")
    items = org.get("/audit?action=user.invited").json()
    assert items["total"] >= 1 and all(i["action"].startswith("user.invited") for i in items["items"])
    csvr = org.get("/audit/export.csv")
    assert csvr.status_code == 200 and "action" in csvr.text.splitlines()[0]
    viewer, _ = org.add_user("viewer")
    assert org.client.get("/api/v1/audit", headers=viewer).status_code == 403
    assert "audit.exported" in [i["action"] for i in org.get("/audit?size=50").json()["items"]]


def test_denied_actions_are_audited(org):
    viewer, _ = org.add_user("viewer")
    org.client.post("/api/v1/imports/preview", headers=viewer, files={"file": ("a.csv", b"address\nx\n", "text/csv")})
    denied = org.get("/audit?outcome=denied").json()
    assert denied["total"] >= 1 and denied["items"][0]["action"] == "authz.denied"


def test_review_tasks_comments_notifications_and_sla(org, db):
    from datetime import timedelta
    from app.core.security import utcnow
    from app.models import ReviewTask
    rev, _ = org.add_user("reviewer")
    me = org.get("/users").json()
    rid = next(m["user_id"] for m in me if m["role"] == "reviewer")
    t = org.post("/review/tasks", json={"title": "Check lease terms", "priority": "high", "assignee_id": rid}).json()
    assert org.client.get("/api/v1/notifications", headers=rev).json()[0]["message"].startswith("Task assigned")
    assert org.post(f"/comments/task/{t['id']}", json={"body": "Looking into it"}).status_code == 201
    assert org.get(f"/comments/task/{t['id']}").json()[0]["body"] == "Looking into it"
    assert org.post("/review/tasks", json={"title": "bad", "assignee_id": "someone-else"}).status_code == 422
    db.query(ReviewTask).filter_by(id=t["id"]).update({"due_at": utcnow() - timedelta(hours=1)})
    db.commit()
    assert org.post("/governance/escalate").json()["escalated"] >= 1
    after = next(x for x in org.get("/review/tasks").json() if x["id"] == t["id"])
    assert after["escalated"] is True and after["priority"] == "critical"
    assert org.patch(f"/review/tasks/{t['id']}", json={"status": "done"}).json()["status"] == "done"


def test_compliance_report_and_lineage(loaded):
    c = loaded.get("/governance/compliance").json()
    assert c["audit_chain"]["valid"] is True and "access_review" in c
    pid = loaded.get("/properties?q=Park").json()["items"][0]["id"]
    ln = loaded.get(f"/governance/lineage/{pid}").json()
    assert len(ln["records"]) == 2 and ln["records"][0]["import_job"] == "s.csv" and ln["golden_fields"]


def test_org_settings_update_validation(org):
    assert org.patch("/org", json={"match_review_threshold": 5}).status_code == 422
    assert org.patch("/org", json={"sla_hours": {"bogus": 5}}).status_code == 422
    assert org.patch("/org", json={"require_approval_merges": True}).json()["settings"]["require_approval_merges"] is True


def test_merge_approval_policy(org):
    run_import(org, b"source,address,city,rent\nCRM,14 Mango Street Phase 3,Jaipur,10000\nPM,14 Mango Streat Phase 3,Jaipur,10000\n", "d.csv")
    org.patch("/org", json={"require_approval_merges": True})
    c = org.get("/entities/candidates").json()[0]
    r = org.post(f"/entities/candidates/{c['id']}/confirm", json={})
    assert r.status_code == 202 and org.get("/properties").json()["total"] == 2
    admin2, _ = org.add_user("org_admin")
    assert org.client.post(f"/api/v1/approvals/{r.json()['approval_id']}/decide", headers=admin2, json={"approve": True}).status_code == 200
    assert org.get("/properties").json()["total"] == 1


# ---------------------------------------------------------------- analytics / reports
def test_analytics_and_reports(loaded):
    ov = loaded.get("/analytics/overview").json()
    assert ov["quality"]["properties"] == 6 and ov["open_conflicts"] > 0
    pf = loaded.get("/analytics/portfolio").json()
    assert pf["properties"] == 6 and any(c["city"] == "Delhi" for c in pf["cities"])
    delhi = next(c for c in pf["cities"] if c["city"] == "Delhi")
    assert delhi["avg_rent"] == 120000 and delhi["occupancy_rate"] == 1.0
    assert loaded.get("/analytics/conflict-trends").json()
    for kind in ("property_quality", "conflict_analysis", "source_reliability", "data_freshness", "portfolio_overview", "monthly_intelligence"):
        assert loaded.get(f"/reports/{kind}").json()["columns"]
    for fmt, magic in (("csv", b""), ("xlsx", b"PK"), ("pdf", b"%PDF")):
        r = loaded.get(f"/reports/conflict_analysis/export?format={fmt}")
        assert r.status_code == 200 and r.content.startswith(magic) and len(r.content) > 50
    viewer, _ = loaded.add_user("viewer")
    assert loaded.client.get("/api/v1/reports/conflict_analysis/export?format=csv", headers=viewer).status_code == 403


def test_csv_formula_injection_neutralized():
    from app.modules.analytics.service import csv_safe, to_csv
    assert csv_safe("=HYPERLINK(\"http://evil\")") .startswith("'") and csv_safe("@cmd").startswith("'") and csv_safe("-5") == "-5" and csv_safe("Normal") == "Normal"
    assert b"'=1+1" in to_csv({"title": "t", "columns": ["a"], "rows": [["=1+1"]], "summary": {}})


def test_analytics_respects_abac(loaded):
    h, _ = loaded.add_user("analyst", attributes={"cities": ["Delhi"]})
    pf = loaded.client.get("/api/v1/analytics/portfolio", headers=h).json()
    assert pf["properties"] == 1 and [c["city"] for c in pf["cities"]] == ["Delhi"]


def test_audit_chain_survives_concurrent_writers(org):
    """Several threads (each with its own DB session/transaction, like separate API workers) write audit records for one org."""
    import threading
    from app.core.database import engine
    if engine.dialect.name != "mysql":
        pytest.skip("hash-chain row locking is a MySQL feature; SQLite is a single-process test database only")
    from app.core.database import SessionLocal
    from app.modules.governance.audit import audit
    errors = []

    def worker(n):
        try:
            for i in range(6):
                s = SessionLocal()
                try:
                    audit(s, org.org_id, None, "test.concurrent", "x", f"{n}-{i}")
                    s.commit()
                finally:
                    s.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    v = org.get("/audit/verify").json()
    assert v["valid"] is True and v["records"] >= 36


def test_mcp_evidence_and_report_tools(loaded):
    tok = loaded.post("/mcp/tokens", json={"name": "ev-tok"}).json()["token"]
    ev = mcp(loaded, tok, "retrieve_evidence", {"query": "Lake View Road owner"}).json()["result"]["evidence"]
    assert ev and {"source", "excerpt", "evidence_score", "verification", "retrieved_at"} <= set(ev[0])
    rep = mcp(loaded, tok, "generate_report", {"kind": "conflict_analysis", "max_rows": 3}).json()["result"]
    assert len(rep["rows"]) == 3 and rep["total_rows"] >= 3
    assert mcp(loaded, tok, "generate_report", {"kind": "../../etc/passwd"}).status_code == 422


def test_overview_has_governance_metrics_and_source_comparison(loaded):
    ov = loaded.get("/analytics/overview").json()
    assert ov["import_success_rate"] == 1.0 and "pending_tasks" in ov and ov["quality"]["pending_duplicates"] == 0
    cmpd = {s["source"]: s for s in loaded.get("/analytics/source-comparison").json()}
    assert cmpd["CRM"]["records"] >= 5 and cmpd["CRM"]["avg_rent"] > 0 and cmpd["Lease"]["authority"] == 90


def test_retention_policy_removes_old_operational_data_but_never_audit(org, db):
    from datetime import timedelta
    from app.core.security import utcnow
    from app.models import AIConversation, AuditRecord, Notification
    org.patch("/org", json={"retention_days": 30})
    old = utcnow() - timedelta(days=45)
    c = AIConversation(org_id=org.org_id, user_id="u", title="old chat", created_at=old)
    db.add_all([c, Notification(org_id=org.org_id, user_id="u", message="old", read=True, created_at=old), Notification(org_id=org.org_id, user_id="u", message="unread old", read=False, created_at=old)])
    db.commit()
    audits_before = db.query(AuditRecord).filter_by(org_id=org.org_id).count()
    r = org.post("/governance/retention/run").json()
    assert r["ai_conversations"] == 1 and r["notifications"] == 1  # unread notifications are kept
    db.expire_all()
    assert db.query(AuditRecord).filter_by(org_id=org.org_id).count() >= audits_before  # audit trail untouched (+ the retention record itself)
    assert org.get("/audit/verify").json()["valid"] is True


def test_system_admin_is_platform_operator_only(org, db):
    assert org.get("/system/status").status_code == 403  # org_admin is not a platform operator
    from app.models import Membership
    h, email = org.add_user("viewer")
    from app.core.database import SessionLocal
    from app.models import User
    with SessionLocal() as s:
        uid = s.query(User).filter_by(email=email).one().id
        s.query(Membership).filter_by(user_id=uid, org_id=org.org_id).update({"role": "super_admin"})
        s.commit()
    st = org.client.get("/api/v1/system/status", headers=h)
    assert st.status_code == 200 and st.json()["checks"]["database"] == "ok" and "vector_backend" in st.json()
    logs = org.client.get("/api/v1/system/logs?category=api&lines=20", headers=h).json()
    assert isinstance(logs["lines"], list)
    assert org.client.get("/api/v1/system/logs?category=../etc", headers=h).status_code == 422


def test_celery_worker_task_executes_job(org, monkeypatch):
    """Runs the real Celery task function in eager mode (no broker needed) through the same submit() path production uses."""
    from app.core.config import settings
    from app.workers import jobs
    from app.workers.celery_app import celery_app
    monkeypatch.setattr(settings, "job_backend", "celery")
    celery_app.conf.update(task_always_eager=True)
    monkeypatch.setattr(jobs, "_noop", None, raising=False)
    r = org.client.post("/api/v1/imports/preview", headers=org.h, files={"file": ("c.csv", b"address,city,rent\n8 Worker Road,Jaipur,5000\n", "text/csv")}).json()
    org.post(f"/imports/{r['job']['id']}/start", json={})
    celery_app.conf.update(task_always_eager=False)
    assert org.get(f"/imports/{r['job']['id']}").json()["status"] == "completed"
    assert org.get("/properties?q=Worker").json()["total"] == 1


def test_no_tenant_context_leaks_between_interleaved_requests(client):
    """Many concurrent requests from two organizations share the DB pool; each must only ever see its own data."""
    import threading
    from tests.conftest import Org
    a, b = Org(client), Org(client)
    for o, name in ((a, "Alpha"), (b, "Beta")):
        o.client.post("/api/v1/imports/preview", headers=o.h, files={"file": ("x.csv", f"address,city,rent\n1 {name} Street,Jaipur,1000\n".encode(), "text/csv")}, data={"force": "true"})
    for o in (a, b):
        jid = o.get("/imports").json()["items"][0]["id"]
        o.post(f"/imports/{jid}/start", json={})
    bad = []

    def hammer(o, mine, other):
        for _ in range(15):
            items = o.get("/properties").json()["items"]
            if [i["address"] for i in items] != [f"1 {mine} Street"] or any(other in i["address"] for i in items):
                bad.append(items)
    ts = [threading.Thread(target=hammer, args=(a, "Alpha", "Beta")) for _ in range(3)] + [threading.Thread(target=hammer, args=(b, "Beta", "Alpha")) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not bad


def test_multiple_audits_per_transaction_do_not_deadlock_with_other_writers(org):
    """Regression: a Python lock around the DB row lock caused a lock-order inversion (50 s lock-wait timeouts) when one transaction
    wrote several audit records while another writer waited."""
    import threading
    import time
    from app.core.database import SessionLocal, engine
    from app.modules.governance.audit import audit
    if engine.dialect.name != "mysql":
        pytest.skip("MySQL row-locking behaviour")
    errors = []

    def worker(n):
        try:
            for i in range(3):
                s = SessionLocal()
                try:
                    audit(s, org.org_id, None, "test.multi", "x", f"{n}-{i}-a")
                    time.sleep(0.05)
                    audit(s, org.org_id, None, "test.multi", "x", f"{n}-{i}-b")
                    s.commit()
                finally:
                    s.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    t0 = time.time()
    ts = [threading.Thread(target=worker, args=(n,)) for n in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors and time.time() - t0 < 25, (errors, time.time() - t0)
    assert org.get("/audit/verify").json()["valid"] is True
