#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 4 ]; then
  echo "usage: $0 <ssh のホスト> <トークンのファイル> --id <口座 ID> --name <表示名> [admin.py create-account の引数...]" >&2
  exit 2
fi
host=$1
out=$2
shift 2
if [ -e "$out" ]; then
  echo "既にある: $out。口座は作らない" >&2
  exit 1
fi

umask 077
mkdir -p "$(dirname "$out")"
raw=$(mktemp "$out.XXXXXX")
trap 'rm -f "$raw"' EXIT

ssh "$host" "cd /home/stock/stock-analyzer && .venv/bin/python tools/paper_trade/admin.py create-account $(printf '%q ' "$@")" > "$raw"

token=$(tail -n 1 "$raw")
case $token in
  pt_*) ;;
  *) echo "admin.py の出力の最後の行がトークンではない。口座ができたか admin.py list で確かめる" >&2; exit 1 ;;
esac
head -n 1 "$raw"
printf 'PAPER_TOKEN=%s\n' "$token" > "$raw"
mv "$raw" "$out"
echo "トークンを $out に置いた（600）"
