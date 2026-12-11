#!/usr/bin/env bash
# Restore a PropIntel AI backup into a (new) database.   ./restore.sh <db_dump.sql.gz> <target_db> [files.tar.gz] [restore_dir]
# Needs a MySQL account allowed to CREATE DATABASE. After restore run: alembic current   (must report the head revision)
set -euo pipefail
DUMP="$1"; TARGET="$2"; FILES="${3:-}"; RESTORE_DIR="${4:-.}"
CLIENT="$(command -v mysql || command -v mariadb)"
ARGS=(); [ -n "${DB_HOST:-}" ] && ARGS+=(-h "$DB_HOST" -P "${DB_PORT:-3306}"); [ -n "${DB_USER:-}" ] && ARGS+=(-u "$DB_USER")
[ -f "$(dirname "$DUMP")/$(basename "$DUMP" .sql.gz | sed 's/^db_.*_\(2.*\)$/SHA256_\1/').txt" ] && (cd "$(dirname "$DUMP")" && sha256sum -c --ignore-missing SHA256_*.txt)
"$CLIENT" "${ARGS[@]}" -e "CREATE DATABASE IF NOT EXISTS \`$TARGET\` CHARACTER SET utf8mb4"
gunzip -c "$DUMP" | "$CLIENT" "${ARGS[@]}" "$TARGET"
[ -n "$FILES" ] && tar -xzf "$FILES" -C "$RESTORE_DIR"
echo "restored into $TARGET"
