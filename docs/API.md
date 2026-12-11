# API reference (auto-generated)

Interactive docs: `http://localhost:8000/docs` (disabled when ENVIRONMENT=production).
All `/api/v1/*` routes except auth, public webhooks and health need `Authorization: Bearer <access token>`.

## AI / RAG

| Method | Path |
|---|---|
| POST | `/api/v1/rag/ask` |
| GET | `/api/v1/rag/conversations` |
| GET | `/api/v1/rag/conversations/{cid}` |
| POST | `/api/v1/rag/evaluate` |
| POST | `/api/v1/rag/reindex` |
| POST | `/api/v1/rag/search` |
| GET | `/api/v1/rag/status` |

## Agents

| Method | Path |
|---|---|
| GET | `/api/v1/agents` |
| GET | `/api/v1/agents/runs` |
| GET | `/api/v1/agents/runs/{run_id}` |
| POST | `/api/v1/agents/runs/{run_id}/resume` |
| POST | `/api/v1/agents/{name}/run` |

## Analytics & Reports

| Method | Path |
|---|---|
| GET | `/api/v1/analytics/conflict-trends` |
| GET | `/api/v1/analytics/overview` |
| GET | `/api/v1/analytics/portfolio` |
| GET | `/api/v1/analytics/rent-distribution` |
| GET | `/api/v1/reports` |
| GET | `/api/v1/reports/{kind}` |
| GET | `/api/v1/reports/{kind}/export` |

## Authentication

| Method | Path |
|---|---|
| POST | `/api/v1/auth/change-password` |
| POST | `/api/v1/auth/forgot-password` |
| POST | `/api/v1/auth/invitations/accept` |
| POST | `/api/v1/auth/login` |
| POST | `/api/v1/auth/logout` |
| POST | `/api/v1/auth/logout-all` |
| GET | `/api/v1/auth/me` |
| PATCH | `/api/v1/auth/me` |
| POST | `/api/v1/auth/mfa/disable` |
| POST | `/api/v1/auth/mfa/enable` |
| POST | `/api/v1/auth/mfa/setup` |
| GET | `/api/v1/auth/oidc/callback` |
| GET | `/api/v1/auth/oidc/login` |
| POST | `/api/v1/auth/refresh` |
| POST | `/api/v1/auth/register` |
| POST | `/api/v1/auth/resend-verification` |
| POST | `/api/v1/auth/reset-password` |
| GET | `/api/v1/auth/sessions` |
| DELETE | `/api/v1/auth/sessions/{session_id}` |
| POST | `/api/v1/auth/switch-org` |
| POST | `/api/v1/auth/verify-email` |

## Billing

| Method | Path |
|---|---|
| POST | `/api/v1/billing/cancel` |
| POST | `/api/v1/billing/checkout` |
| POST | `/api/v1/billing/downgrade` |
| GET | `/api/v1/billing/invoices` |
| POST | `/api/v1/billing/invoices/generate` |
| POST | `/api/v1/billing/mock/simulate/{invoice_id}` |
| GET | `/api/v1/billing/plans` |
| GET | `/api/v1/billing/subscription` |
| GET | `/api/v1/billing/usage` |
| POST | `/api/v1/billing/webhook/{gateway_name}` |

## Data Sources

| Method | Path |
|---|---|
| GET | `/api/v1/sources` |
| POST | `/api/v1/sources` |
| PATCH | `/api/v1/sources/{source_id}` |
| POST | `/api/v1/sources/{source_id}/run` |
| POST | `/api/v1/sources/{source_id}/test` |
| POST | `/api/v1/webhooks/ingest/{source_id}` |

## Documents

| Method | Path |
|---|---|
| GET | `/api/v1/documents` |
| POST | `/api/v1/documents` |
| POST | `/api/v1/documents/extractions/{ext_id}/correct` |
| POST | `/api/v1/documents/extractions/{ext_id}/verify` |
| GET | `/api/v1/documents/{doc_id}` |
| PATCH | `/api/v1/documents/{doc_id}` |
| GET | `/api/v1/documents/{doc_id}/file` |
| GET | `/api/v1/documents/{doc_id}/pages/{page_no}` |
| POST | `/api/v1/documents/{doc_id}/publish` |
| POST | `/api/v1/documents/{doc_id}/reprocess` |
| POST | `/api/v1/documents/{doc_id}/versions` |

