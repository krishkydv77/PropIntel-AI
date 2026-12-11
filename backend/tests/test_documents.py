import pytest

from tests.pdfs import LEASE, digital_pdf, scanned_pdf
from tests.test_ingestion_intelligence import SAMPLE, run_import


def upload_doc(org, content, name="lease.pdf", **data):
    return org.client.post("/api/v1/documents", headers=org.h, files={"file": (name, content, "application/pdf")}, data=data)


def test_digital_pdf_extraction_with_evidence(org):
    r = upload_doc(org, digital_pdf(LEASE))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["doc_type"] == "lease" and d["pages"] == 1 and d["ocr_used"] is False
    ex = {e["field"]: e for e in d["extractions"]}
    assert ex["monthly_rent"]["value"] == "25000" and ex["monthly_rent"]["status"] == "valid" and ex["monthly_rent"]["page"] == 1
    assert ex["area_sqft"]["value"] == "1080.0" and ex["lease_start"]["value"] == "2026-10-01" and ex["lease_end"]["value"] == "2027-09-30"
    assert "Monthly Rent" in ex["monthly_rent"]["evidence"]  # source text kept as evidence
    assert ex["owner"]["value"] == "Raj Sharma"


def test_invalid_dates_flagged(org):
    bad = "LEASE AGREEMENT\nProperty: 1 Test Road, Jaipur\nMonthly Rent: 10,000\nLease Start: 01 October 2026\nLease End: 01 January 2026\n"
    d = upload_doc(org, digital_pdf(bad)).json()
    ex = {e["field"]: e for e in d["extractions"]}
    assert ex["lease_end"]["status"] == "invalid" and "after" in ex["lease_end"]["message"]


def test_ocr_for_scanned_pdf_is_unverified_until_human_verifies(org):
    pytest.importorskip("pytesseract")
    from app.modules.documents.service import ocr_available
    if not ocr_available():
        pytest.skip("tesseract not installed")
    d = upload_doc(org, scanned_pdf("LEASE AGREEMENT\nProperty: 9 Scan Street, Jaipur\nMonthly Rent: 31,500\nArea: 900 sqft\nLease Start: 01 January 2027\nLease End: 31 December 2027")).json()
    assert d["ocr_used"] is True
    rent = next(e for e in d["extractions"] if e["field"] == "monthly_rent")
    assert rent["value"] == "31500" and rent["status"] == "unverified" and rent["confidence"] < 0.9
    # OCR output cannot be published until verified
    prop = org.post("/imports/preview", files=None) if False else None
    run_import(org, b"address,city,rent\n9 Scan Street,Jaipur,30000\n")
    pid = org.get("/properties").json()["items"][0]["id"]
    org.patch(f"/documents/{d['id']}", json={"property_id": pid})
    assert org.post(f"/documents/{d['id']}/publish").status_code == 409
    assert org.post(f"/documents/extractions/{rent['id']}/verify").json()["status"] == "verified"
    assert org.post(f"/documents/{d['id']}/publish").status_code == 201


def test_manual_correction_and_validation(org):
    d = upload_doc(org, digital_pdf(LEASE)).json()
    rent = next(e for e in d["extractions"] if e["field"] == "monthly_rent")
    assert org.post(f"/documents/extractions/{rent['id']}/correct", json={"value": "not-a-number"}).status_code == 422
    r = org.post(f"/documents/extractions/{rent['id']}/correct", json={"value": "26,000"}).json()
    assert r["value"] == "26000" and r["status"] == "verified" and r["original_value"] == "25000"
    again = org.post(f"/documents/{d['id']}/reprocess").json()
    assert next(e for e in again["extractions"] if e["field"] == "monthly_rent")["value"] == "26000"  # verified value survives reprocess


def test_document_upload_validation(org):
    assert upload_doc(org, b"%PDF-1.4 fake", "x.exe").status_code == 415
    assert upload_doc(org, b"not a pdf at all", "x.pdf").status_code == 400
    assert upload_doc(org, b"", "x.pdf").status_code == 400


def test_versions_and_duplicate_detection(org):
    content = digital_pdf(LEASE)
    d = upload_doc(org, content).json()
    same = org.client.post(f"/api/v1/documents/{d['id']}/versions", headers=org.h, files={"file": ("l.pdf", content, "application/pdf")})
    assert same.status_code == 409
    newer = org.client.post(f"/api/v1/documents/{d['id']}/versions", headers=org.h, files={"file": ("l.pdf", digital_pdf(LEASE.replace("25,000", "27,500")), "application/pdf")})
    assert newer.status_code == 201 and newer.json()["version"] == 2
    assert next(e for e in newer.json()["extractions"] if e["field"] == "monthly_rent")["value"] == "27500"
    assert len(newer.json()["versions"]) == 2


