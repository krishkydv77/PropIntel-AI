# Backup & recovery
**What to back up:** (1) the MySQL database, (2) `STORAGE_DIR` (uploaded files and, in embedded mode, vector indexes), (3) `.env`/secrets (in your secret manager). The vector index can always be **rebuilt** from MySQL with `POST /rag/reindex`, so (2) is mostly about uploaded files.
```bash
DB_NAME=propintel DB_USER=propintel MYSQL_PWD=… DB_HOST=127.0.0.1 STORAGE_DIR=./storage BACKUP_DIR=./backups infrastructure/scripts/backup.sh
infrastructure/scripts/restore.sh backups/db_propintel_<stamp>.sql.gz propintel_restored backups/files_<stamp>.tar.gz .
cd backend && DATABASE_URL=…/propintel_restored alembic current       # must show the head revision
```
`backup.sh` uses `mysqldump --single-transaction --routines --triggers` (the audit-immutability triggers are part of the dump), writes SHA-256 checksums and prunes files older than 14 days.
**Verified restore:** `infrastructure/scripts/test_backup_restore.sh` dumps a live database, restores it into a scratch database, compares the row count of every table and checks that triggers and the FULLTEXT index exist (it passed on the seeded dev database).
**Targets (suggested):** RPO ≤ 24 h with nightly dumps, ≤ 5 min with binlog/point-in-time recovery on managed MySQL; RTO ≈ 1 h (restore + `alembic upgrade head` + `/rag/reindex`). **Disaster recovery:** keep backups in a second region, rehearse the restore quarterly, rotate `SECRET_KEY` only with a plan (it signs JWTs and derives the connector-credential encryption key unless `ENCRYPTION_KEY` is set — set a dedicated `ENCRYPTION_KEY` and back it up!).
