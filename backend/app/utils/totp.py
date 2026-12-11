"""RFC 6238 TOTP (MFA-ready architecture, no external dependency)."""
import base64
import hmac
import secrets
import struct
import time


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", counter), "sha1").digest()
    o = h[-1] & 0xF
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000).zfill(6)


def now_code(secret: str) -> str:
    return _code(secret, int(time.time() // 30))


def verify(secret: str, code: str, window: int = 1) -> bool:
    c = int(time.time() // 30)
    return any(hmac.compare_digest(_code(secret, c + d), str(code).strip()) for d in range(-window, window + 1))
