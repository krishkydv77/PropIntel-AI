"""Pluggable source connectors: REST API, SFTP, SQL database. Each returns a list[dict] of raw rows."""
import ipaddress
import json
import re
import socket
from abc import ABC, abstractmethod
from urllib.parse import urlparse

import httpx
from sqlalchemy import create_engine, text

TRANSPORT: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport here
MAX_ROWS = 50_000


class ConnectorError(Exception):
    pass


def _check_public_host(url: str):
    """SSRF guard: connectors may not reach loopback / private / link-local addresses."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ConnectorError("URL must be http(s)")
    if TRANSPORT is not None:
        return
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or 443)
    except socket.gaierror as e:
        raise ConnectorError(f"cannot resolve host {p.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ConnectorError("connector target resolves to a private/internal address (blocked)")


class Connector(ABC):
    kind = ""

    def __init__(self, config: dict):
        self.config = config

    @abstractmethod
    def fetch_rows(self) -> list[dict]: ...

    def test(self) -> dict:
        rows = self.fetch_rows()
        return {"ok": True, "sample_rows": rows[:3], "row_count": len(rows)}


class RestApiConnector(Connector):
    kind = "rest_api"

    def fetch_rows(self):
        url = self.config.get("url", "")
        _check_public_host(url)
        headers = dict(self.config.get("headers") or {})
        if self.config.get("auth_token"):
            headers["Authorization"] = f"Bearer {self.config['auth_token']}"
        try:
            with httpx.Client(timeout=20, transport=TRANSPORT, follow_redirects=False) as c:
                r = c.get(url, headers=headers, params=self.config.get("params") or None)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise ConnectorError(f"REST fetch failed: {type(e).__name__}") from e
        key = self.config.get("rows_key")
        if key:
            data = data.get(key) if isinstance(data, dict) else None
        if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
            raise ConnectorError("response is not a JSON array of objects (set 'rows_key' if rows are nested)")
        return data[:MAX_ROWS]


class DatabaseConnector(Connector):
    kind = "database"

    def fetch_rows(self):
        q = (self.config.get("query") or "").strip().rstrip(";")
        if not re.match(r"(?is)^select\b", q) or ";" in q or re.search(r"(?i)\b(insert|update|delete|drop|alter|create|grant|truncate|attach)\b", q):
            raise ConnectorError("only a single read-only SELECT statement is allowed")
        try:
            eng = create_engine(self.config["url"], pool_pre_ping=True)
            with eng.connect() as conn:
                res = conn.execute(text(q))
                cols = list(res.keys())
                rows = [dict(zip(cols, r)) for r in res.fetchmany(MAX_ROWS)]
            eng.dispose()
        except KeyError as e:
            raise ConnectorError("config requires 'url' and 'query'") from e
        except Exception as e:  # noqa: BLE001
            raise ConnectorError(f"database fetch failed: {type(e).__name__}") from e
        return json.loads(json.dumps(rows, default=str))


class SftpConnector(Connector):
    kind = "sftp"

    def fetch_rows(self):
        try:
            import paramiko  # optional dependency
        except ImportError as e:
            raise ConnectorError("SFTP needs the 'paramiko' package (pip install paramiko)") from e
        import csv
        import io
        c = self.config
        try:
            t = paramiko.Transport((c["host"], int(c.get("port", 22))))
            t.connect(username=c["username"], password=c.get("password"))
            sftp = paramiko.SFTPClient.from_transport(t)
            with sftp.open(c["path"]) as f:
                text_ = f.read(15 * 1048576).decode("utf-8-sig", "replace")
            sftp.close()
            t.close()
        except Exception as e:  # noqa: BLE001
            raise ConnectorError(f"SFTP fetch failed: {type(e).__name__}") from e
        return list(csv.DictReader(io.StringIO(text_)))[:MAX_ROWS]


REGISTRY = {"rest_api": RestApiConnector, "database": DatabaseConnector, "sftp": SftpConnector}
