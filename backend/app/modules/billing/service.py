"""Plans, subscriptions, usage counters, limit enforcement, invoices (payment gateway lives in gateway.py)."""
import threading
import time
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import Invoice, Membership, Plan, Property, Subscription, UsageCounter
from app.modules.governance.audit import audit

log = get_logger("app")

DEFAULT_PLANS = [
    dict(code="trial", name="Free Trial", price_monthly=0, overage_per_1k_tokens=0,
         limits=dict(users=5, storage_mb=200, api_calls_month=50000, documents_month=50, ai_tokens_month=150000, imports_month=50, properties=1000)),
    dict(code="starter", name="Starter", price_monthly=4999, overage_per_1k_tokens=0.5,
         limits=dict(users=10, storage_mb=2048, api_calls_month=200000, documents_month=300, ai_tokens_month=1000000, imports_month=300, properties=10000)),
    dict(code="professional", name="Professional", price_monthly=19999, overage_per_1k_tokens=0.35,
         limits=dict(users=50, storage_mb=20480, api_calls_month=2000000, documents_month=3000, ai_tokens_month=10000000, imports_month=3000, properties=100000)),
    dict(code="enterprise", name="Enterprise (custom)", price_monthly=0, overage_per_1k_tokens=0.2, is_custom=True,
         limits=dict(users=1000, storage_mb=512000, api_calls_month=50000000, documents_month=100000, ai_tokens_month=500000000, imports_month=100000, properties=10000000)),
]
METRIC_LIMIT_KEY = {"api_calls": "api_calls_month", "ai_tokens": "ai_tokens_month", "documents": "documents_month",
                    "imports": "imports_month", "storage_bytes": "storage_mb"}


def period() -> str:
    return utcnow().strftime("%Y-%m")


def ensure_plans(db: Session):
    for p in DEFAULT_PLANS:
        if not db.execute(select(Plan).where(Plan.code == p["code"])).scalar_one_or_none():
            db.add(Plan(**p))
    db.commit()


def start_trial(db: Session, org_id: str) -> Subscription:
    ensure_plans(db)
    now = utcnow()
    sub = Subscription(org_id=org_id, plan_code="trial", status="trialing", trial_ends_at=now + timedelta(days=settings.trial_days),
                       period_start=now, period_end=now + timedelta(days=settings.trial_days))
    db.add(sub)
    db.flush()
    return sub


def get_subscription(db: Session, org_id: str) -> Subscription | None:
    return db.execute(select(Subscription).where(Subscription.org_id == org_id)).scalar_one_or_none()


def get_limits(db: Session, org_id: str) -> dict:
    sub = get_subscription(db, org_id)
    if not sub:
        return {}
    plan = db.execute(select(Plan).where(Plan.code == sub.plan_code)).scalar_one()
    return {**plan.limits, **(sub.custom_limits or {})}


def refresh_status(db: Session, sub: Subscription) -> Subscription:
    if sub.status == "trialing" and sub.trial_ends_at and sub.trial_ends_at < utcnow():
        sub.status = "expired"
        db.commit()
    return sub


def incr(db: Session, org_id: str, metric: str, n: int = 1, per: str | None = None):
    per = per or ("total" if metric == "storage_bytes" else period())
    stmt = update(UsageCounter).where(UsageCounter.org_id == org_id, UsageCounter.metric == metric, UsageCounter.period == per) \
        .values(value=UsageCounter.value + n)
    if db.execute(stmt).rowcount == 0:
        try:
            with db.begin_nested():
                db.add(UsageCounter(org_id=org_id, metric=metric, period=per, value=n))
                db.flush()
        except IntegrityError:
            db.execute(stmt)
    db.flush()


def get_usage(db: Session, org_id: str, metric: str) -> int:
    per = "total" if metric == "storage_bytes" else period()
    v = db.execute(select(UsageCounter.value).where(UsageCounter.org_id == org_id, UsageCounter.metric == metric, UsageCounter.period == per)).scalar()
    return int(v or 0)


def usage_summary(db: Session, org_id: str) -> dict:
    limits = get_limits(db, org_id)
    out = {}
    for metric, key in METRIC_LIMIT_KEY.items():
        used = get_usage(db, org_id, metric)
        lim = limits.get(key)
        out[metric] = {"used": used if metric != "storage_bytes" else round(used / 1048576, 2), "limit": lim, "unit": "MB" if metric == "storage_bytes" else "count"}
    out["users"] = {"used": db.execute(select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.status == "active")).scalar(), "limit": limits.get("users"), "unit": "count"}
    out["properties"] = {"used": db.execute(select(func.count()).select_from(Property).where(Property.org_id == org_id, Property.status == "active")).scalar(), "limit": limits.get("properties"), "unit": "count"}
    return out


