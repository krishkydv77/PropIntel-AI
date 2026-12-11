#!/usr/bin/env bash
# PropIntel AI backup: consistent MySQL dump (incl. triggers) + uploaded files/vector indexes + checksums.
#   DB_NAME=propintel DB_USER=propintel MYSQL_PWD=secret DB_HOST=127.0.0.1 STORAGE_DIR=./storage BACKUP_DIR=./backups ./backup.sh
set -euo pipefail
DB_NAME="${DB_NAME:-propintel}"; BACKUP_DIR="${BACKUP_DIR:-./backups}"; STORAGE_DIR="${STORAGE_DIR:-./storage}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$BACKUP_DIR"
ARGS=(--single-transaction --routines --triggers --default-character-set=utf8mb4)
[ -n "${DB_HOST:-}" ] && ARGS+=(-h "$DB_HOST" -P "${DB_PORT:-3306}")
[ -n "${DB_USER:-}" ] && ARGS+=(-u "$DB_USER")
DUMP="$(command -v mysqldump || command -v mariadb-dump)"
"$DUMP" "${ARGS[@]}" "$DB_NAME" | gzip -9 > "$BACKUP_DIR/db_${DB_NAME}_${STAMP}.sql.gz"
[ -d "$STORAGE_DIR" ] && tar -czf "$BACKUP_DIR/files_${STAMP}.tar.gz" -C "$(dirname "$STORAGE_DIR")" "$(basename "$STORAGE_DIR")" || echo "no storage dir, skipping files"
(cd "$BACKUP_DIR" && sha256sum db_${DB_NAME}_${STAMP}.sql.gz files_${STAMP}.tar.gz 2>/dev/null > "SHA256_${STAMP}.txt")
# retention: keep 14 days
find "$BACKUP_DIR" -type f -mtime +14 -delete
echo "$STAMP"
