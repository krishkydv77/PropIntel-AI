from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logger import get_logger
from app.core.security import (create_access_token, hash_password, random_token, sha256, utcnow, verify_password,
                               decrypt_secret)
from app.models import AuthSession, Invitation, Membership, OneTimeToken, Organization, User
from app.modules.billing import service as billing
from app.modules.governance.audit import audit, audit_standalone
from app.utils import totp
from app.utils.email import send_email
import re

log = get_logger("security")
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "org"
    return base


def create_one_time_token(db: Session, user: User, purpose: str, hours: int) -> str:
    raw = random_token()
    db.add(OneTimeToken(user_id=user.id, purpose=purpose, token_hash=sha256(raw), expires_at=utcnow() + timedelta(hours=hours)))
    return raw


def register_org(db: Session, org_name: str, email: str, password: str, full_name: str):
    email = email.lower()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(409, "An account with this email already exists")
    slug, i = slugify(org_name), 1
    while db.execute(select(Organization).where(Organization.slug == slug)).scalar_one_or_none():
        i += 1
        slug = f"{slugify(org_name)}-{i}"
    org = Organization(name=org_name.strip(), slug=slug, settings={})
    user = User(email=email, password_hash=hash_password(password), full_name=full_name.strip(), email_verified=not settings.require_email_verification)
    db.add_all([org, user])
    db.flush()
    db.add(Membership(org_id=org.id, user_id=user.id, role="org_admin"))
    billing.start_trial(db, org.id)
    token = create_one_time_token(db, user, "verify_email", 48)
    audit(db, org.id, user.id, "org.registered", "organization", org.id, details={"email_domain": email.split("@")[-1]})
    db.flush()
    send_email(email, "Verify your PropIntel AI email", f"Your verification token: {token}")
    return org, user, token


def issue_session(db: Session, user: User, org: Organization, role: str, ua="", ip=""):
    refresh = random_token(48)
    sess = AuthSession(user_id=user.id, org_id=org.id, refresh_hash=sha256(refresh), user_agent=ua[:300], ip=ip[:64],
                       expires_at=utcnow() + timedelta(days=settings.refresh_token_days))
    db.add(sess)
    db.flush()
    access, ttl = create_access_token(user.id, org.id, role, sess.id)
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": ttl, "session_id": sess.id}


def authenticate(db: Session, email: str, password: str, org_id=None, mfa_code=None, ua="", ip=""):
    email = email.lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    bad = HTTPException(401, "Incorrect email or password")
    if not user:
        verify_password(password, _DUMMY_HASH)  # constant-time-ish
        audit_standalone(None, None, "auth.login", "user", "", "failure", {"reason": "unknown_email"})
        raise bad
    if user.locked_until and user.locked_until > utcnow():
        audit_standalone(None, user.id, "auth.login", "user", user.id, "denied", {"reason": "locked"})
        raise HTTPException(423, "Account temporarily locked due to repeated failed logins. Try again later.")
    if not verify_password(password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= settings.max_failed_logins:
            user.locked_until = utcnow() + timedelta(minutes=settings.lockout_minutes)
            user.failed_logins = 0
            log.warning("account locked after repeated failures user=%s", user.id, extra={"operation": "auth.lockout", "outcome": "denied"})
        db.commit()
        audit_standalone(None, user.id, "auth.login", "user", user.id, "failure", {"reason": "bad_password"})
        raise bad
    if user.status != "active":
        raise HTTPException(403, f"Account is {user.status}")
    if settings.require_email_verification and not user.email_verified:
        raise HTTPException(403, "Email address is not verified")
    if user.mfa_enabled:
        if not mfa_code:
            raise HTTPException(401, "MFA code required", headers={"X-MFA-Required": "true"})
        if not totp.verify(decrypt_secret(user.mfa_secret_enc), mfa_code):
            audit_standalone(None, user.id, "auth.mfa", "user", user.id, "failure")
            raise HTTPException(401, "Invalid MFA code")
    q = select(Membership).where(Membership.user_id == user.id, Membership.status == "active")
    if org_id:
        q = q.where(Membership.org_id == org_id)
    mem = db.execute(q.order_by(Membership.created_at)).scalars().first()
    if not mem:
        raise HTTPException(403, "No active organization membership")
    org = db.get(Organization, mem.org_id)
    if org.status != "active":
        raise HTTPException(403, "Organization is suspended")
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, utcnow()
    tokens = issue_session(db, user, org, mem.role, ua, ip)
    audit(db, org.id, user.id, "auth.login", "user", user.id)
    db.commit()
    return user, org, mem, tokens
