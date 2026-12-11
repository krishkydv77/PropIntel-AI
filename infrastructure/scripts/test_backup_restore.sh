#!/usr/bin/env bash
# Proves the backup is restorable: dump -> restore into a scratch DB -> compare every table's row count, triggers and FULLTEXT index.
# usage (root via socket):  DB_NAME=propintel STORAGE_DIR=/path/to/storage ./test_backup_restore.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; DB_NAME="${DB_NAME:-propintel}"; SCRATCH="${DB_NAME}_restore_check"; BK="$(mktemp -d)"
CLIENT="$(command -v mysql || command -v mariadb)"; Q() { "$CLIENT" -N -B -e "$1"; }
export BACKUP_DIR="$BK"; STAMP="$("$HERE/backup.sh" | tail -1)"
Q "DROP DATABASE IF EXISTS \`$SCRATCH\`"
"$HERE/restore.sh" "$BK/db_${DB_NAME}_${STAMP}.sql.gz" "$SCRATCH" >/dev/null
FAIL=0
for t in $(Q "SELECT table_name FROM information_schema.tables WHERE table_schema='$DB_NAME'"); do
  a=$(Q "SELECT COUNT(*) FROM \`$DB_NAME\`.\`$t\`"); b=$(Q "SELECT COUNT(*) FROM \`$SCRATCH\`.\`$t\`")
  [ "$a" = "$b" ] || { echo "MISMATCH $t: $a vs $b"; FAIL=1; }
done
tr=$(Q "SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema='$SCRATCH'"); ft=$(Q "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema='$SCRATCH' AND index_name='ft_chunks_text'")
[ "$tr" -ge 2 ] || { echo "audit triggers missing after restore"; FAIL=1; }; [ "$ft" -ge 1 ] || { echo "FULLTEXT index missing after restore"; FAIL=1; }
Q "DROP DATABASE \`$SCRATCH\`"; rm -rf "$BK"
[ $FAIL = 0 ] && echo "BACKUP/RESTORE OK: all $(Q "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DB_NAME'") tables identical, $tr audit triggers + FULLTEXT index restored" || exit 1
