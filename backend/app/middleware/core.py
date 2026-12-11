import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core import context
from app.core.config import settings
from app.core.logger import get_logger

log = get_logger("api")
seclog = get_logger("security")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Request id + correlation id, timing, structured access log, unhandled-error safety net."""

    async def dispatch(self, request: Request, call_next):
        rid = context.new_id()
        cid = request.headers.get("x-correlation-id", rid)[:64]
        context.set_context(request_id=rid, correlation_id=cid, org_id="-", user_id="-")
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.error("unhandled exception %s %s", request.method, request.url.path, exc_info=True,
                      extra={"operation": "http.request", "outcome": "failure", "duration_ms": (time.perf_counter() - start) * 1000})
            response = JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500)
        dur = (time.perf_counter() - start) * 1000
        if settings.metrics_enabled:
            from app.core.telemetry import HTTP_LATENCY, HTTP_REQUESTS
            HTTP_REQUESTS.labels(request.method, str(response.status_code)).inc()
            HTTP_LATENCY.labels(request.method).observe(dur / 1000)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Correlation-ID"] = cid
        if not request.url.path.startswith(("/static", "/health")):
            level = log.error if response.status_code >= 500 else log.warning if response.status_code >= 400 else log.info
            level("%s %s -> %s", request.method, request.url.path, response.status_code,
                  extra={"operation": "http.request", "duration_ms": dur, "outcome": "success" if response.status_code < 400 else "failure"})
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "geolocation=(), camera=(), microphone=()")
        h.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'")
        if settings.is_production:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api"):
            h.setdefault("Cache-Control", "no-store")
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window per client IP. Auth endpoints get a much stricter limit (brute-force protection).
    In-memory (per process); use a gateway/Redis limiter when running many replicas."""
    hits: dict = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        if not settings.rate_limit_enabled or not request.url.path.startswith("/api"):
            return await call_next(request)
        ip = request.client.host if request.client else "?"
        is_auth = request.url.path.startswith("/api/v1/auth/") and request.method == "POST" and not request.url.path.endswith(("/refresh", "/logout"))
        limit = settings.auth_rate_limit_per_minute if is_auth else settings.rate_limit_per_minute
        key = f"{ip}:{'auth' if is_auth else 'api'}"
        now, q = time.time(), self.hits[key]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
            seclog.warning("rate limit exceeded ip=%s path=%s", ip, request.url.path, extra={"operation": "ratelimit", "outcome": "denied"})
            return JSONResponse({"detail": "Too many requests"}, status_code=429, headers={"Retry-After": "60"})
        q.append(now)
        return await call_next(request)
