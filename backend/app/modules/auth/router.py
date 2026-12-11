from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal
from app.core.config import settings
from app.core.database import get_db
from app.core.logger import get_logger
from app.core.security import (decrypt_secret, encrypt_secret, hash_password, sha256, utcnow, verify_password, random_token)
from app.models import AuthSession, Invitation, Membership, OneTimeToken, Organization, User
from app.modules.auth import service
from app.modules.billing import service as billing
from app.modules.governance.audit import audit, audit_standalone
from app.schemas.auth import (AcceptInviteIn, ChangePasswordIn, ForgotIn, LoginIn, MfaCodeIn, ProfileIn, RefreshIn,
                              RegisterIn, ResetIn, SwitchOrgIn, VerifyEmailIn)
from app.utils import totp
from app.utils.email import send_email

router = APIRouter(prefix="/auth", tags=["Authentication"])
log = get_logger("security")


def _user_payload(user, org, mem):
    return {"user": {"id": user.id, "email": user.email, "full_name": user.full_name, "email_verified": user.email_verified, "mfa_enabled": user.mfa_enabled},
            "organization": {"id": org.id, "name": org.name, "slug": org.slug}, "role": mem.role, "attributes": mem.attributes or {}}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    org, user, token = service.register_org(db, body.org_name, body.email, body.password, body.full_name)
    mem = db.query(Membership).filter_by(user_id=user.id, org_id=org.id).one()
    tokens = service.issue_session(db, user, org, mem.role, request.headers.get("user-agent", ""), request.client.host if request.client else "")
    db.commit()
    out = {**tokens, **_user_payload(user, org, mem)}
    if settings.expose_dev_tokens:
        out["dev_verification_token"] = token
    return out


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user, org, mem, tokens = service.authenticate(db, body.email, body.password, body.org_id, body.mfa_code,
                                                  request.headers.get("user-agent", ""), request.client.host if request.client else "")
    return {**tokens, **_user_payload(user, org, mem)}


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    h = sha256(body.refresh_token)
    sess = db.execute(select(AuthSession).where(AuthSession.refresh_hash == h)).scalar_one_or_none()
    if not sess:
        raise HTTPException(401, "Invalid refresh token")
    if sess.revoked:  # token reuse => assume theft, revoke every session of the user
        db.query(AuthSession).filter_by(user_id=sess.user_id).update({"revoked": True})
        db.commit()
        log.warning("refresh token reuse detected user=%s", sess.user_id, extra={"operation": "auth.refresh", "outcome": "denied"})
        audit_standalone(sess.org_id, sess.user_id, "auth.refresh_reuse", "session", sess.id, "denied")
        raise HTTPException(401, "Refresh token has been revoked")
    if sess.expires_at < utcnow():
        raise HTTPException(401, "Refresh token expired")
    user, org = db.get(User, sess.user_id), db.get(Organization, sess.org_id)
    mem = db.query(Membership).filter_by(user_id=sess.user_id, org_id=sess.org_id, status="active").first()
    if not (user and user.status == "active" and mem and org.status == "active"):
        raise HTTPException(401, "Account no longer active")
    sess.revoked = True  # rotation
    tokens = service.issue_session(db, user, org, mem.role, sess.user_agent, sess.ip)
    db.commit()
    return tokens


