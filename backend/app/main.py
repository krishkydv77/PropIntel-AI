from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.logger import get_logger, setup_logging
from app.middleware.core import RateLimitMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware

setup_logging()
log = get_logger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting %s v%s env=%s db=%s", settings.app_name, settings.app_version, settings.environment, engine.dialect.name)
    if settings.sentry_dsn:
        try:
            import sentry_sdk
            sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.environment, traces_sample_rate=0.1, send_default_pii=False)
        except Exception:
            log.error("sentry init failed", exc_info=True)
    try:
        from app.core.telemetry import setup_tracing
        setup_tracing(app)
    except Exception:
        log.warning("tracing not enabled", exc_info=True)
    try:  # build the vector client and embedder once, before any traffic arrives
        from app.modules.rag.embeddings import get_embedder
        from app.modules.rag.vectorstore import get_vector_store
        get_embedder(); get_vector_store().ping()
    except Exception:
        log.error("vector store warm-up failed (RAG will be unavailable until fixed)", exc_info=True)
    try:
        from app.modules.billing.service import ensure_plans
        with SessionLocal() as db:
            ensure_plans(db)
    except Exception:
        log.error("could not seed plans (has `alembic upgrade head` been run?)", exc_info=True)
    if settings.scheduler_enabled:
        from app.workers.scheduler import start_scheduler
        start_scheduler()
    yield
    from app.modules.billing.service import flush_api_calls
    flush_api_calls()
    log.info("shutdown complete")


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan,
                  docs_url=None if settings.is_production else "/docs", redoc_url=None, openapi_url=None if settings.is_production else "/openapi.json")
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"])
    app.add_middleware(RequestContextMiddleware)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        errs = [{"loc": [str(x) for x in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": "Validation failed", "errors": errs}, status_code=422)

    from app.api.router import api_router
    app.include_router(api_router)

    @app.get("/health", tags=["System"])
    def health():
        return {"status": "ok", "version": settings.app_version}

    @app.get("/ready", tags=["System"])
    def ready():
        checks = {}
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as e:  # noqa: BLE001
            checks["database"] = f"error: {type(e).__name__}"
        try:
            from app.modules.rag.vectorstore import get_vector_store
            get_vector_store().ping()
            checks["vector_store"] = f"ok ({settings.vector_backend})"
        except Exception as e:  # noqa: BLE001
            checks["vector_store"] = f"error: {type(e).__name__}"
        ok = all(v.startswith("ok") for v in checks.values())
        return JSONResponse({"status": "ready" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)

    if settings.metrics_enabled:
        @app.get("/metrics", include_in_schema=False)
        def metrics():
            from app.core.telemetry import render_metrics
            return Response(render_metrics(), media_type="text/plain; version=0.0.4")

    fe = Path(settings.frontend_dir)
    if (fe / "index.html").exists():
        app.mount("/static", StaticFiles(directory=fe / "src"), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(fe / "index.html", headers={"Cache-Control": "no-cache"})
    return app


app = create_app()
