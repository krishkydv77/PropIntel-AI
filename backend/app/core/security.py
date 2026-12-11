"""Password hashing, JWT tokens, opaque tokens and symmetric encryption for connector credentials."""
import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _prehash(password: str) -> bytes:  # avoids bcrypt's 72-byte limit
    return base64.b64encode(hashlib.sha256(password.encode()).digest())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_prehash(password), hashed.encode())
    except ValueError:
        return False


def validate_password_strength(password: str) -> list[str]:
    errs = []
    if len(password) < settings.password_min_length:
        errs.append(f"at least {settings.password_min_length} characters")
    if not any(c.isdigit() for c in password):
        errs.append("a digit")
    if not any(c.isalpha() for c in password):
        errs.append("a letter")
    if password.lower() == password or password.upper() == password:
        errs.append("both upper and lower case letters")
    return errs


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def random_token(n: int = 32) -> str:
    return secrets.token_urlsafe(n)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC everywhere (MySQL DATETIME)


def create_access_token(user_id: str, org_id: str, role: str, session_id: str) -> tuple[str, int]:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)
    payload = {"sub": user_id, "org": org_id, "role": role, "sid": session_id, "typ": "access",
               "jti": secrets.token_hex(8), "iat": datetime.now(timezone.utc), "exp": exp}
    return jwt.encode(payload, settings.secret_key, algorithm="HS256"), settings.access_token_minutes * 60


def decode_access_token(token: str) -> dict:
    data = jwt.decode(token, settings.secret_key, algorithms=["HS256"], options={"require": ["exp", "sub", "sid"]})
    if data.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return data


def _fernet() -> Fernet:
    key = settings.encryption_key or settings.secret_key
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("cannot decrypt stored credential (wrong key?)") from e


def hmac_sha256_hex(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def safe_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
