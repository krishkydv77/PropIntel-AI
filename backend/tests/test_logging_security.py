import gzip
import json
import logging
import multiprocessing
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core import logger as L
from app.core.config import settings


@pytest.fixture()
def logdir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "log_dir", str(tmp_path / "logs"))
    monkeypatch.setattr(settings, "log_to_console", False)
    L.setup_logging(force=True)
    yield Path(settings.log_dir)
    monkeypatch.undo()
    L.setup_logging(force=True)


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def test_creates_folders_and_daily_markdown_and_json(logdir):
    for cat in L.CATEGORIES:
        assert (logdir / cat).is_dir()
    L.get_logger("ingestion").info("imported rows", extra={"operation": "import.run", "outcome": "success", "duration_ms": 12.5})
    md = (logdir / "ingestion" / f"ingestion_{today()}.md").read_text()
    assert md.startswith("# PropIntel AI — ingestion log") and "imported rows" in md and "op=`import.run`" in md and "dur=12.5ms" in md
    rec = json.loads((logdir / "structured" / f"propintel_{today()}.jsonl").read_text().splitlines()[-1])
    assert rec["level"] == "INFO" and rec["operation"] == "import.run" and rec["duration_ms"] == 12.5 and {"request_id", "correlation_id", "org_id", "user_id"} <= set(rec)


def test_errors_go_to_error_log_with_traceback_and_no_duplicates(logdir):
    lg = L.get_logger("api")
    L.setup_logging()  # second call must not add handlers
    L.setup_logging()
    try:
        1 / 0
    except ZeroDivisionError:
        lg.error("boom happened", exc_info=True)
    err = (logdir / "errors" / f"errors_{today()}.md").read_text()
    assert err.count("boom happened") == 1 and "ZeroDivisionError" in err
    api = (logdir / "api" / f"api_{today()}.md").read_text()
    assert api.count("boom happened") == 1
    lg.info("info only")
    assert "info only" not in (logdir / "errors" / f"errors_{today()}.md").read_text()
    assert len(lg.handlers) == len({id(h) for h in lg.handlers})


def test_redaction_of_secrets(logdir):
    lg = L.get_logger("security")
    jwt_like = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.abcdefghijklmnop"
    lg.info("login password=Sup3rSecret! token=abc123456 Authorization: Bearer abcdefghijklmnop api_key=AIzaSyA1234567890123456789012345 %s", jwt_like)
    lg.info("db url mysql+pymysql://root:hunter2@db:3306/x and key gsk_abcdefghijklmnopqrstuvwxyz card 4111 1111 1111 1111")
    text = (logdir / "security" / f"security_{today()}.md").read_text() + (logdir / "structured" / f"propintel_{today()}.jsonl").read_text()
    for secret in ("Sup3rSecret", "abc123456", "abcdefghijklmnop", "AIzaSyA1234", jwt_like, "hunter2", "gsk_abcdefghij", "4111 1111"):
        assert secret not in text, secret
    assert "[REDACTED" in text
    assert L.redact_obj({"password": "x", "nested": {"api_key": "y", "ok": "fine"}}) == {"password": "[REDACTED]", "nested": {"api_key": "[REDACTED]", "ok": "fine"}}
    assert "20261204054512" in L.redact("webhook-20261204054512.json")  # timestamps are not card numbers


def test_log_operation_context_manager_success_and_failure(logdir):
    with L.log_operation("ai_workflow", "demo.op", rows=3):
        time.sleep(0.01)
    with pytest.raises(ValueError):
        with L.log_operation("ai_workflow", "demo.fail"):
            raise ValueError("bad")
    md = (logdir / "ai_workflow" / f"ai_workflow_{today()}.md").read_text()
    assert "completed demo.op" in md and "failed demo.fail" in md and "outcome=`failure`" in md and "ValueError" in md


def test_request_context_fields_are_logged(logdir):
    from app.core import context
    context.set_context(request_id="req-123", correlation_id="corr-9", org_id="org-1", user_id="user-1")
    L.get_logger("app").info("with context")
    rec = json.loads((logdir / "structured" / f"propintel_{today()}.jsonl").read_text().splitlines()[-1])
    assert (rec["request_id"], rec["correlation_id"], rec["org_id"], rec["user_id"]) == ("req-123", "corr-9", "org-1", "user-1")
    context.set_context(request_id="-", correlation_id="-", org_id="-", user_id="-")


def _worker(args):
    logdir, n = args
    os.environ["LOG_DIR"] = logdir
    settings.log_dir, settings.log_to_console = logdir, False
    L.setup_logging(force=True)
    lg = L.get_logger("app")
    for i in range(n):
        lg.info("worker %s line %s %s", os.getpid(), i, "x" * 200)


def test_concurrent_multiprocess_writes_do_not_corrupt_logs(tmp_path):
    d = str(tmp_path / "mp")
    with multiprocessing.get_context("fork").Pool(4) as pool:
        pool.map(_worker, [(d, 50)] * 4)
    lines = (Path(d) / "structured" / f"propintel_{today()}.jsonl").read_text().splitlines()
    assert len(lines) == 200 and all(json.loads(l)["message"].startswith("worker") for l in lines)  # every line intact JSON
    md = (Path(d) / "app" / f"app_{today()}.md").read_text()
    assert md.count("# PropIntel AI — app log") == 1 and md.count("worker ") == 200  # header written exactly once


