# Data model (41 tables + alembic_version, see `backend/app/models/`)
* **Identity & tenancy**: organizations, users, memberships (role + ABAC attributes), auth_sessions, one_time_tokens, invitations, api_tokens, audit_records
* **Data**: data_sources (authority/reliability/evidence quality, encrypted config), import_jobs, properties, property_identifiers, property_records (immutable observations), golden_fields (trusted value + provenance), match_candidates, merge_events (reversible), conflicts, conflict_events, quality_rules, quality_snapshots
* **Documents & retrieval**: documents, document_versions, document_pages, extractions, chunks (vectors live in Chroma/FAISS)
* **Operations**: review_tasks, comments, approval_requests, notifications, deletion_requests, reports
* **AI**: ai_conversations, ai_messages, agent_runs, agent_steps, agent_checkpoints
* **Billing**: plans, subscriptions, usage_counters, invoices, webhook_events

Schema is created **only** by Alembic (`alembic upgrade head`); the migration also creates the MySQL FULLTEXT index and the audit-immutability triggers.
