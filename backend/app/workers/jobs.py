"""Background job dispatch: inline (tests), thread pool (default, no extra infra) or Celery + Redis (production scale)."""
from concurrent.futures import ThreadPoolExecutor

from app.core.config import settings
from app.core.logger import get_logger

log = get_logger("ingestion")
_pool: ThreadPoolExecutor | None = None
REGISTRY = {}


def register(name):
    def deco(fn):
        REGISTRY[name] = fn
        return fn
    return deco


def _safe(name, fn, args):
    try:
        fn(*args)
    except Exception:
        log.error("background job %s crashed", name, exc_info=True, extra={"operation": f"job.{name}", "outcome": "failure"})


def submit(name: str, *args):
    fn = REGISTRY[name]
    backend = settings.job_backend
    if backend == "celery":
        from app.workers.celery_app import run as celery_run
        celery_run.apply_async(args=[name, *args])  # honours CELERY eager mode in tests
    elif backend == "inline":
        _safe(name, fn, args)
    else:
        global _pool
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="propintel-job")
        _pool.submit(_safe, name, fn, args)