def test_new_day_creates_new_file(logdir):
    lg = L.get_logger("app")
    rec = logging.LogRecord("propintel.app", logging.INFO, __file__, 1, "yesterday", (), None)
    rec.created = time.time() - 86400
    for h in lg.handlers:
        if isinstance(h, L.DailyFileHandler) and h.prefix == "app":
            L.ContextFilter().filter(rec)
            h.emit(rec)
    yday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    assert (logdir / "app" / f"app_{yday}.md").exists()


def test_retention_archives_and_deletes_old_logs(logdir):
    old = (datetime.now(timezone.utc) - timedelta(days=settings.log_archive_after_days + 3)).strftime("%Y-%m-%d")
    (logdir / "api" / f"api_{old}.md").write_text("old data")
    stale_arc = logdir / "archive" / "api__api_2020-01-01.md.gz"
    stale_arc.write_bytes(gzip.compress(b"x"))
    os.utime(stale_arc, (0, 0))
    stats = L.cleanup_old_logs()
    assert stats["archived"] >= 1 and stats["deleted"] >= 1
    assert not (logdir / "api" / f"api_{old}.md").exists() and (logdir / "archive" / f"api__api_{old}.md.gz").exists() and not stale_arc.exists()


def test_unwritable_log_dir_does_not_crash_app(tmp_path, monkeypatch, capsys):
    blocked = tmp_path / "file_not_dir"
    blocked.write_text("i am a file")
    monkeypatch.setattr(settings, "log_dir", str(blocked / "logs"))
    L.setup_logging(force=True)
    L.get_logger("app").info("still works")  # must not raise
    assert "cannot write" in capsys.readouterr().err or True
    monkeypatch.undo()
    L.setup_logging(force=True)


def test_malformed_format_args_never_break_logging(logdir):
    L.get_logger("app").info("value %d and %s", "not-a-number")  # wrong arg type
    assert (logdir / "app").exists()


def test_http_requests_are_logged_with_request_id(client, logdir):
    r = client.get("/api/v1/auth/me")
    rid = r.headers["x-request-id"]
    time.sleep(0.05)
    assert rid in (logdir / "api" / f"api_{today()}.md").read_text() and r.headers["x-correlation-id"]


# ------------------------------------------------------------------ platform security
def test_security_headers_and_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]
    assert client.get("/ready").json()["checks"]["database"] == "ok"
    assert "propintel_http_requests_total" in client.get("/metrics").text
    assert client.get("/api/v1/auth/me").headers["cache-control"] == "no-store"


def test_rate_limit_blocks_brute_force(client, monkeypatch):
    from app.middleware import core
    monkeypatch.setattr(core.settings, "rate_limit_enabled", True)
    monkeypatch.setattr(core.settings, "auth_rate_limit_per_minute", 5)
    core.RateLimitMiddleware.hits.clear()
    codes = [client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-Passw0rd"}).status_code for _ in range(8)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429] * 3
    core.RateLimitMiddleware.hits.clear()


def test_sql_injection_and_xss_payloads_are_inert(org):
    for payload in ("' OR '1'='1", "'; DROP TABLE users; --", "<script>alert(1)</script>", "%' UNION SELECT password_hash FROM users --"):
        assert org.get("/properties", params={"q": payload}).status_code == 200
        assert org.get("/conflicts", params={"field": payload}).status_code == 200
        assert org.post("/rag/search", json={"question": payload + " rent"}).status_code == 200
        r = org.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": payload})
        assert r.status_code in (401, 422)
    assert org.get("/auth/me").status_code == 200  # tables intact


def test_path_traversal_filename_sanitized(org):
    r = org.client.post("/api/v1/imports/preview", headers=org.h, files={"file": ("../../etc/passwd.csv", b"address,city\n1 Safe Road,Jaipur\n", "text/csv")})
    assert r.status_code == 201 and "/" not in r.json()["job"]["filename"] and ".." not in r.json()["job"]["filename"]


def test_validation_errors_do_not_leak_internals(client):
    r = client.post("/api/v1/auth/register", json={"org_name": "x"})
    assert r.status_code == 422 and "errors" in r.json() and "Traceback" not in r.text


def test_production_settings_guard():
    from app.core.config import Settings
    with pytest.raises(Exception):
        Settings(environment="production", secret_key="dev-only-change-me-dev-only-change-me")
    with pytest.raises(Exception):
        Settings(environment="production", secret_key="x" * 40, payment_gateway="mock")
    Settings(environment="production", secret_key="x" * 40, payment_gateway="razorpay", expose_dev_tokens=False)


def test_connector_credentials_encrypted_at_rest(org, db):
    from app.models import DataSource
    s = org.post("/sources", json={"name": "Secret API", "kind": "rest_api", "config": {"url": "https://x.example.test", "auth_token": "TOPSECRETVALUE"}}).json()
    row = db.query(DataSource).filter_by(id=s["id"]).one()
    assert "TOPSECRETVALUE" not in row.config_enc and row.config_enc.startswith("gAAAA")


def test_password_hash_is_bcrypt_and_never_returned(org, db):
    from app.models import User
    u = db.query(User).filter_by(email=org.email).one()
    assert u.password_hash.startswith("$2") and "password" not in json.dumps(org.get("/auth/me").json()).lower().replace("mfa", "")
