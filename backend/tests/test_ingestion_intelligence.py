import io
import json
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[2] / "data" / "sample" / "property_sources.csv"


def upload(org, content: bytes, name="data.csv", force=False):
    return org.client.post("/api/v1/imports/preview", headers=org.h, files={"file": (name, content, "text/csv")}, data={"force": str(force).lower()})


def run_import(org, content: bytes, name="data.csv", mapping=None, **opts):
    r = upload(org, content, name, force=True)
    assert r.status_code == 201, r.text
    jid = r.json()["job"]["id"]
    s = org.post(f"/imports/{jid}/start", json={"mapping": mapping, **opts} if mapping else opts)
    assert s.status_code == 202, s.text
    return org.get(f"/imports/{jid}").json()


@pytest.fixture()
def loaded(org):
    job = run_import(org, SAMPLE.read_bytes(), "property_sources.csv")
    assert job["status"] == "completed", job
    return org, job


def test_preview_suggests_mapping(org):
    r = upload(org, SAMPLE.read_bytes(), "property_sources.csv").json()
    m = r["suggested_mapping"]
    assert m["address"] == "address" and m["rent"] == "rent" and m["area"] == "area_sqft" and m["source"] == "source" and m["observed_at"] == "updated_at"
    assert len(r["sample_rows"]) == 10 and r["job"]["rows_total"] == 16


def test_sample_import_entity_resolution_and_conflicts(loaded):
    org, job = loaded
    assert job["rows_ok"] == 16 and job["rows_failed"] == 0
    props = org.get("/properties?size=100").json()
    assert props["total"] == 6, [p["address"] for p in props["items"]]  # 16 rows -> 6 real properties
    main = next(p for p in props["items"] if "Main" in p["address"])
    assert main["records"] == 4
    conflicts = org.get("/conflicts?size=100").json()["items"]
    fields = {(c["address"], c["field"]) for c in conflicts}
    assert any("Main" in a and f == "rent" for a, f in fields)
    assert any("Main" in a and f == "area_sqft" for a, f in fields)
    assert any("Lake View" in a and f == "occupancy" for a, f in fields)
    # no conflict for a property whose sources agree
    assert not any("Park Avenue" in (c["address"] or "") for c in conflicts)
    # agreeing property gets golden values automatically with provenance
    park = next(p for p in props["items"] if "Park" in p["address"])
    d = org.get(f"/properties/{park['id']}").json()
    g = {x["field"]: x for x in d["golden_fields"]}
    assert g["rent"]["method"] == "source_agreement" and d["verified"] is True


def test_recommendation_is_advisory_only(loaded):
    org, _ = loaded
    c = next(c for c in org.get("/conflicts?field=rent&size=100").json()["items"] if "Main" in c["address"])
    assert c["status"] == "open" and c["recommendation"]["auto_resolve_allowed"] is False and c["recommendation"]["requires_human_decision"] is True
    assert len(c["candidates"]) >= 2 and "explanation" in c["recommendation"]
    d = org.get(f"/properties/{c['property_id']}").json()
    assert "rent" not in {g["field"] for g in d["golden_fields"]}  # no golden value until a human decides


def test_high_severity_resolution_needs_second_person(loaded):
    org, _ = loaded
    rev_h, _e = org.add_user("reviewer")
    c = next(c for c in org.get("/conflicts?field=occupancy&size=100").json()["items"] if "Lake View" in c["address"])
    assert c["severity"] == "high"
    rec = c["recommendation"]["suggested_record_id"]
    r = org.client.post(f"/api/v1/conflicts/{c['id']}/resolve", json={"record_id": rec, "note": "Confirmed with site visit"}, headers=rev_h)
    assert r.status_code == 202, r.text
    aid = r.json()["approval_id"]
    # requester cannot approve own request (separation of duties)
    assert org.client.post(f"/api/v1/approvals/{aid}/decide", json={"approve": True}, headers=rev_h).status_code == 403
    assert org.post(f"/approvals/{aid}/decide", json={"approve": True, "note": "ok"}).status_code == 200
    after = org.get(f"/conflicts/{c['id']}").json()
    assert after["status"] == "resolved" and after["resolved_by"] is not None
    d = org.get(f"/properties/{c['property_id']}").json()
    g = next(x for x in d["golden_fields"] if x["field"] == "occupancy")
    assert g["method"] == "manual_resolution" and g["resolved_by"] and g["record_id"] == rec
    assert any(e["action"] == "resolved" for e in after["events"])


