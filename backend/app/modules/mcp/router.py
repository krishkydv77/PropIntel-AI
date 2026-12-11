from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, bearer, principal_from_jwt, require
from app.core import context
from app.core.database import get_db
from app.core.security import random_token, sha256, utcnow
from app.models import ApiToken, Membership, Organization, User
from app.modules.governance.audit import audit
from app.modules.mcp import tools

router = APIRouter(prefix="/mcp", tags=["MCP"])
PREFIX = "pimcp_"


def authenticate_api_token(db: Session, raw: str) -> tuple[Principal, ApiToken]:
    t = db.query(ApiToken).filter_by(token_hash=sha256(raw)).first()
    bad = HTTPException(401, "Invalid MCP token")
    if not t or t.revoked or (t.expires_at and t.expires_at < utcnow()):
        raise bad
    user, org = db.get(User, t.user_id), db.get(Organization, t.org_id)
    mem = db.query(Membership).filter_by(user_id=t.user_id, org_id=t.org_id, status="active").first()
    if not (user and user.status == "active" and mem and org.status == "active"):
        raise bad
    context.set_context(org_id=org.id, user_id=user.id)
    return Principal(user, org, mem, f"mcp:{t.id}"), t


def mcp_principal(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)):
    if cred and cred.credentials.startswith(PREFIX):
        p, t = authenticate_api_token(db, cred.credentials)
        return p, list(t.scopes or ["read"]), f"token:{t.id}"
    p = principal_from_jwt(request, cred, db)
    return p, ["read"], f"user:{p.user_id}"  # UI sessions are read-only for MCP tools


class TokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    write: bool = False
    expires_days: int = Field(default=30, ge=1, le=365)


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, p: Principal = Depends(require("mcp:use")), db: Session = Depends(get_db)):
    raw = PREFIX + random_token(32)
    t = ApiToken(org_id=p.org_id, user_id=p.user_id, name=body.name, token_hash=sha256(raw), scopes=["read", "write"] if body.write else ["read"], expires_at=utcnow() + timedelta(days=body.expires_days))
    db.add(t)
    db.flush()
    audit(db, p.org_id, p.user_id, "mcp.token_created", "api_token", t.id, details={"scopes": t.scopes})
    db.commit()
    return {"id": t.id, "token": raw, "scopes": t.scopes, "expires_at": t.expires_at, "note": "Store this token now; it cannot be shown again."}


@router.get("/tokens")
def list_tokens(p: Principal = Depends(require("mcp:use")), db: Session = Depends(get_db)):
    return [{"id": t.id, "name": t.name, "scopes": t.scopes, "expires_at": t.expires_at, "revoked": t.revoked, "created_at": t.created_at}
            for t in db.query(ApiToken).filter_by(org_id=p.org_id, user_id=p.user_id).order_by(ApiToken.created_at.desc())]


@router.delete("/tokens/{token_id}")
def revoke_token(token_id: str, p: Principal = Depends(require("mcp:use")), db: Session = Depends(get_db)):
    t = db.query(ApiToken).filter_by(id=token_id, org_id=p.org_id, user_id=p.user_id).first()
    if not t:
        raise HTTPException(404, "Token not found")
    t.revoked = True
    audit(db, p.org_id, p.user_id, "mcp.token_revoked", "api_token", t.id)
    db.commit()
    return {"ok": True}


@router.get("/tools")
def list_tools(p: Principal = Depends(require("mcp:use"))):
    return tools.describe()


class CallIn(BaseModel):
    tool: str
    arguments: dict = {}


@router.post("/call")
def call_tool(body: CallIn, auth=Depends(mcp_principal), db: Session = Depends(get_db)):
    p, scopes, key = auth
    try:
        return {"tool": body.tool, "result": tools.call(db, p, scopes, body.tool, body.arguments, key)}
    except tools.ToolError as e:
        raise HTTPException(e.code, str(e))
