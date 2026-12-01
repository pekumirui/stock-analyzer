#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${PROD_RO_APP_DIR:-/home/stock/stock-analyzer}"
DB="${PROD_RO_DB:-${APP_DIR}/stock.db}"
PY="${PROD_RO_PYTHON:-${APP_DIR}/.venv/bin/python}"
UPSTREAM="${PROD_RO_UPSTREAM:-http://127.0.0.1:8000}"
CODES_RE='^[0-9][0-9A-Z]{3}[0-9]?(,[0-9][0-9A-Z]{3}[0-9]?){0,49}$'
PATH_RE='^/api/[A-Za-z0-9/_.,:%=&?+~-]*$'
MAX_PATH=2048
SHA_RE='^[0-9a-f]{40}$'
SCRIPT_RE='^[A-Za-z0-9_][A-Za-z0-9_./-]*[.]py$'
RUN_LOCK="${PROD_RO_RUN_LOCK:-/tmp/prod-ro-run.lock}"
USAGE="usage: slice CODES | get /api/... | run COMMIT SCRIPT.py"
read -r -a RUNNER <<< "${PROD_RO_RUNNER:-sudo -n ${APP_DIR}/deploy/prod_ro_run.sh}"

die() {
  echo "prod_ro: $*" >&2
  exit 2
}

if (($#)); then
  words=("$@")
else
  read -r -a words <<< "${SSH_ORIGINAL_COMMAND:-}"
fi

verb="${words[0]:-}"
arg="${words[1]:-}"
want=2
[[ "$verb" != run ]] || want=3
[[ ${#words[@]} -eq $want ]] || die "$USAGE"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

case "$verb" in
  slice)
    [[ "$arg" =~ $CODES_RE ]] || die "bad codes: ${arg}"
    (cd "$APP_DIR" && "$PY" -m tools.prodslice.dump "$DB" "$tmp/slice.sqlite" "$arg")
    gzip -c "$tmp/slice.sqlite"
    ;;
  get)
    [[ ${#arg} -le $MAX_PATH ]] || die "path too long"
    [[ "$arg" =~ $PATH_RE ]] || die "bad path: ${arg}"
    [[ "$arg" != *..* ]] || die "bad path: ${arg}"
    head="$(curl -sS --max-time 60 -o "$tmp/body" -w '%{http_code} %{content_type}' "${UPSTREAM}${arg}")"
    printf '%s\n' "$head"
    cat "$tmp/body"
    ;;
  run)
    script="${words[2]}"
    [[ "$arg" =~ $SHA_RE ]] || die "bad commit: ${arg}"
    [[ "$script" =~ $SCRIPT_RE && "$script" != *..* ]] || die "bad script: ${script}"
    exec 8>"$RUN_LOCK"
    flock -n 8 || die "another run is in progress"
    git -C "$APP_DIR" cat-file -e "${arg}^{commit}" 2>/dev/null \
      || git -C "$APP_DIR" fetch --quiet --no-write-fetch-head origin "$arg" >&2 \
      || die "cannot fetch commit: ${arg}"
    mkdir "$tmp/src"
    git -C "$APP_DIR" archive "$arg" | tar -x -C "$tmp/src"
    [[ -f "$tmp/src/$script" ]] || die "no such script in ${arg}: ${script}"
    chmod 755 "$tmp"
    "${RUNNER[@]}" "$tmp/src" "$script" < /dev/null
    ;;
  *)
    die "$USAGE"
    ;;
esac
