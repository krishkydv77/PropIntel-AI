"""OAuth2 / OIDC authorization-code integration (Google, Azure AD, Okta, Keycloak...). Needs OIDC_* settings."""
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

from app.core.config import settings


def _discovery() -> dict:
    if not (settings.oidc_issuer and settings.oidc_client_id and settings.oidc_client_secret and settings.oidc_redirect_uri):
        raise HTTPException(501, "OIDC is not configured (set OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_REDIRECT_URI)")
    try:
        r = httpx.get(settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=10)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"OIDC discovery failed: {e}") from e


def authorization_url() -> str:
    d = _discovery()
    q = urlencode({"client_id": settings.oidc_client_id, "response_type": "code", "scope": "openid email profile",
                   "redirect_uri": settings.oidc_redirect_uri})
    return f"{d['authorization_endpoint']}?{q}"


def exchange_code(code: str) -> dict:
    d = _discovery()
    try:
        r = httpx.post(d["token_endpoint"], data={"grant_type": "authorization_code", "code": code, "redirect_uri": settings.oidc_redirect_uri,
                                                    "client_id": settings.oidc_client_id, "client_secret": settings.oidc_client_secret}, timeout=15)
        r.raise_for_status()
        id_token = r.json()["id_token"]
        key = jwt.PyJWKClient(d["jwks_uri"]).get_signing_key_from_jwt(id_token)
        claims = jwt.decode(id_token, key.key, algorithms=["RS256", "ES256"], audience=settings.oidc_client_id, issuer=d["issuer"])
    except (httpx.HTTPError, jwt.PyJWTError, KeyError) as e:
        raise HTTPException(401, "OIDC token validation failed") from e
    if not claims.get("email") or claims.get("email_verified") is False:
        raise HTTPException(403, "Identity provider did not supply a verified email")
    return claims
