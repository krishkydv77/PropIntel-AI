# Logging
Real-time, three outputs: terminal · daily Markdown per category · JSONL for log shippers.
```
logs/{app,api,database,ingestion,ai_workflow,security,audit,errors}/<category>_YYYY-MM-DD.md
logs/structured/propintel_YYYY-MM-DD.jsonl      logs/archive/*.gz
```
Every record carries timestamp, level, module, function, request id, correlation id (`X-Correlation-ID` is honoured), org, user, operation, duration, outcome. ERROR+ also goes to `logs/errors/`. Secrets are redacted before writing. Files rotate daily (name derives from the record date), old files are gzipped after `LOG_ARCHIVE_AFTER_DAYS` and deleted after `LOG_RETENTION_DAYS`. Writes are single `O_APPEND` syscalls → safe across threads and processes (tested with 4 processes × 50 lines). If a log destination is unwritable the app keeps running and logs to the terminal. Diagnostic logs are separate from the tamper-evident audit table.
Use in code: `log = get_logger("ingestion")`, `with log_operation("ingestion", "import.run"): ...`, `@logged("ai_workflow")`.
