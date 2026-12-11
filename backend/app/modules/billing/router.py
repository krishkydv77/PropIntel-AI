import json
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require
from app.core.config import settings
from app.core.database import get_db
from app.core.logger import get_logger
from app.core.security import hmac_sha256_hex, utcnow
from app.models import Invoice, Organization, Plan, Subscription, WebhookEvent
from app.modules.billing import service
from app.modules.billing.gateway import get_gateway
from app.modules.governance import service as gov
from app.modules.governance.audit import audit

router = APIRouter(prefix="/billing", tags=["Billing"])
log = get_logger("app")


def _plan(p: Plan):
    return {"code": p.code, "name": p.name, "price_monthly": p.price_monthly, "currency": p.currency, "limits": p.limits, "custom": p.is_custom,
            "overage_per_1k_tokens": p.overage_per_1k_tokens}


@router.get("/plans")
def plans(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [_plan(x) for x in db.query(Plan).filter_by(active=True).order_by(Plan.price_monthly)]


@router.get("/subscription")
def subscription(p: Principal = Depends(require("billing:read")), db: Session = Depends(get_db)):
    s = service.refresh_status(db, service.get_subscription(db, p.org_id))
    plan = db.query(Plan).filter_by(code=s.plan_code).one()
    days = max((s.trial_ends_at - utcnow()).days, 0) if s.status == "trialing" and s.trial_ends_at else None
    return {"plan": _plan(plan), "status": s.status, "trial_days_left": days, "period_end": s.period_end, "limits": service.get_limits(db, p.org_id), "gateway": settings.payment_gateway}


@router.get("/usage")
def usage(p: Principal = Depends(require("billing:read")), db: Session = Depends(get_db)):
    service.flush_api_calls()
    return service.usage_summary(db, p.org_id)


@router.get("/invoices")
def invoices(p: Principal = Depends(require("billing:read")), db: Session = Depends(get_db)):
    return [{"id": i.id, "number": i.number, "amount": i.amount, "currency": i.currency, "status": i.status, "lines": i.lines, "created_at": i.created_at, "paid_at": i.paid_at,
             "failure_reason": i.failure_reason} for i in db.query(Invoice).filter_by(org_id=p.org_id).order_by(Invoice.created_at.desc()).limit(100)]


class CheckoutIn(BaseModel):
    plan_code: str


@router.post("/checkout", status_code=201)
def checkout(body: CheckoutIn, p: Principal = Depends(require("billing:manage")), db: Session = Depends(get_db)):
    plan = db.query(Plan).filter_by(code=body.plan_code, active=True).first()
    if not plan or plan.code == "trial" or plan.is_custom:
        raise HTTPException(422, "Choose starter or professional (enterprise is custom: contact sales)")
    sub = service.get_subscription(db, p.org_id)
    if sub.plan_code == plan.code and sub.status == "active":
        raise HTTPException(409, "You are already on this plan")
    inv = Invoice(org_id=p.org_id, number=service.next_invoice_number(db), amount=plan.price_monthly, currency=plan.currency, status="open",
                  lines=[{"description": f"{plan.name} plan (monthly)", "amount": plan.price_monthly, "plan_code": plan.code}])
    db.add(inv)
    db.flush()
    order = get_gateway().create_order(inv)
    inv.gateway_order_id = order["order_id"]
    audit(db, p.org_id, p.user_id, "billing.checkout_created", "invoice", inv.id, details={"plan": plan.code})
    db.commit()
    return {"invoice_id": inv.id, "invoice_number": inv.number, "order": order}


class DowngradeIn(BaseModel):
    plan_code: str


@router.post("/downgrade")
def downgrade(body: DowngradeIn, p: Principal = Depends(require("billing:manage")), db: Session = Depends(get_db)):
    new = db.query(Plan).filter_by(code=body.plan_code, active=True).first()
    sub = service.get_subscription(db, p.org_id)
    cur = db.query(Plan).filter_by(code=sub.plan_code).one()
    if not new or new.code == "trial" or new.price_monthly >= cur.price_monthly:
        raise HTTPException(422, "Downgrade must target a cheaper paid plan; use /checkout to upgrade")
    summary = service.usage_summary(db, p.org_id)
    for metric, key in (("users", "users"), ("properties", "properties")):
        lim = new.limits.get(key)
        if lim is not None and summary[metric]["used"] > lim:
            raise HTTPException(409, f"Cannot downgrade: you use {summary[metric]['used']} {metric} but {new.name} allows {lim}")
    sub.plan_code = new.code
    audit(db, p.org_id, p.user_id, "billing.downgraded", "subscription", sub.id, details={"from": cur.code, "to": new.code})
    db.commit()
    return {"plan": new.code}


@router.post("/cancel")
def cancel(p: Principal = Depends(require("billing:manage")), db: Session = Depends(get_db)):
    sub = service.get_subscription(db, p.org_id)
    sub.status = "cancelled"
    audit(db, p.org_id, p.user_id, "billing.cancelled", "subscription", sub.id)
    db.commit()
    return {"status": "cancelled"}


@router.post("/invoices/generate", status_code=201)
def generate(p: Principal = Depends(require("billing:manage")), db: Session = Depends(get_db)):
    inv = service.generate_invoice(db, p.org_id, p.user_id)
    db.commit()
    return {"id": inv.id, "number": inv.number, "amount": inv.amount, "lines": inv.lines, "status": inv.status}


def process_event(db: Session, gateway: str, event_id: str, payload: dict) -> str:
    """Idempotent webhook processing (the same event delivered twice changes nothing the second time)."""
    if db.query(WebhookEvent).filter_by(event_id=event_id).first():
        return "duplicate"
    etype = payload.get("event", "")
    ev = WebhookEvent(event_id=event_id, gateway=gateway, event_type=etype)
    db.add(ev)
    db.flush()
    ent = ((payload.get("payload") or {}).get("payment") or {}).get("entity") or {}
    inv = db.query(Invoice).filter_by(gateway_order_id=ent.get("order_id")).first() if ent.get("order_id") else None
    if not inv:
        ev.processed, ev.result = True, "no matching invoice"
        return "ignored"
    if etype == "payment.captured":
        if inv.status == "paid":
            ev.result = "already paid"
        else:
            inv.status, inv.paid_at, inv.gateway_payment_id = "paid", utcnow(), ent.get("id")
            plan_code = next((l.get("plan_code") for l in inv.lines if l.get("plan_code")), None)
            if plan_code:
                sub = service.get_subscription(db, inv.org_id)
                sub.plan_code, sub.status = plan_code, "active"
                sub.period_start, sub.period_end = utcnow(), utcnow() + timedelta(days=30)
            audit(db, inv.org_id, None, "billing.payment_captured", "invoice", inv.id, details={"amount": inv.amount})
            gov.notify(db, inv.org_id, gov.users_with_permission(db, inv.org_id, "billing:manage"), f"Payment received for {inv.number}", "#/billing")
            ev.result = "paid"
    elif etype == "payment.failed":
        inv.status, inv.failure_reason = "failed", str(ent.get("error_description") or "payment failed")[:300]
        sub = service.get_subscription(db, inv.org_id)
        if sub.status == "active":
            sub.status = "past_due"
        audit(db, inv.org_id, None, "billing.payment_failed", "invoice", inv.id, "failure", {"reason": inv.failure_reason})
        gov.notify(db, inv.org_id, gov.users_with_permission(db, inv.org_id, "billing:manage"), f"Payment failed for {inv.number}", "#/billing")
        ev.result = "failed"
    ev.processed = True
    return ev.result or "processed"


@router.post("/webhook/{gateway_name}", tags=["Webhooks"])
async def webhook(gateway_name: str, request: Request, db: Session = Depends(get_db)):
    body = await request.body()
    gw = get_gateway(gateway_name)
    if not gw.verify_webhook(body, request.headers.get(gw.signature_header, "")):
        log.warning("invalid payment webhook signature gateway=%s", gateway_name, extra={"operation": "billing.webhook", "outcome": "denied"})
        raise HTTPException(401, "Invalid signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "Invalid JSON")
    event_id = request.headers.get("x-razorpay-event-id") or request.headers.get("x-mock-event-id") or payload.get("id") or hmac_sha256_hex("evt", body)[:40]
    res = process_event(db, gateway_name, event_id, payload)
    db.commit()
    return {"result": res}


class SimIn(BaseModel):
    outcome: str = "success"


@router.post("/mock/simulate/{invoice_id}")
def simulate(invoice_id: str, body: SimIn, p: Principal = Depends(require("billing:manage")), db: Session = Depends(get_db)):
    """DEV ONLY: builds a gateway-style payload and processes it through the real webhook handler."""
    if settings.payment_gateway != "mock" or settings.is_production:
        raise HTTPException(404, "Not available")
    inv = db.query(Invoice).filter_by(id=invoice_id, org_id=p.org_id).first()
    if not inv:
        raise HTTPException(404, "Invoice not found")
    ok = body.outcome == "success"
    payload = {"event": "payment.captured" if ok else "payment.failed",
               "payload": {"payment": {"entity": {"id": f"mock_pay_{uuid.uuid4().hex[:10]}", "order_id": inv.gateway_order_id, "error_description": None if ok else "Card declined (simulated)"}}}}
    res = process_event(db, "mock", f"sim_{uuid.uuid4().hex}", payload)
    db.commit()
    return {"result": res, "invoice_status": inv.status}
