# Tenant isolation
**Principle:** the organization is taken from the signed access token and re-verified against the database (session not revoked, user active, membership active, organization active) on every request. No header/body/query parameter can select a tenant. Switching organization requires `POST /auth/switch-org`, which verifies membership and issues a new session.

| Layer | Mechanism |
|---|---|
| SQL | every query on business tables filters `org_id = principal.org_id`; look-ups by id use `filter_by(id=…, org_id=…)`, so another tenant’s id returns **404** (not 403: no existence leak) |
| Vector DB | one Chroma collection / FAISS index **per tenant and embedding model**; result chunk ids are re-read from MySQL with `org_id` filter |
| Files | `storage/<org_id>/…`, random file names; downloads go through an authorized endpoint |
| Jobs / agents | job and run rows carry `org_id`; LangGraph thread id = `<org_id>:<run_id>`; `GET /agents/runs/{id}` is org-scoped |
| MCP | API token → (user, org); tools use the same org-scoped services |
| ABAC | `memberships.attributes.cities` further restricts properties, conflicts, documents, analytics, RAG evidence, MCP |
| Connection pool | sessions are per request and closed in `finally`; no tenant state lives on connections. Tenant context for logging is a `contextvar` reset per request |
| Defence in depth | MySQL has no Row-Level Security. Isolation therefore relies on application code **plus tests**: cross-tenant reads/writes for properties, conflicts, imports, documents, RAG, agents, MCP, audit; interleaved concurrent requests from two orgs; ABAC city restriction. (If you need DB-enforced isolation, PostgreSQL RLS or separate schemas per tenant are the alternatives.) |
