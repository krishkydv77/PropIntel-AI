from __future__ import annotations
import functools
import gzip
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core import context
from app.core.config import settings

CATEGORIES = ("app", "api", "database", "ingestion", "ai_workflow", "security", "audit", "errors")
_LOCK = threading.RLock()
_CONFIGURED: dict[str, logging.Logger] = {}
_STDERR_WARNED: set[str] = set()

#  redaction
_SENSITIVE_KEYS = re.compile(r"(pass(word|wd)?|secret|token|api[_-]?key|authorization|credential|card|cvv|signature|"
                             r"refresh|private[_-]?key|dsn|document_text|payload)", re.I)
_PATTERNS = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(://[^:/\s@]+:)([^@/\s]+)(@)"), r"\1[REDACTED]\3"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgsk_[0-9A-Za-z]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bsk-[0-9A-Za-z_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token|authorization|signature)\b(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"),
     r"\1\2[REDACTED]"),
    (re.compile(r"(?<![\w-])(?:\d{4}[ -]){3}\d{4}(?![\w-])|(?<![\w-])\d{15,16}(?![\w-])"), "[REDACTED_CARD]"),
]


def redact(text) -> str:
    s = text if isinstance(text, str) else str(text)
    for pat, repl in _PATTERNS:
        s = pat.sub(repl, s)
    return s


def redact_obj(obj, _depth=0):
    if _depth > 6:
        return "[TRUNCATED]"
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if _SENSITIVE_KEYS.search(str(k)) else redact_obj(v, _depth + 1)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [redact_obj(v, _depth + 1) for v in obj]
    if isinstance(obj, str):
        return redact(obj)
    return obj