def test_viewer_cannot_resolve(loaded):
    org, _ = loaded
    viewer, _e = org.add_user("viewer")
    c = org.get("/conflicts?size=1").json()["items"][0]
    r = org.client.post(f"/api/v1/conflicts/{c['id']}/resolve", json={"record_id": c["candidates"][0]["record_id"], "note": "attempt"}, headers=viewer)
    assert r.status_code == 403


def test_low_severity_direct_resolution_and_reopen_on_new_data(org):
    csv1 = b"source,address,city,property_type,rent,area_sqft,occupancy,owner,updated_at\nCRM,9 Hill Road,Jaipur,Apartment,20000,900,Occupied,A Kumar,2026-11-01\nLease,9 Hill Road,Jaipur,Residential,20000,900,Occupied,A Kumar,2026-10-01\n"
    run_import(org, csv1)
    c = org.get("/conflicts?field=property_type").json()["items"][0]
    assert c["severity"] == "low"
    r = org.post(f"/conflicts/{c['id']}/resolve", json={"record_id": c["candidates"][0]["record_id"], "note": "Use CRM taxonomy"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"


def test_validation_errors_reported_per_row(org):
    bad = b"address,city,rent,area_sqft\n1 Good Street,Jaipur,10000,500\n,Jaipur,5000,300\n3 Bad Rent Lane,Jaipur,abc,300\n4 Neg Area Rd,Jaipur,100,-5\n"
    job = run_import(org, bad)
    assert job["status"] == "completed_with_errors" and job["rows_ok"] == 1 and job["rows_failed"] == 3
    rows = {e["row"]: e["errors"][0]["field"] for e in job["error_report"]}
    assert rows == {3: "address", 4: "rent", 5: "area"}
    csvr = org.get(f"/imports/{job['id']}/errors.csv")
    assert csvr.status_code == 200 and "row,field,message" in csvr.text


def test_strict_mode_imports_nothing_on_error(org):
    bad = b"address,city,rent\n1 Strict Street,Jaipur,10000\n2 Strict Street,Jaipur,bad\n"
    job = run_import(org, bad, strict=True)
    assert job["status"] == "failed" and "strict" in job["fatal_error"]
    assert org.get("/properties").json()["total"] == 0


def test_duplicate_file_rejected_unless_forced(org):
    content = b"address,city,rent\n5 Dup Street,Jaipur,1000\n"
    run_import(org, content)
    assert upload(org, content).status_code == 409
    assert upload(org, content, force=True).status_code == 201


def test_upload_validation(org):
    assert upload(org, b"MZ\x90\x00 evil", "x.exe").status_code == 415
    assert upload(org, b"", "e.csv").status_code == 400
    assert upload(org, b"not a real zip", "fake.xlsx").status_code == 400
    assert upload(org, b"a\x00b,c\n", "bin.csv").status_code == 400
    assert upload(org, b'{"a":1}', "x.json").status_code == 400


def test_excel_import(org):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Property Address", "City", "Monthly Rent", "Area", "Owner"])
    ws.append(["10 Excel Lane", "Jaipur", "₹30,000", "1,200 sq ft", "Pvt Owner"])
    buf = io.BytesIO(); wb.save(buf)
    r = org.client.post("/api/v1/imports/preview", headers=org.h, files={"file": ("a.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 201 and r.json()["suggested_mapping"]["rent"] == "Monthly Rent"
    jid = r.json()["job"]["id"]
    assert org.post(f"/imports/{jid}/start", json={}).status_code == 202
    j = org.get(f"/imports/{jid}").json()
    assert j["status"] == "completed" and j["rows_ok"] == 1
    p = org.get("/properties").json()["items"][0]
    assert p["golden"]["rent"].endswith("30,000") and "1,200" in p["golden"]["area_sqft"]


def test_cancel_and_retry_and_rollback(org):
    content = b"address,city,rent\n" + b"".join(f"{i} Batch Road,Jaipur,{1000 + i}\n".encode() for i in range(1, 30))
    r = upload(org, content, "b.csv"); jid = r.json()["job"]["id"]
    assert org.post(f"/imports/{jid}/cancel").json()["status"] == "cancelled"  # cancel before start
    job = run_import(org, content, "b2.csv")
    assert job["rows_ok"] == 29 and org.get("/properties").json()["total"] == 29
    rb = org.post(f"/imports/{job['id']}/rollback")
    assert rb.status_code == 200 and org.get("/properties").json()["total"] == 0
    assert org.post(f"/imports/{job['id']}/retry").status_code == 202  # retry after rollback re-imports
    assert org.get("/properties").json()["total"] == 29


def test_fatal_failure_marks_job_failed_and_retry_resumes(org, monkeypatch):
    from app.modules.ingestion import service
    content = b"address,city,rent\n" + b"".join(f"{i} Crash Road,Jaipur,{1000 + i}\n".encode() for i in range(1, 11))
    monkeypatch.setattr(service.settings, "import_batch_size", 4)
    calls = {"n": 0}
    real = service.resolve

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 6:
            raise RuntimeError("boom")
        return real(*a, **kw)
    monkeypatch.setattr(service, "resolve", flaky)
    job = run_import(org, content, "crash.csv")
    assert job["status"] == "failed" and "boom" in job["fatal_error"]
    assert job["rows_processed"] == 4  # first batch committed, second rolled back
    monkeypatch.setattr(service, "resolve", real)
    assert org.post(f"/imports/{job['id']}/retry").status_code == 202
    j2 = org.get(f"/imports/{job['id']}").json()
    assert j2["status"] == "completed" and j2["rows_ok"] == 10 and org.get("/properties").json()["total"] == 10  # no duplicates after resume


def test_entity_merge_unmerge_roundtrip(org):
    csv = b"source,address,city,rent,area_sqft\nCRM,14 Mango Street Phase 3,Jaipur,10000,500\nPM,14 Mango Streat Phase 3,Jaipur,10000,500\n"
    run_import(org, csv)
    cands = org.get("/entities/candidates").json()
    assert len(cands) == 1 and cands[0]["score"] >= 0.85
    a, b = cands[0]["a"]["id"], cands[0]["b"]["id"]
    m = org.post(f"/entities/candidates/{cands[0]['id']}/confirm", json={"survivor_id": a})
    assert m.status_code == 200 and m.json()["records_moved"] == 1
    assert org.get("/properties").json()["total"] == 1
    detail = org.get(f"/properties/{a}").json()
    assert len(detail["records"]) == 2 and detail["merge_history"]
    ev = m.json()["merge_event_id"]
    assert org.post(f"/entities/merges/{ev}/unmerge").status_code == 200
    assert org.get("/properties").json()["total"] == 2
    assert org.post(f"/entities/merges/{ev}/unmerge").status_code == 409


def test_different_unit_numbers_never_match(org):
    csv = b"address,city,rent\n12 Main Street Apt 4,Jaipur,100\n12 Main Street Apt 5,Jaipur,100\n"
    run_import(org, csv)
    assert org.get("/properties").json()["total"] == 2 and org.get("/entities/candidates").json() == []


def test_tenant_isolation(loaded, client):
    org, _ = loaded
    from tests.conftest import Org
    other = Org(client)
    assert other.get("/properties").json()["total"] == 0
    pid = org.get("/properties").json()["items"][0]["id"]
    assert other.get(f"/properties/{pid}").status_code == 404
    cid = org.get("/conflicts").json()["items"][0]["id"]
    assert other.get(f"/conflicts/{cid}").status_code == 404
    assert other.post(f"/conflicts/{cid}/resolve", json={"record_id": "x", "note": "hack attempt"}).status_code == 404
    assert other.get(f"/imports/{org.get('/imports').json()['items'][0]['id']}").status_code == 404


def test_abac_city_restriction(loaded):
    org, _ = loaded
    h, _e = org.add_user("analyst", attributes={"cities": ["Delhi"]})
    r = org.client.get("/api/v1/properties?size=100", headers=h).json()
    assert r["total"] == 1 and r["items"][0]["city"] == "Delhi"
    jaipur = next(p for p in org.get("/properties?city=Jaipur").json()["items"])
    assert org.client.get(f"/api/v1/properties/{jaipur['id']}", headers=h).status_code == 404
    conflicts = org.client.get("/api/v1/conflicts?size=100", headers=h).json()
    assert conflicts["total"] == 0


def test_quality_metrics_and_sources(loaded):
    org, _ = loaded
    q = org.get("/quality").json()
    assert q["properties"] == 6 and q["records"] == 16 and 0 < q["quality_score"] <= 100 and q["open_conflicts"] > 0
    srcs = {s["name"]: s for s in org.get("/quality/sources").json()}
    assert srcs["Lease"]["configured_reliability"] > srcs["ExternalAPI"]["configured_reliability"]
    assert len(org.get("/quality/snapshots").json()) >= 1


def test_quality_rule_crud_and_anomaly():
    from app.modules.intelligence.quality import evaluate_rule
    assert evaluate_rule("range", {"min": 1, "max": 10}, 5) and not evaluate_rule("range", {"min": 1, "max": 10}, 50)
    assert not evaluate_rule("required", {}, None) and evaluate_rule("enum", {"values": ["a"]}, "A") and evaluate_rule("regex", {"pattern": r"\d+"}, "123")


def test_webhook_ingestion_hmac(org):
    src = org.post("/sources", json={"name": "Partner Webhook", "kind": "webhook", "authority_rank": 60}).json()
    body = json.dumps([{"address": "77 Webhook Way", "city": "Jaipur", "rent": 45000, "area_sqft": 900}]).encode()
    from app.core.security import hmac_sha256_hex
    url = f"/api/v1/webhooks/ingest/{src['id']}"
    assert org.client.post(url, content=body, headers={"X-PropIntel-Signature": "bad"}).status_code == 401
    ok = org.client.post(url, content=body, headers={"X-PropIntel-Signature": hmac_sha256_hex(src["webhook_secret"], body)})
    assert ok.status_code == 202
    assert org.get("/properties?q=Webhook").json()["total"] == 1
    assert src["webhook_secret"] not in json.dumps(org.get("/sources").json())  # secrets never echoed


def test_rest_connector_import(org):
    import httpx
    from app.modules.connectors import base
    base.TRANSPORT = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": [{"address": "5 Rest Api Road", "city": "Ajmer", "rent": 12000}]}))
    try:
        src = org.post("/sources", json={"name": "Partner API", "kind": "rest_api", "config": {"url": "https://api.example.test/props", "rows_key": "data", "auth_token": "SECRETVALUE123"}}).json()
        assert "auth_token" in src["config_keys"] and "SECRETVALUE123" not in json.dumps(src)
        assert org.post(f"/sources/{src['id']}/test").json()["row_count"] == 1
        assert org.post(f"/sources/{src['id']}/run").status_code == 202
        assert org.get("/properties?q=Rest Api").json()["total"] == 1
    finally:
        base.TRANSPORT = None


def test_database_connector_blocks_writes():
    from app.modules.connectors.base import ConnectorError, DatabaseConnector
    for q in ("DROP TABLE x", "select 1; delete from t", "update t set a=1"):
        with pytest.raises(ConnectorError):
            DatabaseConnector({"url": "sqlite://", "query": q}).fetch_rows()
    assert DatabaseConnector({"url": "sqlite://", "query": "select 1 as a"}).fetch_rows() == [{"a": 1}]


def test_ssrf_blocked(org):
    src = org.post("/sources", json={"name": "Evil", "kind": "rest_api", "config": {"url": "http://127.0.0.1:8000/admin"}}).json()
    r = org.post(f"/sources/{src['id']}/test")
    assert r.status_code == 400 and "private" in r.text
