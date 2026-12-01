#!/usr/bin/env bash
set -euo pipefail

DB="${PROD_RO_DB:-/home/stock/stock-analyzer/stock.db}"
PY="${PROD_RO_PYTHON:-/home/stock/stock-analyzer/.venv/bin/python}"
RUNTIME_MAX="${PROD_RO_RUNTIME_MAX:-2h}"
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
  "RuntimeMaxSec=${RUNTIME_MAX}"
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
    echo "prod_ro_run: systemd could not start ${PY}: the sandbox user (group ${group}) cannot reach it (is the venv directory 755?)" >&2
  fi
  result="$(systemctl show -p Result --value "$unit" 2>/dev/null || true)"
  case "$result" in
    "" | success | exit-code) ;;
    *) echo "prod_ro_run: stopped by systemd: ${result} (RuntimeMaxSec=${RUNTIME_MAX})" >&2 ;;
  esac
  systemctl stop "$unit" 2>/dev/null || true
  systemctl reset-failed "$unit" 2>/dev/null || true
}
trap finish EXIT
systemd-run --quiet --wait --pipe --unit "$unit" "${args[@]}" \
  -E "PYTHONPATH=${SANDBOX_SRC}" -E PYTHONDONTWRITEBYTECODE=1 -E HOME=/tmp \
  -E "PROD_RO_DB=${DB}" -E "DATABASE_URL=sqlite:///file:${DB}?mode=ro&uri=true" \
  "$PY" -u "${SANDBOX_SRC}/${script}"