@router.post("/logout")
def logout(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    db.query(AuthSession).filter_by(id=p.session_id).update({"revoked": True})
    audit(db, p.org_id, p.user_id, "auth.logout", "session", p.session_id)
    db.commit()
    return {"ok": True}


@router.post("/logout-all")
def logout_all(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.query(AuthSession).filter_by(user_id=p.user_id, revoked=False).update({"revoked": True})
    audit(db, p.org_id, p.user_id, "auth.logout_all", "user", p.user_id, details={"sessions": n})
    db.commit()
    return {"revoked": n}


@router.get("/sessions")
def sessions(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.query(AuthSession).filter_by(user_id=p.user_id, revoked=False).order_by(AuthSession.created_at.desc()).all()
    return [{"id": s.id, "created_at": s.created_at, "user_agent": s.user_agent, "ip": s.ip, "current": s.id == p.session_id} for s in rows if s.expires_at > utcnow()]


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    s = db.query(AuthSession).filter_by(id=session_id, user_id=p.user_id).first()
    if not s:
        raise HTTPException(404, "Session not found")
    s.revoked = True
    audit(db, p.org_id, p.user_id, "auth.session_revoked", "session", session_id)
    db.commit()
    return {"ok": True}


@router.post("/switch-org")
def switch_org(body: SwitchOrgIn, request: Request, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    mem = db.query(Membership).filter_by(user_id=p.user_id, org_id=body.org_id, status="active").first()
    if not mem:
        raise HTTPException(403, "You are not a member of that organization")
    org = db.get(Organization, body.org_id)
    if org.status != "active":
        raise HTTPException(403, "Organization is suspended")
    tokens = service.issue_session(db, p.user, org, mem.role, request.headers.get("user-agent", ""))
    audit(db, org.id, p.user_id, "auth.switch_org", "organization", org.id)
    db.commit()
    return {**tokens, **_user_payload(p.user, org, mem)}


@router.get("/me")
def me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    from app.core.permissions import ROLE_PERMISSIONS
    orgs = db.execute(select(Organization, Membership.role).join(Membership, Membership.org_id == Organization.id)
                      .where(Membership.user_id == p.user_id, Membership.status == "active")).all()
    return {**_user_payload(p.user, p.org, p.membership), "permissions": sorted(ROLE_PERMISSIONS[p.role]),
            "organizations": [{"id": o.id, "name": o.name, "role": r} for o, r in orgs], "profile": p.user.profile}


@router.patch("/me")
def update_me(body: ProfileIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if body.full_name is not None:
        p.user.full_name = body.full_name
    if body.profile is not None:
        p.user.profile = {k: str(v)[:200] for k, v in list(body.profile.items())[:20]}
    db.merge(p.user)
    audit(db, p.org_id, p.user_id, "user.profile_updated", "user", p.user_id)
    db.commit()
    return {"ok": True}


@router.post("/verify-email")
def verify_email(body: VerifyEmailIn, db: Session = Depends(get_db)):
    t = db.execute(select(OneTimeToken).where(OneTimeToken.token_hash == sha256(body.token), OneTimeToken.purpose == "verify_email")).scalar_one_or_none()
    if not t or t.used or t.expires_at < utcnow():
        raise HTTPException(400, "Invalid or expired verification token")
    t.used = True
    db.get(User, t.user_id).email_verified = True
    db.commit()
    return {"verified": True}


@router.post("/resend-verification")
def resend_verification(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    token = service.create_one_time_token(db, p.user, "verify_email", 48)
    db.commit()
    send_email(p.user.email, "Verify your PropIntel AI email", f"Your verification token: {token}")
    return {"sent": True, **({"dev_verification_token": token} if settings.expose_dev_tokens else {})}


@router.post("/forgot-password")
def forgot_password(body: ForgotIn, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == body.email.lower())).scalar_one_or_none()
    out = {"message": "If the account exists, a reset link has been sent."}
    if user and user.status == "active":
        token = service.create_one_time_token(db, user, "reset_password", 1)
        db.commit()
        send_email(user.email, "Reset your PropIntel AI password", f"Your reset token: {token}")
        if settings.expose_dev_tokens:
            out["dev_reset_token"] = token
    return out


@router.post("/reset-password")
def reset_password(body: ResetIn, db: Session = Depends(get_db)):
    t = db.execute(select(OneTimeToken).where(OneTimeToken.token_hash == sha256(body.token), OneTimeToken.purpose == "reset_password")).scalar_one_or_none()
    if not t or t.used or t.expires_at < utcnow():
        raise HTTPException(400, "Invalid or expired reset token")
    user = db.get(User, t.user_id)
    user.password_hash = hash_password(body.new_password)
    user.failed_logins, user.locked_until = 0, None
    t.used = True
    db.query(AuthSession).filter_by(user_id=user.id).update({"revoked": True})  # revoke all sessions
    audit(db, None, user.id, "auth.password_reset", "user", user.id)
    db.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(body: ChangePasswordIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, p.user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user = db.get(User, p.user_id)
    user.password_hash = hash_password(body.new_password)
    db.query(AuthSession).filter(AuthSession.user_id == user.id, AuthSession.id != p.session_id).update({"revoked": True})
    audit(db, p.org_id, p.user_id, "auth.password_changed", "user", p.user_id)
    db.commit()
    return {"ok": True}


@router.post("/invitations/accept")
def accept_invitation(body: AcceptInviteIn, request: Request, db: Session = Depends(get_db)):
    inv = db.execute(select(Invitation).where(Invitation.token_hash == sha256(body.token))).scalar_one_or_none()
    if not inv or inv.status != "pending" or inv.expires_at < utcnow():
        raise HTTPException(400, "Invalid or expired invitation")
    billing.check_limit(db, inv.org_id, "users")
    user = db.execute(select(User).where(User.email == inv.email.lower())).scalar_one_or_none()
    if user:
        if not verify_password(body.password, user.password_hash):
            raise HTTPException(401, "Existing account: supply your current password to accept")
    else:
        user = User(email=inv.email.lower(), password_hash=hash_password(body.password), full_name=body.full_name, email_verified=True)
        db.add(user)
        db.flush()
    existing = db.query(Membership).filter_by(org_id=inv.org_id, user_id=user.id).first()
    if existing:
        existing.role, existing.status = inv.role, "active"
        mem = existing
    else:
        mem = Membership(org_id=inv.org_id, user_id=user.id, role=inv.role)
        db.add(mem)
    inv.status = "accepted"
    org = db.get(Organization, inv.org_id)
    audit(db, org.id, user.id, "org.invitation_accepted", "invitation", inv.id, details={"role": inv.role})
    tokens = service.issue_session(db, user, org, mem.role, request.headers.get("user-agent", ""))
    db.commit()
    return {**tokens, **_user_payload(user, org, mem)}


# ---- MFA (TOTP) -----------------------------------------------------------------------------------------------
@router.post("/mfa/setup")
def mfa_setup(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    secret = totp.new_secret()
    user = db.get(User, p.user_id)
    user.mfa_secret_enc = encrypt_secret(secret)
    db.commit()
    return {"secret": secret, "otpauth_uri": f"otpauth://totp/PropIntel:{p.user.email}?secret={secret}&issuer=PropIntel"}


@router.post("/mfa/enable")
def mfa_enable(body: MfaCodeIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    user = db.get(User, p.user_id)
    if not user.mfa_secret_enc or not totp.verify(decrypt_secret(user.mfa_secret_enc), body.code):
        raise HTTPException(400, "Invalid code")
    user.mfa_enabled = True
    audit(db, p.org_id, p.user_id, "auth.mfa_enabled", "user", p.user_id)
    db.commit()
    return {"mfa_enabled": True}


@router.post("/mfa/disable")
def mfa_disable(body: MfaCodeIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    user = db.get(User, p.user_id)
    if not user.mfa_enabled or not totp.verify(decrypt_secret(user.mfa_secret_enc), body.code):
        raise HTTPException(400, "Invalid code")
    user.mfa_enabled, user.mfa_secret_enc = False, None
    audit(db, p.org_id, p.user_id, "auth.mfa_disabled", "user", p.user_id)
    db.commit()
    return {"mfa_enabled": False}


# ---- OAuth2 / OIDC (requires an external identity provider) ---------------------------------------------------
@router.get("/oidc/login")
def oidc_login():
    from app.modules.auth import oidc
    return {"authorization_url": oidc.authorization_url()}


@router.get("/oidc/callback")
def oidc_callback(code: str, request: Request, db: Session = Depends(get_db)):
    from app.modules.auth import oidc
    claims = oidc.exchange_code(code)
    user = db.execute(select(User).where(User.email == claims["email"].lower())).scalar_one_or_none()
    if not user:
        raise HTTPException(403, "No PropIntel account is linked to this identity (ask an admin for an invitation)")
    mem = db.query(Membership).filter_by(user_id=user.id, status="active").first()
    if user.status != "active" or not mem:
        raise HTTPException(403, "Account inactive")
    user.oidc_subject, user.oidc_issuer = claims.get("sub"), settings.oidc_issuer
    org = db.get(Organization, mem.org_id)
    tokens = service.issue_session(db, user, org, mem.role)
    audit(db, org.id, user.id, "auth.oidc_login", "user", user.id)
    db.commit()
    return {**tokens, **_user_payload(user, org, mem)}
