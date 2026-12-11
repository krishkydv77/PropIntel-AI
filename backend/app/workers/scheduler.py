"""Lightweight scheduler: periodically enqueues imports for sources with schedule_minutes (thread-based; Celery beat can replace it)."""
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.logger import get_logger
from app.core.security import utcnow
from app.models import DataSource
from app.workers.jobs import register

log = get_logger("ingestion")
_started = False


@register("scheduler.tick")
def tick():
    from app.modules.connectors.service import run_source
    db = SessionLocal()
    try:
        due = db.execute(select(DataSource).where(DataSource.active.is_(True), DataSource.schedule_minutes.is_not(None))).scalars().all()
        for s in due:
            if s.last_run_at is None or s.last_run_at + timedelta(minutes=s.schedule_minutes) <= utcnow():
                s.last_run_at = utcnow()
                db.commit()
                try:
                    run_source(s.id, None)
                except Exception:
                    log.error("scheduled run failed source=%s", s.id, exc_info=True, extra={"operation": "scheduler.run", "outcome": "failure"})
    finally:
        db.close()


def start_scheduler(interval=60):
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            time.sleep(interval)
            try:
                tick()
            except Exception:
                log.error("scheduler tick failed", exc_info=True)
    threading.Thread(target=loop, daemon=True, name="propintel-scheduler").start()
