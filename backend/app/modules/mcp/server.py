"""Standalone MCP server (stdio) for Claude Desktop / other MCP clients.

  PROPINTEL_MCP_TOKEN=pimcp_xxx python -m app.modules.mcp.server

The token is created in the UI (MCP page) or via POST /api/v1/mcp/tokens. Tools are read-only unless the token has the 'write' scope,
and every call is permission-checked, rate limited and audit logged by the same code the HTTP API uses."""
import os
import sys

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from app.core.database import SessionLocal
from app.modules.mcp import tools
from app.modules.mcp.router import authenticate_api_token

mcp = _Server("propintel-ai")
_TOKEN = os.environ.get("PROPINTEL_MCP_TOKEN", "")


def _run(tool: str, **kwargs):
    db = SessionLocal()
    try:
        p, t = authenticate_api_token(db, _TOKEN)
        return tools.call(db, p, list(t.scopes or ["read"]), tool, kwargs, f"token:{t.id}")
    except tools.ToolError as e:
        return {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"error": getattr(e, "detail", str(e))}
    finally:
        db.close()


@mcp.tool()
def search_properties(query: str, city: str | None = None, limit: int = 10) -> dict:
    """Search properties by address text."""
    return _run("search_properties", query=query, city=city, limit=limit)


@mcp.tool()
def get_property(property_id: str) -> dict:
    """Trusted values with provenance and open conflicts for one property."""
    return _run("get_property", property_id=property_id)


@mcp.tool()
def list_conflicts(status: str = "open", property_id: str | None = None, limit: int = 10) -> dict:
    """List data conflicts."""
    return _run("list_conflicts", status=status, property_id=property_id, limit=limit)


@mcp.tool()
def ask_question(question: str) -> dict:
    """Grounded question answering with citations."""
    return _run("ask_question", question=question)


@mcp.tool()
def search_documents(query: str, limit: int = 5) -> dict:
    """Search document passages."""
    return _run("search_documents", query=query, limit=limit)


@mcp.tool()
def retrieve_evidence(query: str, property_id: str | None = None, kind: str | None = None, limit: int = 5) -> dict:
    """Ranked evidence with provenance."""
    return _run("retrieve_evidence", query=query, property_id=property_id, kind=kind, limit=limit)


@mcp.tool()
def generate_report(kind: str, max_rows: int = 20) -> dict:
    """Preview a governed report."""
    return _run("generate_report", kind=kind, max_rows=max_rows)


@mcp.tool()
def data_quality_summary() -> dict:
    """Data quality metrics."""
    return _run("data_quality_summary")


@mcp.tool()
def create_review_task(title: str, description: str = "", priority: str = "medium") -> dict:
    """Propose a review task (requires write scope; pending human approval)."""
    return _run("create_review_task", title=title, description=description, priority=priority)


if __name__ == "__main__":
    if not _TOKEN:
        sys.exit("Set PROPINTEL_MCP_TOKEN (create one in the PropIntel UI: MCP page)")
    mcp.run()
