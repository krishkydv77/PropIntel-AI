from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import ALL_PERMISSIONS, ROLE_PERMISSIONS, can_assign_role
from app.core.security import random_token, sha256, utcnow
from app.models import AuthSession, Invitation, Membership, User
from app.modules.billing import service as billing
from app.modules.governance.audit import audit
from app.schemas.auth import InviteIn, MemberUpdateIn
from app.utils.email import send_email

router = APIRouter(tags=["Users & Roles"])


@router.get("/users")
def list_members(p: Principal = Depends(require("users:read")), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.org_id == p.org_id, Membership.status != "removed").order_by(User.email)).all()
    return [{"membership_id": m.id, "user_id": u.id, "email": u.email, "full_name": u.full_name, "role": m.role, "status": m.status,
             "attributes": m.attributes or {}, "last_login_at": u.last_login_at, "mfa_enabled": u.mfa_enabled} for m, u in rows]


@router.post("/users/invitations", status_code=201)
def invite(body: InviteIn, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_db)):
    if not can_assign_role(p.role, body.role):
        raise HTTPException(403, "You cannot grant a role higher than your own")
    billing.check_limit(db, p.org_id, "users")
    email = body.email.lower()
    if db.execute(select(Membership).join(User, User.id == Membership.user_id).where(Membership.org_id == p.org_id, User.email == email, Membership.status == "active")).first():
        raise HTTPException(409, "User is already a member")
    raw = random_token()
    inv = Invitation(org_id=p.org_id, email=email, role=body.role, token_hash=sha256(raw), invited_by=p.user_id, expires_at=utcnow() + timedelta(days=7))
    db.add(inv)
    db.flush()
    audit(db, p.org_id, p.user_id, "user.invited", "invitation", inv.id, details={"email": email, "role": body.role})
    db.commit()
    send_email(email, f"You're invited to {p.org.name} on PropIntel AI", f"Invitation token: {raw}")
    return {"id": inv.id, "email": email, "role": body.role, "expires_at": inv.expires_at, **({"dev_invitation_token": raw} if settings.expose_dev_tokens else {})}


@router.get("/users/invitations")
def list_invites(p: Principal = Depends(require("users:read")), db: Session = Depends(get_db)):
    rows = db.query(Invitation).filter_by(org_id=p.org_id).order_by(Invitation.created_at.desc()).limit(200).all()
    return [{"id": i.id, "email": i.email, "role": i.role, "status": i.status, "expires_at": i.expires_at} for i in rows]


@router.delete("/users/invitations/{inv_id}")
def revoke_invite(inv_id: str, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_db)):
    inv = db.query(Invitation).filter_by(id=inv_id, org_id=p.org_id).first()
    if not inv:
        raise HTTPException(404, "Invitation not found")
    inv.status = "revoked"
    audit(db, p.org_id, p.user_id, "user.invitation_revoked", "invitation", inv_id)
    db.commit()
    return {"ok": True}


@router.patch("/users/{membership_id}")
def update_member(membership_id: str, body: MemberUpdateIn, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_db)):
    m = db.query(Membership).filter_by(id=membership_id, org_id=p.org_id).first()  # tenant-scoped lookup
    if not m or m.status == "removed":
        raise HTTPException(404, "Member not found")
    if m.user_id == p.user_id and (body.role or body.status):
        raise HTTPException(400, "You cannot change your own role or status")
    if not can_assign_role(p.role, m.role) or (body.role and not can_assign_role(p.role, body.role)):
        raise HTTPException(403, "You cannot modify a member with a higher role than your own")
    before = {"role": m.role, "status": m.status}
    if body.role:
        m.role = body.role
    if body.status:
        m.status = body.status
        if body.status == "suspended":
            db.query(AuthSession).filter_by(user_id=m.user_id, org_id=p.org_id).update({"revoked": True})
    if body.attributes is not None:
        cities = body.attributes.get("cities")
        if cities is not None and not (isinstance(cities, list) and all(isinstance(c, str) for c in cities)):
            raise HTTPException(422, "attributes.cities must be a list of strings")
        m.attributes = {"cities": cities} if cities else {}
    audit(db, p.org_id, p.user_id, "user.updated", "membership", m.id, details={"before": before, "after": body.model_dump(exclude_none=True)})
    db.commit()
    return {"ok": True}


@router.delete("/users/{membership_id}")
def remove_member(membership_id: str, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_db)):
    m = db.query(Membership).filter_by(id=membership_id, org_id=p.org_id).first()
    if not m or m.status == "removed":
        raise HTTPException(404, "Member not found")
    if m.user_id == p.user_id:
        raise HTTPException(400, "You cannot remove yourself")
    if not can_assign_role(p.role, m.role):
        raise HTTPException(403, "You cannot remove a member with a higher role than your own")
    m.status = "removed"
    db.query(AuthSession).filter_by(user_id=m.user_id, org_id=p.org_id).update({"revoked": True})
    audit(db, p.org_id, p.user_id, "user.removed", "membership", m.id)
    db.commit()
    return {"ok": True}


@router.get("/roles")
def roles(p: Principal = Depends(require("roles:read"))):
    return {"permissions": ALL_PERMISSIONS, "roles": {r: sorted(perms) for r, perms in ROLE_PERMISSIONS.items()}}
