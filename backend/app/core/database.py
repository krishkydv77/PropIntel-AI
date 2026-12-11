from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str | None = None):
    url = url or settings.database_url
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False}, echo=settings.db_echo)

        @event.listens_for(eng, "connect")
        def _fk(dbapi_conn, _):  # enforce FK constraints on SQLite like MySQL does
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
        return eng
    return create_engine(url, pool_size=settings.db_pool_size, max_overflow=10, pool_pre_ping=True,
                         pool_recycle=1800, echo=settings.db_echo)


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    """One session per request; closed (and its connection returned) in all cases so no tenant state leaks."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