## Governance

| Method | Path |
|---|---|
| GET | `/api/v1/approvals` |
| POST | `/api/v1/approvals/{approval_id}/decide` |
| GET | `/api/v1/audit` |
| GET | `/api/v1/audit/export.csv` |
| GET | `/api/v1/audit/verify` |
| GET | `/api/v1/comments/{resource_type}/{resource_id}` |
| POST | `/api/v1/comments/{resource_type}/{resource_id}` |
| GET | `/api/v1/governance/compliance` |
| GET | `/api/v1/governance/deletions` |
| POST | `/api/v1/governance/deletions` |
| POST | `/api/v1/governance/escalate` |
| GET | `/api/v1/governance/lineage/{property_id}` |
| GET | `/api/v1/notifications` |
| POST | `/api/v1/notifications/read-all` |
| GET | `/api/v1/review/tasks` |
| POST | `/api/v1/review/tasks` |
| PATCH | `/api/v1/review/tasks/{task_id}` |

## Ingestion

| Method | Path |
|---|---|
| GET | `/api/v1/imports` |
| POST | `/api/v1/imports/preview` |
| GET | `/api/v1/imports/{job_id}` |
| POST | `/api/v1/imports/{job_id}/cancel` |
| GET | `/api/v1/imports/{job_id}/errors.csv` |
| POST | `/api/v1/imports/{job_id}/retry` |
| POST | `/api/v1/imports/{job_id}/rollback` |
| POST | `/api/v1/imports/{job_id}/start` |

## Intelligence

| Method | Path |
|---|---|
| GET | `/api/v1/conflicts` |
| GET | `/api/v1/conflicts/{conflict_id}` |
| POST | `/api/v1/conflicts/{conflict_id}/assign` |
| POST | `/api/v1/conflicts/{conflict_id}/resolve` |
| GET | `/api/v1/entities/candidates` |
| POST | `/api/v1/entities/candidates/{cid}/confirm` |
| POST | `/api/v1/entities/candidates/{cid}/reject` |
| POST | `/api/v1/entities/merge` |
| GET | `/api/v1/entities/merges` |
| POST | `/api/v1/entities/merges/{event_id}/unmerge` |
| POST | `/api/v1/entities/scan` |
| POST | `/api/v1/intelligence/recompute` |
| GET | `/api/v1/quality` |
| GET | `/api/v1/quality/rules` |
| POST | `/api/v1/quality/rules` |
| DELETE | `/api/v1/quality/rules/{rule_id}` |
| GET | `/api/v1/quality/snapshots` |
| GET | `/api/v1/quality/sources` |

## MCP

| Method | Path |
|---|---|
| POST | `/api/v1/mcp/call` |
| GET | `/api/v1/mcp/tokens` |
| POST | `/api/v1/mcp/tokens` |
| DELETE | `/api/v1/mcp/tokens/{token_id}` |
| GET | `/api/v1/mcp/tools` |

## Organization

| Method | Path |
|---|---|
| GET | `/api/v1/org` |
| PATCH | `/api/v1/org` |

## Properties

| Method | Path |
|---|---|
| GET | `/api/v1/properties` |
| GET | `/api/v1/properties/cities` |
| GET | `/api/v1/properties/{property_id}` |
| PATCH | `/api/v1/properties/{property_id}` |
| GET | `/api/v1/properties/{property_id}/timeline` |

## System

| Method | Path |
|---|---|
| GET | `/health` |
| GET | `/ready` |

## Users & Roles

| Method | Path |
|---|---|
| GET | `/api/v1/roles` |
| GET | `/api/v1/users` |
| GET | `/api/v1/users/invitations` |
| POST | `/api/v1/users/invitations` |
| DELETE | `/api/v1/users/invitations/{inv_id}` |
| DELETE | `/api/v1/users/{membership_id}` |
| PATCH | `/api/v1/users/{membership_id}` |
