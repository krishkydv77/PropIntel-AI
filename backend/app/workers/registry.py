"""Imports every module that registers background jobs."""
import app.modules.ingestion.service  # noqa: F401
import app.modules.governance.service  # noqa: F401
import app.workers.scheduler  # noqa: F401
import app.modules.governance.retention  # noqa: F401
