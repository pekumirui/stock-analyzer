#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${PIT_APP_DIR:-/home/stock/stock-analyzer}"
PY="${PIT_PYTHON:-${APP_DIR}/.venv/bin/python}"
CODE_RE='^[0-9][0-9A-Z]{3}[0-9]?$'
CODES_RE='^[0-9][0-9A-Z]{3}[0-9]?(,[0-9][0-9A-Z]{3}[0-9]?){0,49}$'
PERIOD_RE='^(Q1|Q2|Q3|FY)$'
DATE_RE='^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
AT_RE='^[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}(:[0-9]{2})?)?$'
NAME_RE='^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'
RUN_RE='^[0-9a-f]{32}$'
USAGE="usage: list CUTOFF_AFTER [CODES] [UNTIL] | build CODE PERIOD_TYPE PERIOD_END AS_OF | start CODE PERIOD_TYPE PERIOD_END AS_OF VENDOR CONDITION [MODEL] | mcp RUN_ID | finish RUN_ID [ERROR] | score | report"

die() {
  echo "pit: $*" >&2
  exit 2
}

if (($#)); then
  words=("$@")
else
  read -r -a words <<< "${SSH_ORIGINAL_COMMAND:-}"
fi
verb="${words[0]:-}"
n=${#words[@]}

check() {
  [[ "$2" =~ $3 ]] || die "bad $1: $2"
}

target() {
  check code "${words[1]}" "$CODE_RE"
  check period_type "${words[2]}" "$PERIOD_RE"
  check period_end "${words[3]}" "$DATE_RE"
  check as_of "${words[4]}" "$AT_RE"
  args+=(--code "${words[1]}" --period-type "${words[2]}" --period-end "${words[3]}" --as-of "${words[4]}")
}

args=()
case "$verb" in
  list)
    ((n >= 2 && n <= 4)) || die "$USAGE"
    check cutoff_after "${words[1]}" "$AT_RE"
    args=(list --cutoff-after "${words[1]}")
    if ((n == 3)); then
      if [[ "${words[2]}" =~ $AT_RE ]]; then
        args+=(--until "${words[2]}")
      else
        check codes "${words[2]}" "$CODES_RE"
        args+=(--codes "${words[2]}")
      fi
    elif ((n == 4)); then
      check codes "${words[2]}" "$CODES_RE"
      check until "${words[3]}" "$AT_RE"
      args+=(--codes "${words[2]}" --until "${words[3]}")
    fi
    ;;
  build)
    ((n == 5)) || die "$USAGE"
    args=(build)
    target
    ;;
  start)
    ((n == 7 || n == 8)) || die "$USAGE"
    args=(start)
    target
    check vendor "${words[5]}" "$NAME_RE"
    check condition "${words[6]}" "$NAME_RE"
    args+=(--vendor "${words[5]}" --condition "${words[6]}")
    if ((n == 8)); then
      check model "${words[7]}" "$NAME_RE"
      args+=(--model "${words[7]}")
    fi
    ;;
  mcp)
    ((n == 2)) || die "$USAGE"
    check run_id "${words[1]}" "$RUN_RE"
    cd "$APP_DIR"
    exec "$PY" analyzer/agent_forecast/pit_mcp.py --db stock.db --share data \
      --forecast-db data/forecast/forecasts.db --run-id "${words[1]}"
    ;;
  finish)
    ((n == 2 || n == 3)) || die "$USAGE"
    check run_id "${words[1]}" "$RUN_RE"
    args=(finish --run-id "${words[1]}")
    if ((n == 3)); then
      check error "${words[2]}" "$NAME_RE"
      args+=(--error "${words[2]}")
    fi
    ;;
  score | report)
    ((n == 1)) || die "$USAGE"
    args=("$verb")
    ;;
  *)
    die "$USAGE"
    ;;
esac

cd "$APP_DIR"
exec "$PY" analyzer/agent_forecast/pit_run.py --db stock.db --share data \
  --root data/forecast/targets --forecast-db data/forecast/forecasts.db "${args[@]}"
