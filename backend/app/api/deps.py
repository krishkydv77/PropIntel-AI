"""Authentication + tenant context + permission dependencies.

Tenant context is derived ONLY from the signed access token + a live DB check of session, user and membership.
Client-supplied organization ids (headers/body/query) are never trusted."""
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core import context
from app.core.database import get_db
from app.core.logger import get_logger
from app.core.permissions import has_permission
from app.core.security import decode_access_token
from app.models import AuthSession, Membership, Organization, User
from app.modules.billing import service as billing
from app.modules.governance.audit import audit_standalone

bearer = HTTPBearer(auto_error=False)
seclog = get_logger("security")


@dataclass
class Principal:
    user: User
    org: Organization
    membership: Membership
    session_id: str

    @property
    def user_id(self): return self.user.id
    @property
    def org_id(self): return self.org.id
    @property
    def role(self): return self.membership.role
    @property
    def attributes(self): return self.membership.attributes or {}
    def can(self, perm: str) -> bool: return has_permission(self.role, perm)


def principal_from_jwt(request: Request, cred: HTTPAuthorizationCredentials | None, db: Session) -> Principal:
    unauth = HTTPException(401, "Invalid or expired credentials", headers={"WWW-Authenticate": "Bearer"})
    if not cred:
        raise unauth
    try:
        claims = decode_access_token(cred.credentials)
    except jwt.PyJWTError:
        seclog.warning("invalid access token presented", extra={"operation": "auth.token", "outcome": "denied"})
        raise unauth
    sess = db.get(AuthSession, claims["sid"])
    if not sess or sess.revoked or sess.user_id != claims["sub"] or sess.org_id != claims["org"]:
        raise unauth
    user = db.get(User, claims["sub"])
    org = db.get(Organization, claims["org"])
    mem = db.query(Membership).filter_by(user_id=claims["sub"], org_id=claims["org"]).first()
    if not (user and org and mem) or user.status != "active" or mem.status != "active":
        raise unauth
    if org.status != "active" or org.deleted_at:
        raise HTTPException(403, "Organization is suspended")
    p = Principal(user, org, mem, sess.id)
    context.set_context(org_id=org.id, user_id=user.id)
    request.state.principal = p
    if billing.api_limit_exceeded(db, org.id):
        raise HTTPException(429, "Monthly API usage limit reached for your plan")
    billing.record_api_call(org.id)
    return p


def get_principal(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> Principal:
    return principal_from_jwt(request, cred, db)


def require(*perms: str):
    """Dependency factory: principal must hold ALL given permissions."""
    def dep(principal: Principal = Depends(get_principal)) -> Principal:
        for perm in perms:
            if not principal.can(perm):
                seclog.warning("permission denied perm=%s role=%s", perm, principal.role, extra={"operation": "authz", "outcome": "denied"})
                audit_standalone(principal.org_id, principal.user_id, "authz.denied", "permission", perm, "denied", {"role": principal.role})
                raise HTTPException(403, f"Permission '{perm}' is required")
        return principal
    return dep
