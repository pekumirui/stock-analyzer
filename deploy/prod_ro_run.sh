#!/usr/bin/env bash
set -euo pipefail

DB="${PROD_RO_DB:-/home/stock/stock-analyzer/stock.db}"
PY="${PROD_RO_PYTHON:-/home/stock/stock-analyzer/.venv/bin/python}"
SANDBOX_SRC=/tmp/src

die() {
  echo "prod_ro_run: $*" >&2
  exit 2
}

[[ $# -eq 2 ]] || die "usage: prod_ro_run.sh SRC_DIR SCRIPT.py"
src="$1"
script="$2"
[[ -f "$src/$script" ]] || die "no such script: ${src}/${script}"
[[ -f "$DB" ]] || die "no database: ${DB}"

db_dir="$(dirname "$DB")"
db_name="$(basename "$DB")"
venv="$(dirname "$(dirname "$PY")")"
unit="prod-ro-run-$$"
group="$(stat -c %G "$DB")"

props=(
  DynamicUser=yes
  "SupplementaryGroups=${group}"
  ProtectHome=tmpfs
  PrivateNetwork=yes
  PrivateDevices=yes
  ProtectKernelTunables=yes
  ProtectKernelModules=yes
  ProtectControlGroups=yes
  ProtectProc=invisible
  CapabilityBoundingSet=
  OOMScoreAdjust=1000
  TasksMax=128
  Nice=10
  CPUWeight=20
  IOWeight=20
  "BindReadOnlyPaths=${db_dir}"
  "BindReadOnlyPaths=${venv}"
  "BindReadOnlyPaths=${src}:${SANDBOX_SRC}"
  "WorkingDirectory=${SANDBOX_SRC}"
)

shopt -s nullglob dotglob
for entry in "$db_dir"/*; do
  case "${entry##*/}" in
    "$db_name" | "$db_name-wal" | "$db_name-shm" | data) continue ;;
  esac
  [[ "$entry" != "$venv" ]] || continue
  props+=("InaccessiblePaths=${entry}")
done

args=()
for prop in "${props[@]}"; do
  args+=(-p "$prop")
done

finish() {
  local status=$? result
  if [[ $status -eq 203 ]]; then
    echo "prod_ro_run: systemd could not start ${PY}: the sandbox user (group ${group}) cannot read or enter it" >&2
  fi
  result="$(systemctl show -p Result --value "$unit" 2>/dev/null || true)"
  case "$result" in
    "" | success | exit-code) ;;
    *) echo "prod_ro_run: stopped by systemd: ${result}" >&2 ;;
  esac
  if [[ -n "${hold_pid:-}" ]]; then
    exec {hold_in}>&-
    wait "$hold_pid" 2>/dev/null || true
  fi
  systemctl stop "$unit" 2>/dev/null || true
  systemctl reset-failed "$unit" 2>/dev/null || true
}
trap finish EXIT

owner="$(stat -c %U "$DB")"
as_owner=()
[[ "$(id -un)" == "$owner" ]] || as_owner=(runuser -u "$owner" --)
coproc HOLD { exec "${as_owner[@]}" "$PY" -c '
import sqlite3
import sys
con = sqlite3.connect(sys.argv[1])
con.execute("PRAGMA query_only=ON")
con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
print("open", flush=True)
sys.stdin.read()
con.close()
' "$DB" 2>&1; }
hold_pid="$HOLD_PID"
hold_in="${HOLD[1]}"
read -r -t 60 -u "${HOLD[0]}" held || held=""
[[ "$held" == open ]] || echo "prod_ro_run: could not keep ${db_name}-shm open: ${held:-no answer}" >&2

systemd-run --quiet --wait --pipe --unit "$unit" "${args[@]}" \
  -E "PYTHONPATH=${SANDBOX_SRC}" -E PYTHONDONTWRITEBYTECODE=1 -E HOME=/tmp \
  -E "PROD_RO_DB=${DB}" -E "DATABASE_URL=sqlite:///file:${DB}?mode=ro&uri=true" \
  "$PY" -u "${SANDBOX_SRC}/${script}"
