# MCP tools
Create a token in the UI (MCP page) or `POST /api/v1/mcp/tokens` (`write:false` by default, expires in 30 days). Use over HTTP (`POST /api/v1/mcp/call` with `Authorization: Bearer pimcp_…`) or as a stdio server for Claude Desktop:
```json
{ "mcpServers": { "propintel": { "command": "python", "args": ["-m", "app.modules.mcp.server"], "cwd": "<repo>/backend", "env": { "PROPINTEL_MCP_TOKEN": "pimcp_…", "DATABASE_URL": "mysql+pymysql://…" } } } }
```
| Tool | Permission | Notes |
|---|---|---|
| search_properties | properties:read | address text, city filter, ≤25 results |
| get_property | properties:read | trusted values + provenance + open conflicts |
| list_conflicts | conflicts:read | status filter |
| ask_question | rag:query | cited answer or “insufficient evidence” |
| search_documents | rag:query | document passages with page |
| retrieve_evidence | rag:query | ranked evidence (docs, records, conflicts) with verification & freshness |
| generate_report | analytics:read | preview of a governed report (≤100 rows) |
| data_quality_summary | analytics:read | metrics |
| create_review_task | review:manage + **write scope** | creates a task in `pending_approval` + an approval request; a human must approve |
Safeguards: token → user+org membership re-checked each call; role permission **and** token scope; Pydantic input validation; 60 calls/min/token; every call (and denial) audit-logged; no SQL/shell tools exist.
