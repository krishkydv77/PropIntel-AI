"""(Re)creates the MySQL triggers that make audit_records append-only. Idempotent.
Needs a DB account allowed to create triggers (MySQL 8 + binary log: SET GLOBAL log_bin_trust_function_creators = 1; or use root).
    python scripts/install_audit_triggers.py                      # uses DATABASE_URL
    ALEMBIC_DATABASE_URL=mysql+pymysql://root:pw@127.0.0.1/propintel python scripts/install_audit_triggers.py"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import settings  # noqa: E402

eng = create_engine(os.environ.get("ALEMBIC_DATABASE_URL") or settings.database_url)
if eng.dialect.name != "mysql":
    sys.exit("only needed for MySQL/MariaDB")
with eng.begin() as c:
    for name, event in (("audit_records_no_update", "UPDATE"), ("audit_records_no_delete", "DELETE")):
        c.execute(text(f"DROP TRIGGER IF EXISTS {name}"))
        c.execute(text(f"CREATE TRIGGER {name} BEFORE {event} ON audit_records FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_records is append-only'"))
print("audit triggers installed")
