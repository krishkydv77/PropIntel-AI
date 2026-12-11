"""Celery worker (optional). Start with:  celery -A app.workers.celery_app.celery_app worker -l info
Requires Redis (REDIS_URL) and JOB_BACKEND=celery on the API."""
from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings
from app.core.logger import setup_logging

celery_app = Celery("propintel", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(task_serializer="json", accept_content=["json"], worker_hijack_root_logger=False, task_acks_late=True,
                       task_reject_on_worker_lost=True, broker_connection_retry_on_startup=True,
                       beat_schedule={"scheduled-sources": {"task": "propintel.run", "schedule": 60.0, "args": ["scheduler.tick"]},
                                      "sla-escalation": {"task": "propintel.run", "schedule": 900.0, "args": ["governance.escalate"]},
                                      "retention": {"task": "propintel.run", "schedule": 86400.0, "args": ["governance.retention"]}})


@worker_process_init.connect
def _init(**_):
    setup_logging(force=True)  # each forked worker gets its own handlers (no duplicated/leaked file handles)


@celery_app.task(name="propintel.run", bind=True, max_retries=3, default_retry_delay=30)
def run(self, name, *args):
    from app.workers import jobs
    import app.workers.registry  # noqa: F401  (imports all job modules so REGISTRY is populated)
    return jobs.REGISTRY[name](*args)
