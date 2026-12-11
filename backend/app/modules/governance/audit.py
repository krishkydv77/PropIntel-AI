import contextlib
import hashlib
import json
import threading

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.core import context
from app.core.database import SessionLocal
from app.core.logger import get_logger, redact_obj
from app.core.security import utcnow
from app.models import AuditRecord

_chain_lock = threading.Lock()  # SQLite (tests, single process) only
log = get_logger("audit")


@event.listens_for(AuditRecord, "before_update")
def _no_update(mapper, conn, target):
    raise PermissionError("audit records are immutable")


@event.listens_for(AuditRecord, "before_delete")
def _no_delete(mapper, conn, target):
    raise PermissionError("audit records are immutable")


def _digest(prev: str, rec: AuditRecord) -> str:
    body = json.dumps([prev, rec.org_id, rec.actor_id, rec.action, rec.resource_type, rec.resource_id, rec.outcome,
                       rec.correlation_id, rec.created_at.isoformat(), rec.details], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


@contextlib.contextmanager
def _chain_guard(org_id):
    """Serializes chain writers of one organization. MySQL advisory locks belong to a CONNECTION, so the lock lives on a dedicated connection that
    stays checked out for the whole write (a Session may hand its connection back to the pool after commit and would then release nothing)."""
    bind = SessionLocal.kw["bind"]
    if bind.dialect.name == "mysql":
        name = f"propintel_audit_{org_id or 'none'}"[:64]
        with bind.connect() as lock_conn:
            if lock_conn.execute(text("SELECT GET_LOCK(:n, 30)"), {"n": name}).scalar() != 1:
                raise TimeoutError("could not acquire the audit chain lock")
            try:
                yield
            finally:
                lock_conn.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})
    else:
        with _chain_lock:
            yield


def _write(entries: list[dict]):
    """Writes queued entries (in order) in a fresh transaction, extending each organization's hash chain."""
    for org_id in dict.fromkeys(e["org_id"] for e in entries):
        s = SessionLocal()
        try:
            with _chain_guard(org_id):
                prev = s.execute(select(AuditRecord.hash).where(AuditRecord.org_id == org_id).order_by(AuditRecord.id.desc()).limit(1)).scalar() or ""
                for e in (x for x in entries if x["org_id"] == org_id):
                    rec = AuditRecord(**e, prev_hash=prev)
                    rec.hash = _digest(prev, rec)
                    s.add(rec)
                    s.flush()
                    prev = rec.hash
                s.commit()
        except Exception:
            s.rollback()
            log.error("FAILED to write audit records (%s entries)", len(entries), exc_info=True, extra={"operation": "audit.write", "outcome": "failure"})
        finally:
            s.close()
    for e in entries:
        log.info("audit %s %s/%s outcome=%s", e["action"], e["resource_type"], e["resource_id"], e["outcome"], extra={"operation": e["action"], "outcome": e["outcome"]})


def _entry(org_id, actor_id, action, resource_type, resource_id, outcome, details) -> dict:
    return dict(org_id=org_id, actor_id=actor_id, action=action, resource_type=resource_type, resource_id=str(resource_id or ""), outcome=outcome,
                correlation_id=context.correlation_id_var.get(), details=redact_obj(details or {}),
                created_at=utcnow().replace(microsecond=0))  # MySQL DATETIME has no microseconds: the hash must match what is stored


@event.listens_for(Session, "after_commit")
def _flush_pending(session):
    pending = session.info.pop("pending_audit", None)
    if pending:
        _write(pending)


@event.listens_for(Session, "after_rollback")
def _drop_pending(session):
    session.info.pop("pending_audit", None)  # rolled-back actions leave no audit record


def _write_inline(db: Session, e: dict):
    """SQLite (unit tests only): a second connection cannot write while the caller's transaction is open, so write inside it."""
    with _chain_lock:
        prev = db.execute(select(AuditRecord.hash).where(AuditRecord.org_id == e["org_id"]).order_by(AuditRecord.id.desc()).limit(1)).scalar() or ""
        rec = AuditRecord(**e, prev_hash=prev)
        rec.hash = _digest(prev, rec)
        db.add(rec)
        db.flush()


def audit(db: Session, org_id, actor_id, action: str, resource_type="", resource_id="", outcome="success", details=None):
    """Queue an audit record; on MySQL it is persisted when `db` commits (SQLite test DB: written inline)."""
    e = _entry(org_id, actor_id, action, resource_type, resource_id, outcome, details)
    if db.bind.dialect.name == "sqlite":
        _write_inline(db, e)
    else:
        db.info.setdefault("pending_audit", []).append(e)


def audit_standalone(org_id, actor_id, action, resource_type="", resource_id="", outcome="failure", details=None):
    """Write immediately in its own transaction (denied / failed actions whose main transaction is rolled back)."""
    e = _entry(org_id, actor_id, action, resource_type, resource_id, outcome, details)
    if SessionLocal.kw["bind"].dialect.name == "sqlite":
        s = SessionLocal()
        try:
            _write_inline(s, e)
            s.commit()
        finally:
            s.close()
    else:
        _write([e])


def verify_chain(db: Session, org_id) -> dict:
    rows = db.execute(select(AuditRecord).where(AuditRecord.org_id == org_id).order_by(AuditRecord.id)).scalars().all()
    prev = ""
    for r in rows:
        if r.prev_hash != prev or _digest(prev, r) != r.hash:
            return {"valid": False, "broken_at": r.id, "records": len(rows)}
        prev = r.hash
    return {"valid": True, "records": len(rows)}



"""Append-only, hash-chained audit trail. Separate from diagnostic logs (app/core/logger.py).

Design
  * `audit(db, ...)` only QUEUES the record on the caller's session. It is written after the caller's transaction COMMITS (so an action that is
    rolled back leaves no "success" audit record) and in its OWN short transaction.
  * The chain head is serialized with a MySQL advisory lock (GET_LOCK) per organization — no row locks, so audit writing can never deadlock or
    block with business transactions (an earlier design locked the organizations row; InnoDB foreign-key shared locks made that fragile).
  * Failure mode: if the process dies between the business commit and the audit write, that single record is lost (failures are logged at ERROR).
    Use a transactional outbox if you need stronger guarantees.
"""