def check_limit(db: Session, org_id: str, metric: str, increment: int = 1):
    """Raises HTTP 402 when the subscription is unusable or the plan limit would be exceeded."""
    sub = get_subscription(db, org_id)
    if not sub:
        raise HTTPException(402, "No subscription for this organization")
    refresh_status(db, sub)
    if sub.status in ("expired", "cancelled"):
        raise HTTPException(402, f"Subscription {sub.status}: upgrade your plan to continue")
    limits = get_limits(db, org_id)
    if metric == "users":
        current = db.execute(select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.status == "active")).scalar()
        lim = limits.get("users")
    elif metric == "properties":
        current = db.execute(select(func.count()).select_from(Property).where(Property.org_id == org_id, Property.status == "active")).scalar()
        lim = limits.get("properties")
    else:
        current = get_usage(db, org_id, metric)
        lim = limits.get(METRIC_LIMIT_KEY[metric])
        if metric == "storage_bytes" and lim is not None:
            lim = lim * 1048576
    if lim is not None and current + increment > lim:
        log.warning("plan limit exceeded metric=%s current=%s limit=%s", metric, current, lim, extra={"operation": "billing.limit", "outcome": "denied"})
        raise HTTPException(402, f"Plan limit reached for {metric} ({current}/{lim}). Upgrade your plan.")


# ---- API-call metering with an in-memory buffer (avoids one DB write per request) -------------------------------
_buf: dict[str, int] = {}
_cache: dict[str, tuple[int, float]] = {}
_buf_lock = threading.Lock()


def record_api_call(org_id: str):
    with _buf_lock:
        _buf[org_id] = _buf.get(org_id, 0) + 1
        should_flush = _buf[org_id] >= 25
    if should_flush:
        flush_api_calls()


def flush_api_calls():
    with _buf_lock:
        items, _buf_copy = dict(_buf), None
        _buf.clear()
    if not items:
        return
    db = SessionLocal()
    try:
        for org_id, n in items.items():
            incr(db, org_id, "api_calls", n)
        db.commit()
    except Exception:
        log.error("failed to flush api call counters", exc_info=True)
        db.rollback()
    finally:
        db.close()


def api_limit_exceeded(db: Session, org_id: str) -> bool:
    now = time.time()
    hit = _cache.get(org_id)
    if not hit or now - hit[1] > 30:
        lim = get_limits(db, org_id).get("api_calls_month")
        hit = ((lim if lim is not None else -1), now)
        _cache[org_id] = hit
    lim = hit[0]
    if lim < 0:
        return False
    return get_usage(db, org_id, "api_calls") + _buf.get(org_id, 0) > lim


# ---- invoices ---------------------------------------------------------------------------------------------------
def next_invoice_number(db: Session) -> str:
    n = db.execute(select(func.count()).select_from(Invoice)).scalar() + 1
    return f"PI-{utcnow().strftime('%Y%m')}-{n:06d}"


def generate_invoice(db: Session, org_id: str, actor_id=None) -> Invoice:
    """Base plan price + metered AI-token overage for the current period."""
    sub = get_subscription(db, org_id)
    plan = db.execute(select(Plan).where(Plan.code == sub.plan_code)).scalar_one()
    limits = get_limits(db, org_id)
    lines = []
    if plan.price_monthly:
        lines.append({"description": f"{plan.name} plan (monthly)", "amount": plan.price_monthly})
    used, inc = get_usage(db, org_id, "ai_tokens"), limits.get("ai_tokens_month")
    if inc is not None and used > inc and plan.overage_per_1k_tokens:
        over = used - inc
        lines.append({"description": f"AI token overage: {over} tokens", "amount": round(over / 1000 * plan.overage_per_1k_tokens, 2)})
    total = round(sum(l["amount"] for l in lines), 2)
    inv = Invoice(org_id=org_id, number=next_invoice_number(db), amount=total, currency=plan.currency, status="open" if total else "paid",
                  period_start=sub.period_start, period_end=sub.period_end, lines=lines, paid_at=None if total else utcnow())
    db.add(inv)
    db.flush()
    audit(db, org_id, actor_id, "billing.invoice_generated", "invoice", inv.id, details={"amount": total})
    return inv
