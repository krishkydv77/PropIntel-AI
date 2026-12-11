"""End-to-end smoke test against a RUNNING server (uses the demo seed). Usage: python scripts/e2e_check.py [http://localhost:8000]
Walks through every major feature through the public HTTP API and prints PASS/FAIL per step."""
import json
import sys

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
PW = "Demo-Passw0rd!"
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def login(c, who):
    r = c.post(f"{BASE}/api/v1/auth/login", json={"email": f"{who}@demo.example.com", "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


with httpx.Client(timeout=60) as c:
    check("health", c.get(BASE + "/health").json()["status"] == "ok")
    check("ready (db + vector store)", c.get(BASE + "/ready").json()["status"] == "ready")
    check("frontend served", "PropIntel" in c.get(BASE + "/").text)
    admin, reviewer, analyst, viewer = (login(c, w) for w in ("admin", "reviewer", "analyst", "viewer"))
    g = lambda p, h=admin, **kw: c.get(BASE + "/api/v1" + p, headers=h, **kw)
    p = lambda p_, h=admin, **kw: c.post(BASE + "/api/v1" + p_, headers=h, **kw)
    props = g("/properties?size=50").json()
    check("sample data: 6 properties", props["total"] >= 6, props["total"])
    confs = g("/conflicts?size=50").json()["items"]
    check("conflicts detected", len(confs) >= 3, len(confs))
    check("viewer cannot resolve", p("/conflicts/" + confs[0]["id"] + "/resolve", viewer, json={"record_id": "x", "note": "nope nope"}).status_code == 403)
    hi = next((x for x in confs if x["severity"] in ("high", "critical") and x["status"] == "open"), None)
    if hi:
        r = p(f"/conflicts/{hi['id']}/resolve", analyst if False else admin, json={"record_id": hi["recommendation"]["suggested_record_id"], "note": "verified against lease"})
        check("high-severity resolution requires approval", r.status_code == 202, r.text)
        aid = r.json().get("approval_id")
        check("self-approval blocked", p(f"/approvals/{aid}/decide", admin, json={"approve": True}).status_code == 403)
        check("second person approves", p(f"/approvals/{aid}/decide", reviewer, json={"approve": True}).status_code == 200)
    ans = p("/rag/ask", json={"question": "Who is the owner of 44 Lake View Road?"}).json()
    check("RAG answer has citations", len(ans["citations"]) > 0 and ans["mode"] in ("llm", "extractive"), ans["mode"])
    check("RAG refuses unknown", p("/rag/ask", json={"question": "market value of Eiffel Tower penthouse in Paris"}).json()["mode"] == "insufficient")
    run = p("/agents/data_quality/run", json={"params": {}}).json()
    check("agent run completes", run["status"] == "completed", run.get("error"))
    check("audit chain intact", g("/audit/verify").json()["valid"] is True)
    check("report export xlsx", g("/reports/conflict_analysis/export?format=xlsx").content[:2] == b"PK")
    check("MCP tool call", p("/mcp/call", json={"tool": "data_quality_summary", "arguments": {}}).status_code == 200)
    check("billing subscription", g("/billing/subscription").json()["status"] in ("trialing", "active"))
    check("metrics endpoint", "propintel_http_requests_total" in c.get(BASE + "/metrics").text)
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
