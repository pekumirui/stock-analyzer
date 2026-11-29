#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

sudo apt-get update -qq
sudo apt-get install -y -qq --no-install-recommends python3-venv poppler-utils rclone libatomic1

# PATH で /usr/bin より先に立つラッパー。remote r2 を R2_* から定義する（鍵はディスクに書かない）。
# AWS_CA_BUNDLE（プロキシ環境）があると S3 が LoadCustomCABundleError で落ちるので --ca-cert で渡し直す
sudo tee /usr/local/bin/rclone >/dev/null <<'SH'
#!/bin/sh
if [ -n "${AWS_CA_BUNDLE:-}" ]; then
  set -- --ca-cert "$AWS_CA_BUNDLE" "$@"
  unset AWS_CA_BUNDLE
fi
if [ -n "${R2_ACCESS_KEY_ID:-}" ] && [ -n "${R2_SECRET_ACCESS_KEY:-}" ]; then
  export RCLONE_CONFIG_R2_TYPE=s3
  export RCLONE_CONFIG_R2_PROVIDER=Cloudflare
  export RCLONE_CONFIG_R2_ENDPOINT=https://39a6da16651b53d44c459c3a4f4d59f5.r2.cloudflarestorage.com
  export RCLONE_CONFIG_R2_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID"
  export RCLONE_CONFIG_R2_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY"
fi
exec /usr/bin/rclone "$@"
SH
sudo chmod 755 /usr/local/bin/rclone

./setup.sh
.venv/bin/python -m pip install -q -r tools/requirements.txt -r requirements-dev.txt

if compgen -G "/opt/pw-browsers/chromium-*" >/dev/null || compgen -G "${HOME}/.cache/ms-playwright/chromium-*" >/dev/null; then
  echo "Chromium はもうあるので落とさない（shot.py が見つけて使う）"
else
  .venv/bin/python -m playwright install --with-deps chromium || echo "Chromium を入れられなかった（画面のスクリーンショットは撮れない）"
fi

bash .cursor/setup-vps-ssh.sh || echo "setup-vps-ssh skipped"

# autoMemoryDirectory はコミットする .claude/settings.json では無視されるので settings.local.json に書く
python3 - <<'PY'
import json, pathlib
p = pathlib.Path(".claude/settings.local.json")
s = json.loads(p.read_text()) if p.exists() else {}
s["autoMemoryDirectory"] = str(pathlib.Path(".claude/memory").resolve())
p.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n")
PY

is_fixed_db() {
  [[ "$(.venv/bin/python -c 'import sqlite3; print(sqlite3.connect("stock.db").execute("PRAGMA user_version").fetchone()[0])')" != "0" ]]
}

STOCK_CODES="${STOCK_CODES:-60980,87660,68610,44930,29140,87250,45020,74530,86300,63230,78320,91040,52460,91010,35630,72030,83060,99840,65010,68570,83160,80350,99830,67580,285A0,84110,80010,80580,89510,30880,60360,78230,30860,27020,75320,82670,98430,26780,27820,14190,21540,26740,141A0,18780}"

if [[ ! -f stock.db && "${STOCK_DB:-prod}" == "prod" ]]; then
  echo "本番から ${STOCK_CODES} を切り出す（STOCK_DB=full で backfill）"
  if ! ./run.sh prod "${STOCK_CODES}"; then
    echo "本番から切り出せなかったので stock.db なしで進める（読み取りの鍵が要る。deploy/README.md「本番の読み取り」）" >&2
    rm -f stock.db
  fi
fi

if [[ ! -f stock.db ]]; then
  if [[ "${STOCK_DB:-prod}" == "full" ]]; then
    if [[ -z "${JQUANTS_API_KEY:-}" ]]; then
      echo "STOCK_DB=full には JQUANTS_API_KEY が要る" >&2
      exit 1
    fi
    echo "STOCK_DB=full なので backfill 2"
    ./run.sh backfill 2
  fi
elif is_fixed_db; then
  echo "本番の切り出しの DB なので日次 batch は回さない"
elif [[ -n "${JQUANTS_API_KEY:-}" ]]; then
  echo "stock.db があるので日次 batch だけ回す"
  ./run.sh batch || echo "batch skipped"
else
  echo "JQUANTS_API_KEY が無いので stock.db は触らない"
fi

if [[ -f stock.db && "${STOCK_DB:-prod}" != "prod" ]]; then
  bash .cursor/sync-monthly-from-vps.sh
fi
