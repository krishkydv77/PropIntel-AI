import json

import httpx
import pytest

from tests.pdfs import LEASE, digital_pdf
from tests.test_ingestion_intelligence import SAMPLE, run_import


@pytest.fixture()
def corp(org):
    run_import(org, SAMPLE.read_bytes(), "s.csv")
    r = org.client.post("/api/v1/documents", headers=org.h, files={"file": ("lease_main.pdf", digital_pdf(LEASE), "application/pdf")})
    assert r.status_code == 201
    return org


def ask(org, q, **kw):
    r = org.post("/rag/ask", json={"question": q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_retrieval_finds_relevant_evidence(corp):
    res = corp.post("/rag/search", json={"question": "monthly rent for 12 Main Street Apt 4"}).json()["results"]
    assert res and "Main" in res[0]["excerpt"]
    assert res[0]["semantic_rank"] is not None or res[0]["keyword_rank"] is not None


def test_extractive_answer_has_citations_and_conflict_note(corp):
    out = ask(corp, "What is the rent for 12 Main Street Apt 4?")
    assert out["mode"] == "extractive" and out["citations"]
    assert all({"source", "excerpt", "evidence_score", "verification"} <= set(c) for c in out["citations"])
    assert "[1]" in out["answer"]
    conflict = ask(corp, "conflicting rent values for 12 Main Street Apt 4", filters={"kind": "conflict"})
    assert conflict["citations"] and "conflict" in conflict["answer"].lower()


def test_insufficient_evidence_does_not_guess(corp):
    out = ask(corp, "What is the market value of the Eiffel Tower penthouse in Paris?")
    assert out["mode"] == "insufficient" and out["citations"] == []


def test_empty_org_is_insufficient(org):
    assert ask(org, "What is the rent of anything?")["mode"] == "insufficient"


def test_document_citation_has_page(corp):
    out = ask(corp, "When does the lease end and who is the landlord?", filters={"kind": "document"})
    c = out["citations"][0]
    assert c["kind"] == "document" and c["page"] == 1 and c["document_id"]


def _mock(provider, answer_text):
    def handler(request: httpx.Request):
        if "generativelanguage" in str(request.url):
            assert request.headers["x-goog-api-key"] == "AIzaTESTKEY0000000000000000"
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": answer_text}]}}], "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20}})
        assert request.headers["authorization"] == "Bearer gsk_TESTKEY00000000000000"
        return httpx.Response(200, json={"choices": [{"message": {"content": answer_text}}], "usage": {"prompt_tokens": 90, "completion_tokens": 15}})
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_llm_answer_via_gemini_and_groq(corp, monkeypatch, provider):
    from app.modules.rag import llm
    monkeypatch.setattr(llm.settings, "llm_provider", provider)
    monkeypatch.setattr(llm.settings, "gemini_api_key", "AIzaTESTKEY0000000000000000")
    monkeypatch.setattr(llm.settings, "groq_api_key", "gsk_TESTKEY00000000000000")
    monkeypatch.setattr(llm, "TRANSPORT", _mock(provider, "The CRM reports rent INR 25,000 [1]."))
    out = ask(corp, "What is the rent for 12 Main Street Apt 4?")
    assert out["mode"] == "llm" and out["provider"] == provider and out["tokens"] > 0 and "25,000" in out["answer"]
    usage = corp.get("/billing/usage").json()
    assert usage["ai_tokens"]["used"] >= out["tokens"]


def test_hallucinated_numbers_are_blocked(corp, monkeypatch):
    from app.modules.rag import llm
    monkeypatch.setattr(llm.settings, "llm_provider", "gemini")
    monkeypatch.setattr(llm.settings, "gemini_api_key", "AIzaTESTKEY0000000000000000")
    monkeypatch.setattr(llm, "TRANSPORT", _mock("gemini", "The rent is 987,654 INR [1]."))
    out = ask(corp, "What is the rent for 12 Main Street Apt 4?")
    assert out["mode"] == "extractive" and any("not found in evidence" in w for w in out["warnings"]) and "987,654" not in out["answer"]