#  filters / formatting
class ContextFilter(logging.Filter):
    """Injects request/correlation/org/user context and applies redaction exactly once per record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_pi_processed", False):
            return True
        record._pi_processed = True
        record.request_id = context.request_id_var.get()
        record.correlation_id = context.correlation_id_var.get()
        record.org_id = getattr(record, "org_id", None) or context.org_id_var.get()
        record.user_id = getattr(record, "user_id", None) or context.user_id_var.get()
        record.operation = getattr(record, "operation", "-")
        record.duration_ms = getattr(record, "duration_ms", None)
        record.outcome = getattr(record, "outcome", "-")
        try:
            msg = record.getMessage()
        except Exception:  # malformed format args must never break logging
            msg = str(record.msg)
        record.msg, record.args = redact(msg), ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def _ts(record) -> str:
    return datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _md_escape(s: str) -> str:
    return s.replace("\r", " ").replace("\n", " ⏎ ").replace("|", "\\|")


def format_markdown(record: logging.LogRecord) -> str:
    dur = f"{record.duration_ms:.1f}ms" if record.duration_ms is not None else "-"
    line = (f"- `{_ts(record)}` **{record.levelname}** `{record.module}.{record.funcName}` "
            f"req=`{record.request_id}` corr=`{record.correlation_id}` org=`{record.org_id}` user=`{record.user_id}` "
            f"op=`{record.operation}` outcome=`{record.outcome}` dur={dur} — {_md_escape(record.msg)}\n")
    if record.exc_text:
        line += "\n  ```text\n" + "\n".join("  " + l for l in record.exc_text.splitlines()) + "\n  ```\n\n"
    return line


def format_json(record: logging.LogRecord) -> str:
    d = {"timestamp": _ts(record), "level": record.levelname, "logger": record.name, "module": record.module,
         "function": record.funcName, "request_id": record.request_id, "correlation_id": record.correlation_id,
         "org_id": record.org_id, "user_id": record.user_id, "operation": record.operation,
         "outcome": record.outcome, "duration_ms": record.duration_ms, "message": record.msg}
    if record.exc_text:
        d["exception"] = record.exc_text
    return json.dumps(d, ensure_ascii=False) + "\n"


# handlers
def _fallback(dest: str, exc: Exception):
    if dest not in _STDERR_WARNED:
        _STDERR_WARNED.add(dest)
        try:
            sys.stderr.write(f"[logger] WARNING: cannot write to {dest}: {exc}. Falling back to terminal only.\n")
        except Exception:
            pass


class DailyFileHandler(logging.Handler):
    """Append-only daily file handler. One os.write per record -> atomic across threads and processes."""

    def __init__(self, base_dir: Path, prefix: str, ext: str, formatter_fn, header_fn=None, level=logging.NOTSET):
        super().__init__(level)
        self.base_dir, self.prefix, self.ext = Path(base_dir), prefix, ext
        self.formatter_fn, self.header_fn = formatter_fn, header_fn

    def path_for(self, record) -> Path:
        day = datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%d")
        return self.base_dir / f"{self.prefix}_{day}.{self.ext}"

    def emit(self, record):
        try:
            path = self.path_for(record)
            path.parent.mkdir(parents=True, exist_ok=True)
            data = self.formatter_fn(record).encode("utf-8")
            try:  # create + header exactly once even with many workers
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o644)
                try:
                    if self.header_fn:
                        os.write(fd, self.header_fn(path).encode("utf-8"))
                finally:
                    os.close(fd)
            except FileExistsError:
                pass
            fd = os.open(path, os.O_WRONLY | os.O_APPEND)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
        except Exception as exc:  # noqa: BLE001 - graceful degradation
            _fallback(str(self.base_dir), exc)


class ConsoleHandler(logging.StreamHandler):
    def emit(self, record):
        try:
            dur = f" {record.duration_ms:.0f}ms" if record.duration_ms is not None else ""
            sys.stderr.write(f"{_ts(record)} {record.levelname:<8} [{record.name.split('.')[-1]}] "
                             f"{record.module}.{record.funcName} req={record.request_id} org={record.org_id} "
                             f"op={record.operation}{dur} | {record.msg}\n")
            if record.exc_text:
                sys.stderr.write(record.exc_text + "\n")
            sys.stderr.flush()
        except Exception as exc:  # noqa: BLE001
            _fallback("console", exc)


def _md_header(category):
    return lambda path: f"# PropIntel AI — {category} log — {path.stem.split('_')[-1]}\n\n"


#  public API
def _level(name: str | None = None) -> int:
    return getattr(logging, (name or settings.log_level).upper(), logging.INFO)


_SHARED = {}


def setup_logging(force: bool = False) -> None:
    """Create log folders and attach handlers (idempotent)."""
    with _LOCK:
        if _CONFIGURED and not force:
            return
        if force:
            reset_logging()
        base = Path(settings.log_dir)
        try:
            for c in (*CATEGORIES, "structured", "archive"):
                (base / c).mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            _fallback(str(base), exc)
        flt = ContextFilter()
        console = ConsoleHandler() if settings.log_to_console else None
        jsonl = DailyFileHandler(base / "structured", "propintel", "jsonl", format_json)
        errors_md = DailyFileHandler(base / "errors", "errors", "md", format_markdown, _md_header("errors"), logging.ERROR)
        _SHARED.update(console=console, jsonl=jsonl, errors=errors_md)
        for cat in CATEGORIES:
            lg = logging.getLogger(f"propintel.{cat}")
            lg.handlers.clear()
            lg.propagate = False  # prevents duplicated messages through the root logger
            lg.setLevel(_level())
            lg.filters.clear()
            lg.addFilter(flt)
            md = DailyFileHandler(base / cat, cat, "md", format_markdown, _md_header(cat))
            for h in (console, md, jsonl, errors_md if cat != "errors" else None):
                if h is not None:
                    lg.addHandler(h)
            _CONFIGURED[cat] = lg
        # route uvicorn/sqlalchemy/celery noise through the same pipeline at WARNING+
        for name, cat, lvl in (("sqlalchemy.engine", "database", logging.INFO if settings.db_echo else logging.WARNING),
                               ("uvicorn.error", "app", logging.INFO),
                               ("celery", "app", logging.INFO)):
            ext = logging.getLogger(name)
            ext.handlers = list(_CONFIGURED[cat].handlers)
            ext.propagate = False
            ext.addFilter(flt)
            ext.setLevel(lvl)
        try:
            cleanup_old_logs()
        except Exception as exc:  # noqa: BLE001
            _fallback("cleanup", exc)


def reset_logging() -> None:
    for lg in list(_CONFIGURED.values()):
        lg.handlers.clear()
    _CONFIGURED.clear()
    _STDERR_WARNED.clear()


def get_logger(category: str = "app") -> logging.Logger:
    if category not in CATEGORIES:
        category = "app"
    if category not in _CONFIGURED:
        setup_logging()
    return _CONFIGURED.get(category) or logging.getLogger(f"propintel.{category}")


@contextmanager
def log_operation(category: str, operation: str, **fields):
    """Times a business operation and logs success/failure with duration."""
    lg = get_logger(category)
    start = time.perf_counter()
    lg.debug("start %s", operation, extra={"operation": operation})
    try:
        yield
    except Exception:
        lg.error("failed %s", operation, exc_info=True,
                 extra={"operation": operation, "outcome": "failure", "duration_ms": (time.perf_counter() - start) * 1000})
        raise
    else:
        lg.info("completed %s %s", operation, redact_obj(fields) if fields else "",
                extra={"operation": operation, "outcome": "success", "duration_ms": (time.perf_counter() - start) * 1000})


def logged(category: str, operation: str | None = None):
    """Decorator: DEBUG trace + timed INFO/ERROR record for meaningful functions."""
    def deco(fn):
        op = operation or f"{fn.__module__.split('.')[-1]}.{fn.__name__}"

        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with log_operation(category, op):
                return fn(*a, **kw)
        return wrapper
    return deco


def cleanup_old_logs(now: datetime | None = None) -> dict:
    """Gzip files older than log_archive_after_days into logs/archive, delete archives older than retention."""
    now = now or datetime.now(timezone.utc)
    base = Path(settings.log_dir)
    stats = {"archived": 0, "deleted": 0}
    arch = base / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    for sub in (*CATEGORIES, "structured"):
        d = base / sub
        if not d.is_dir():
            continue
        for f in d.iterdir():
            m = re.search(r"_(\d{4}-\d{2}-\d{2})\.(md|jsonl)$", f.name)
            if not m:
                continue
            age = (now.date() - datetime.strptime(m.group(1), "%Y-%m-%d").date()).days
            if age > settings.log_archive_after_days:
                target = arch / f"{sub}__{f.name}.gz"
                with open(f, "rb") as src, gzip.open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                f.unlink()
                stats["archived"] += 1
    for f in arch.glob("*.gz"):
        if (now - datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)) > timedelta(days=settings.log_retention_days):
            f.unlink()
            stats["deleted"] += 1
    return stats






    """Centralized logging for PropIntel AI.

Outputs (all real-time):
  1. Terminal (single console handler)
  2. Daily Markdown files   logs/<category>/<category>_YYYY-MM-DD.md   (+ logs/errors/errors_YYYY-MM-DD.md for ERROR+)
  3. Structured JSON lines  logs/structured/propintel_YYYY-MM-DD.jsonl (for Loki/ELK/CloudWatch)

Design notes
  * Idempotent setup: handlers are attached once per category logger (no duplicate handlers / messages).
  * Concurrency safe: every record is written with ONE os.write() on an O_APPEND file descriptor, which is atomic
    for multi-thread and multi-process (uvicorn workers, Celery) writers on local filesystems.
  * Daily rotation: file name is derived from the record's date, so a new day automatically opens a new file.
  * Redaction: passwords, JWTs, API keys, DB credentials, payment secrets are masked before anything is written.
  * Graceful fallback: if a destination cannot be written, the error is reported once to stderr and logging continues.
  * Diagnostic logs are separate from the immutable audit table (see modules/governance/audit.py).
"""