def test_property_suggestion_and_publish_creates_lease_evidence(org):
    run_import(org, SAMPLE.read_bytes(), "s.csv")
    d = upload_doc(org, digital_pdf(LEASE)).json()
    sug = d["suggested_property"]
    assert sug and "Main" in sug["address"]
    assert org.patch(f"/documents/{d['id']}", json={"property_id": sug["property_id"]}).status_code == 200
    pub = org.post(f"/documents/{d['id']}/publish")
    assert pub.status_code == 201
    detail = org.get(f"/properties/{sug['property_id']}").json()
    assert any(r["document_id"] == d["id"] for r in detail["records"])
    lineage = org.get(f"/governance/lineage/{sug['property_id']}").json()
    assert any(r["document_id"] == d["id"] for r in lineage["records"])


def test_document_tenant_isolation_and_download(org, client):
    from tests.conftest import Org
    d = upload_doc(org, digital_pdf(LEASE)).json()
    other = Org(client)
    assert other.get(f"/documents/{d['id']}").status_code == 404
    assert other.get(f"/documents/{d['id']}/file").status_code == 404
    ok = org.get(f"/documents/{d['id']}/file")
    assert ok.status_code == 200 and ok.content.startswith(b"%PDF")


def test_deletion_requires_approval_then_removes_everything(org):
    d = upload_doc(org, digital_pdf(LEASE)).json()
    reviewer, _ = org.add_user("reviewer")
    admin2, _ = org.add_user("org_admin")
    r = org.client.post("/api/v1/governance/deletions", headers=admin2, json={"target_type": "document", "target_id": d["id"], "reason": "Uploaded by mistake"})
    assert r.status_code == 202 and r.json()["status"] == "pending_approval"
    assert org.get(f"/documents/{d['id']}").status_code == 200  # not deleted yet
    assert org.post(f"/approvals/{r.json()['approval_id']}/decide", json={"approve": True}).status_code == 200
    assert org.get(f"/documents/{d['id']}").status_code == 404
    # vectors gone too
    from app.modules.rag.vectorstore import get_vector_store
    from app.core.database import SessionLocal
    from app.models import Chunk
    with SessionLocal() as db:
        assert db.query(Chunk).filter_by(document_id=d["id"]).count() == 0


def test_pydantic_schema_validation_of_extracted_sets():
    from app.modules.documents.schemas import validate_set
    assert validate_set("lease", {"monthly_rent": "25000", "area_sqft": "1080.0", "lease_start": "2026-10-01", "lease_end": "2027-09-30"}) == {}
    assert "lease_end" in str(validate_set("lease", {"lease_start": "2026-10-01", "lease_end": "2026-01-01"})) or "__root__" in validate_set("lease", {"lease_start": "2026-10-01", "lease_end": "2026-01-01"})
    assert "monthly_rent" in validate_set("lease", {"monthly_rent": "-5"})
    assert "area_sqft" in validate_set("lease", {"area_sqft": "3"})
    assert "amount" in validate_set("invoice", {"amount": "0"})
    assert validate_set("unknown", {"x": "y"}) == {}


def test_invoice_extraction_end_to_end(org):
    inv = "INVOICE\nInvoice No: INV-2026-044\nDate: 05 November 2026\nProperty: 12 Main Street Apt 4, Jaipur\nTotal Due: Rs. 18,500\nGST invoice number above"
    d = upload_doc(org, digital_pdf(inv)).json()
    assert d["doc_type"] == "invoice"
    ex = {e["field"]: e for e in d["extractions"]}
    assert ex["invoice_number"]["value"] == "INV-2026-044" and ex["amount"]["value"] == "18500" and ex["invoice_date"]["value"] == "2026-11-05"


def test_published_lease_becomes_best_evidence_and_candidates_list_all_supporters(org):
    run_import(org, SAMPLE.read_bytes(), "s.csv")
    d = upload_doc(org, digital_pdf(LEASE)).json()
    pid = d["suggested_property"]["property_id"]
    org.patch(f"/documents/{d['id']}", json={"property_id": pid})
    assert org.post(f"/documents/{d['id']}/publish").status_code == 201
    rent = next(c for c in org.get(f"/conflicts?property_id={pid}&field=rent").json()["items"])
    by_value = {c["display"]: c for c in rent["candidates"]}
    top = by_value["INR 25,000"]
    assert "Document: lease" in top["supporting_sources"] and top["support_count"] >= 2   # corroborated by the signed lease
    assert top["source_name"] == "Document: lease" and top["document_page"] == 1             # provenance points at the document page
    assert rent["recommendation"]["suggested_record_id"] == top["record_id"] and "supported by" in rent["recommendation"]["explanation"]
    assert rent["recommendation"]["auto_resolve_allowed"] is False