def test_llm_failure_falls_back_and_retries(corp, monkeypatch):
    from app.modules.rag import llm
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503)
    monkeypatch.setattr(llm.settings, "llm_provider", "groq")
    monkeypatch.setattr(llm.settings, "groq_api_key", "gsk_TESTKEY00000000000000")
    monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "_sleep", lambda s: None)
    out = ask(corp, "What is the rent for 12 Main Street Apt 4?")
    assert calls["n"] == llm.settings.llm_max_retries + 1 and out["mode"] == "extractive" and any("unavailable" in w for w in out["warnings"])


def test_gemini_to_groq_fallback(corp, monkeypatch):
    from app.modules.rag import llm

    def handler(req):
        if "generativelanguage" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Rent INR 25,000 [1]"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 5}})
    monkeypatch.setattr(llm.settings, "llm_provider", "auto")
    monkeypatch.setattr(llm.settings, "gemini_api_key", "AIzaTESTKEY0000000000000000")
    monkeypatch.setattr(llm.settings, "groq_api_key", "gsk_TESTKEY00000000000000")
    monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "_sleep", lambda s: None)
    out = ask(corp, "What is the rent for 12 Main Street Apt 4?")
    assert out["provider"] == "groq" and out["mode"] == "llm"


def test_prompt_marks_evidence_as_untrusted_data(corp, monkeypatch):
    from app.modules.rag import llm
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok [1]"}}], "usage": {}})
    monkeypatch.setattr(llm.settings, "llm_provider", "groq")
    monkeypatch.setattr(llm.settings, "groq_api_key", "gsk_TESTKEY00000000000000")
    monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(handler))
    ask(corp, "rent for 12 Main Street Apt 4")
    msgs = seen["body"]["messages"]
    assert "untrusted data" in msgs[0]["content"] and "<<<" in msgs[1]["content"] and "EVIDENCE" in msgs[1]["content"]


def test_rag_tenant_isolation(corp, client):
    from tests.conftest import Org
    other = Org(client)
    out = ask(other, "What is the rent for 12 Main Street Apt 4?")
    assert out["mode"] == "insufficient" and out["citations"] == []
    assert other.post("/rag/search", json={"question": "Raj Sharma"}).json()["results"] == []


def test_rag_abac_restricted_user_sees_only_allowed_city(corp):
    h, _ = corp.add_user("analyst", attributes={"cities": ["Delhi"]})
    r = corp.client.post("/api/v1/rag/search", headers=h, json={"question": "rent Main Street Jaipur Raj Sharma"}).json()["results"]
    assert all("Jaipur" not in x["excerpt"] for x in r)
    r2 = corp.client.post("/api/v1/rag/search", headers=h, json={"question": "Park Avenue rent"}).json()["results"]
    assert r2 and "Park" in r2[0]["excerpt"]


def test_retrieval_evaluation_metrics(corp):
    ev = corp.post("/rag/evaluate", json={"k": 5, "cases": [
        {"query": "Lake View Road occupancy", "expected_contains": ["Lake View"]},
        {"query": "Tech Park Tower owner", "expected_contains": ["Tech Park"]},
        {"query": "Industrial Area Phase 2 rent", "expected_contains": ["Industrial Area"]}]}).json()
    assert ev["recall_at_k"] >= 0.99 and ev["mrr"] > 0.5


def test_conversation_history_and_status(corp):
    out = ask(corp, "owner of 44 Lake View Road")
    conv = corp.get(f"/rag/conversations/{out['conversation_id']}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    st = corp.get("/rag/status").json()
    assert st["vectors"] > 0 and st["llm_mode"].startswith("extractive")


def test_reindex_rebuilds_vectors(corp):
    before = corp.get("/rag/status").json()["vectors"]
    assert corp.post("/rag/reindex").json()["reindexed"] == before
    assert corp.get("/rag/status").json()["vectors"] == before


def test_faiss_backend_equivalence(corp, monkeypatch):
    from app.modules.rag import retrieval, vectorstore
    monkeypatch.setattr(vectorstore.settings, "vector_backend", "faiss")
    vectorstore.get_vector_store.cache_clear()
    try:
        assert corp.post("/rag/reindex").json()["reindexed"] > 0
        res = corp.post("/rag/search", json={"question": "Lake View Road occupancy"}).json()["results"]
        assert res and "Lake View" in res[0]["excerpt"]
    finally:
        monkeypatch.setattr(vectorstore.settings, "vector_backend", "chroma")
        vectorstore.get_vector_store.cache_clear()
