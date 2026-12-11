import os
import tempfile
import uuid

_tmp = tempfile.mkdtemp(prefix="propintel_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.update(ENVIRONMENT="testing", STORAGE_DIR=f"{_tmp}/storage", LOG_DIR=f"{_tmp}/logs", JOB_BACKEND="inline",
                  EXPOSE_DEV_TOKENS="true", RATE_LIMIT_ENABLED="false", LOG_TO_CONSOLE="false", EMBEDDING_BACKEND="hash",
                  LLM_PROVIDER="none", GEMINI_API_KEY="", GROQ_API_KEY="", SCHEDULER_ENABLED="false",
                  VECTOR_PERSIST_DIR=f"{_tmp}/vectors", METRICS_ENABLED="true")
os.environ.setdefault("VECTOR_BACKEND", "chroma")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
import app.models  # noqa: E402,F401

PWD = "Str0ng-Passw0rd!"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    from pathlib import Path

    from sqlalchemy import text
    if engine.dialect.name == "mysql":
        # real database: build the schema with the production Alembic migration (also exercises FULLTEXT index + audit triggers)
        with engine.begin() as c:
            c.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            for (t,) in c.execute(text("SHOW TABLES")).all():
                c.execute(text(f"DROP TABLE IF EXISTS `{t}`"))
            c.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        from alembic import command
        from alembic.config import Config
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
        os.environ["ALEMBIC_DATABASE_URL"] = os.environ["DATABASE_URL"]
        command.upgrade(cfg, "head")
    else:
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    yield


@pytest.fixture(scope="session")
def client(_schema):
    from app.main import app
    with TestClient(app) as c:
        yield c


class Org:
    """A registered organization with helper to create users of any role."""

    def __init__(self, client, name=None):
        self.client = client
        name = name or f"Org {uuid.uuid4().hex[:8]}"
        self.email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
        r = client.post("/api/v1/auth/register", json={"org_name": name, "email": self.email, "password": PWD, "full_name": "Admin"})
        assert r.status_code == 201, r.text
        d = r.json()
        self.org_id, self.token, self.refresh = d["organization"]["id"], d["access_token"], d["refresh_token"]
        self.h = {"Authorization": f"Bearer {self.token}"}

    def add_user(self, role, attributes=None):
        email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
        r = self.client.post("/api/v1/users/invitations", json={"email": email, "role": role}, headers=self.h)
        assert r.status_code == 201, r.text
        a = self.client.post("/api/v1/auth/invitations/accept", json={"token": r.json()["dev_invitation_token"], "password": PWD, "full_name": role})
        assert a.status_code == 200, a.text
        h = {"Authorization": f"Bearer {a.json()['access_token']}"}
        if attributes:
            members = self.client.get("/api/v1/users", headers=self.h).json()
            mid = next(m["membership_id"] for m in members if m["email"] == email)
            assert self.client.patch(f"/api/v1/users/{mid}", json={"attributes": attributes}, headers=self.h).status_code == 200
        return h, email

    def get(self, path, **kw):
        return self.client.get("/api/v1" + path, headers=self.h, **kw)

    def post(self, path, **kw):
        return self.client.post("/api/v1" + path, headers=self.h, **kw)

    def patch(self, path, **kw):
        return self.client.patch("/api/v1" + path, headers=self.h, **kw)

    def delete(self, path, **kw):
        return self.client.delete("/api/v1" + path, headers=self.h, **kw)


@pytest.fixture()
def org(client):
    return Org(client)


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.close()
