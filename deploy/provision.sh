#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "root で実行してください（sudo deploy/provision.sh）" >&2
  exit 1
fi

APP_DIR="${APP_DIR:-/home/stock/stock-analyzer}"

write_if_changed() {
  local dest="$1" mode="${2:-644}"
  local tmp
  tmp="$(mktemp)"
  cat > "$tmp"
  if [[ ! -f "$dest" ]] || ! cmp -s "$tmp" "$dest"; then
    install -m "$mode" "$tmp" "$dest"
    echo "updated $dest"
    rm -f "$tmp"
    return 0
  fi
  rm -f "$tmp"
  return 0
}

install_sudoers() {
  if [[ -f "$APP_DIR/deploy/sudoers" ]]; then
    if visudo -cf "$APP_DIR/deploy/sudoers" >/dev/null; then
      write_if_changed /etc/sudoers.d/stock-analyzer 440 < "$APP_DIR/deploy/sudoers" || true
    else
      echo "sudoers の visudo 検証に失敗したので更新しません" >&2
      exit 1
    fi
  fi
}

if [[ "${1:-}" == "--sudoers-only" ]]; then
  install_sudoers
  echo "sudoers ok"
  exit 0
fi

STOCK_USER="${STOCK_USER:-stock}"

defer_reboot=0
for arg in "$@"; do
  if [[ "$arg" == "--defer-reboot" ]]; then
    defer_reboot=1
  fi
done

# shellcheck source=kernel-upgrade.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/kernel-upgrade.sh"
if [[ "${1:-}" == "--kernel-reboot-only" ]]; then
  kernel_maybe_reboot
  exit 0
fi
kernel_cancel_scheduled_reboot

DOMAIN="${VPS_DOMAIN:-133.18.154.227.sslip.io}"
DOMAIN="${DOMAIN#"${DOMAIN%%[![:space:]]*}"}"
DOMAIN="${DOMAIN%"${DOMAIN##*[![:space:]]}"}"
DOMAIN="${DOMAIN#http://}"
DOMAIN="${DOMAIN#https://}"
DOMAIN="${DOMAIN%%/*}"
DOMAIN="${DOMAIN//$'\r'/}"
echo "cert domain_len=${#DOMAIN}"
getent hosts "$DOMAIN" | awk '{print "cert resolve", $1}' || echo "cert resolve failed"
WWW=""
if [[ "$DOMAIN" != www.* && "$DOMAIN" != *.sslip.io ]]; then
  WWW="www.${DOMAIN}"
fi
SERVER_NAMES="${DOMAIN}${WWW:+ ${WWW}} _"
CERT_LIVE="/etc/letsencrypt/live/${DOMAIN}"
ACME_ROOT="/var/www/letsencrypt"
export DEBIAN_FRONTEND=noninteractive

apt_retry() {
  apt-get -o Acquire::ForceIPv4=true update -qq
  if apt-get -o Acquire::ForceIPv4=true install -y -qq "$@"; then
    return 0
  fi
  echo "apt install failed; retry after update --fix-missing" >&2
  apt-get -o Acquire::ForceIPv4=true update -qq
  apt-get -o Acquire::ForceIPv4=true install -y -qq --fix-missing "$@"
}

# shellcheck source=cve-2026-98432.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/cve-2026-98432.sh"
apt_security_upgrade

apt_retry \
  python3-venv python3-pip git curl gnupg ca-certificates \
  nginx certbot \
  ufw tzdata fuse3 unzip poppler-utils rsync acl tesseract-ocr tesseract-ocr-jpn tesseract-ocr-eng fonts-liberation fonts-dejavu-core

install_ocr_model() (
  set -e
  dest=/usr/local/share/stock-analyzer/tessdata/jpn.traineddata
  sha=36bdf9ac823f5911e624c30d0553e890b8abc7c31a65b3ef14da943658c40b79
  if [[ -f "$dest" ]] && echo "$sha  $dest" | sha256sum -c --status; then
    exit 0
  fi
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  curl -fsSL --retry 3 --max-time 90 https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/62367fe704461011109aafb29855b0ebb74b6f3d/jpn.traineddata -o "$tmp"
  echo "$sha  $tmp" | sha256sum -c -
  install -D -m 0644 "$tmp" "$dest"
)
install_ocr_model

kernel_packages_upgrade

timedatectl set-timezone Asia/Tokyo

if ! command -v rclone >/dev/null 2>&1; then
  curl -fsSL https://rclone.org/install.sh | bash || echo "rclone install failed" >&2
else
  echo "rclone present: $(rclone version 2>/dev/null | head -n1)"
fi

if command -v fluent-bit >/dev/null 2>&1 || [[ -x /opt/fluent-bit/bin/fluent-bit ]]; then
  echo "fluent-bit present"
else
  if ! (
    install -d -m 755 /usr/share/keyrings
    key_tmp="$(mktemp)"
    curl -fsSL https://packages.fluentbit.io/fluentbit.key | gpg --dearmor > "$key_tmp"
    install -m 644 "$key_tmp" /usr/share/keyrings/fluentbit-keyring.gpg
    rm -f "$key_tmp"
    codename="$(grep -oP '(?<=VERSION_CODENAME=).*' /etc/os-release 2>/dev/null || lsb_release -cs)"
    write_if_changed /etc/apt/sources.list.d/fluent-bit.list 644 <<EOF
deb [signed-by=/usr/share/keyrings/fluentbit-keyring.gpg] https://packages.fluentbit.io/ubuntu/${codename} ${codename} main
EOF
    apt_retry fluent-bit
  ); then
    echo "fluent-bit install failed (alerts skipped)" >&2
  fi
fi

install_authorized_key() {
  local home="$1" user="$2" pubkey="$3"
  install -d -m 700 -o "$user" -g "$user" "$home/.ssh"
  local auth="$home/.ssh/authorized_keys"
  touch "$auth"
  chown "$user:$user" "$auth"
  chmod 600 "$auth"
  if ! grep -qxF "$pubkey" "$auth"; then
    printf '%s\n' "$pubkey" >> "$auth"
    echo "authorized_keys: added key for $user"
  fi
}

if [[ -f "$APP_DIR/deploy/admin_keys" ]]; then
  stock_home="$(getent passwd "$STOCK_USER" | cut -d: -f6)"
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "${line// }" || "$line" == \#* ]] && continue
    install_authorized_key /root root "$line"
    if [[ -n "$stock_home" ]]; then
      install_authorized_key "$stock_home" "$STOCK_USER" "$line"
    fi
  done < "$APP_DIR/deploy/admin_keys"
fi

# shellcheck source=ssh_key_only.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/ssh_key_only.sh"
ssh_key_only_apply

install -d -m 755 "$ACME_ROOT"
usermod -aG systemd-journal,adm "$STOCK_USER" 2>/dev/null || true

LOG_DIR="/var/log/app"
install -d -m 755 -o "$STOCK_USER" -g "$STOCK_USER" "$LOG_DIR"
unit_logs="$(grep -ohE "append:$LOG_DIR/[A-Za-z0-9_.-]+\.log" "$APP_DIR"/deploy/*.service | sed 's#.*/##' | sort -u || true)"
for f in batch.log $unit_logs; do
  if [[ ! -f "$LOG_DIR/$f" ]]; then
    install -m 640 -o "$STOCK_USER" -g "$STOCK_USER" /dev/null "$LOG_DIR/$f"
  else
    chown "$STOCK_USER:$STOCK_USER" "$LOG_DIR/$f"
    chmod 640 "$LOG_DIR/$f"
  fi
done
if [[ -f "$APP_DIR/deploy/crontab" ]]; then
  scripts="$(grep -oE 'jobs/([A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py' "$APP_DIR/deploy/crontab" | sort -u || true)"
  while IFS= read -r script; do
    [[ -z "$script" ]] && continue
    stem="${script##*/}"
    stem="${stem%.py}"
    f="$LOG_DIR/$stem.log"
    if [[ ! -f "$f" ]]; then
      install -m 640 -o "$STOCK_USER" -g "$STOCK_USER" /dev/null "$f"
    else
      chown "$STOCK_USER:$STOCK_USER" "$f"
      chmod 640 "$f"
    fi
  done <<< "$scripts"
fi
if [[ -e "$APP_DIR/batch.log" ]]; then
  rm -f "$APP_DIR/batch.log"
  echo "removed leftover $APP_DIR/batch.log"
fi
if [[ -f "$APP_DIR/deploy/logrotate" ]]; then
  write_if_changed /etc/logrotate.d/stock-analyzer 644 < "$APP_DIR/deploy/logrotate"
fi

# shellcheck source=boxro.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/boxro.sh"
if ! boxro_apply; then
  echo "boxro: apply failed (sftp jail incomplete; app deploy continues)" >&2
fi

# shellcheck source=monthly_push.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/monthly_push.sh"
if ! monthly_push_apply; then
  echo "monthly_push: apply failed (rrsync key not installed; app deploy continues)" >&2
fi

# shellcheck source=prod_ro.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/prod_ro.sh"
if ! prod_ro_apply; then
  echo "prod_ro: apply failed (read-only key not installed; app deploy continues)" >&2
fi
if ! pit_apply; then
  echo "pit: apply failed (forecast ledger key not installed; app deploy continues)" >&2
fi

# shellcheck source=agent_users.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/agent_users.sh"
if ! agent_users_apply; then
  echo "agent_users: apply failed (agent user or key not installed; app deploy continues)" >&2
fi

if write_if_changed /etc/systemd/system/stock-analyzer.service 644 < "$APP_DIR/deploy/stock-analyzer.service"; then
  systemctl daemon-reload
fi
systemctl enable stock-analyzer >/dev/null

if write_if_changed /etc/systemd/system/stock-analyzer-mcp.service 644 < "$APP_DIR/deploy/stock-analyzer-mcp.service"; then
  systemctl daemon-reload
fi
systemctl enable stock-analyzer-mcp >/dev/null

if write_if_changed /etc/systemd/system/stock-analyzer-analyst-mcp.service 644 < "$APP_DIR/deploy/stock-analyzer-analyst-mcp.service"; then
  systemctl daemon-reload
fi
systemctl enable stock-analyzer-analyst-mcp >/dev/null

if write_if_changed /etc/systemd/system/stock-analyzer-paper-mcp.service 644 < "$APP_DIR/deploy/stock-analyzer-paper-mcp.service"; then
  systemctl daemon-reload
fi
systemctl enable stock-analyzer-paper-mcp >/dev/null

install_sudoers

ensure_nginx_static_readable() {
  local static_dir="${APP_DIR}/static"
  if [[ ! -d "$static_dir" ]]; then
    echo "static dir missing: $static_dir (nginx alias は 404 になる)" >&2
    return 0
  fi
  chmod -R a+rX "$static_dir"
  local d home
  home="$(getent passwd "${STOCK_USER:-stock}" | cut -d: -f6 || true)"
  d="$(dirname "$static_dir")"
  while [[ -n "$d" && "$d" != "/" ]]; do
    if [[ -n "$home" && "$d" == "$home" ]]; then
      chmod 750 "$d"
      if ! command -v setfacl >/dev/null 2>&1; then
        apt_retry acl
      fi
      setfacl -m "u:www-data:x" "$d"
      break
    fi
    chmod o+x "$d"
    d="$(dirname "$d")"
  done
}

# shellcheck source=nginx-site.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/nginx-site.sh"
# shellcheck source=certbot.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/certbot.sh"
write_if_changed /etc/nginx/conf.d/stock-analyzer-limit.conf 644 < <(render_limit_conf)
write_if_changed /etc/nginx/conf.d/stock-analyzer-log.conf 644 < <(render_log_conf)
write_if_changed /etc/nginx/conf.d/stock-analyzer-gzip.conf 644 < <(render_gzip_conf)
write_if_changed /etc/nginx/conf.d/stock-analyzer-realip.conf 644 < <(render_realip_conf)
ensure_nginx_static_readable

nginx_changed=0
if [[ -f "${CERT_LIVE}/fullchain.pem" ]]; then
  write_if_changed /etc/nginx/sites-available/stock-analyzer 644 < <(render_https) || true
else
  write_if_changed /etc/nginx/sites-available/stock-analyzer 644 < <(render_http_only) || true
fi

rm -f /etc/nginx/sites-enabled/default
ln -sfn /etc/nginx/sites-available/stock-analyzer /etc/nginx/sites-enabled/stock-analyzer
nginx -t
systemctl enable nginx >/dev/null
systemctl reload nginx 2>/dev/null || systemctl start nginx
nginx_reload_if_pcre_deleted

ufw allow OpenSSH >/dev/null || ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
if ! ufw status | grep -qi "Status: active"; then
  echo "y" | ufw --force enable >/dev/null
fi

cve_2026_98432_apply

if [[ -n "$DOMAIN" && "$DOMAIN" != "_" ]]; then
  install -d -m 755 /etc/letsencrypt/renewal-hooks/deploy
  write_if_changed /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh 755 <<'EOF'
#!/bin/bash
systemctl reload nginx
EOF
  systemctl enable --now certbot.timer >/dev/null
  certbot_ensure
  write_if_changed /etc/nginx/sites-available/stock-analyzer 644 < <(render_https) || true
  nginx -t
  systemctl reload nginx
  nginx_reload_if_pcre_deleted
fi

if [[ -f "$APP_DIR/deploy/cron-run.sh" ]]; then
  chmod +x "$APP_DIR/deploy/cron-run.sh"
fi
STOCK_HOME="$(getent passwd "$STOCK_USER" | cut -d: -f6)"
if [[ -n "$STOCK_HOME" ]]; then
  install -d -m 750 -o "$STOCK_USER" -g "$STOCK_USER" "$STOCK_HOME/backups"
  for d in .config .config/rclone .cache .cache/rclone; do
    install -d -m 700 -o "$STOCK_USER" -g "$STOCK_USER" "$STOCK_HOME/$d"
  done
fi
crontab -u "$STOCK_USER" "$APP_DIR/deploy/crontab"

install -d -m 755 /etc/fluent-bit
install -d -m 755 /var/lib/fluent-bit
if [[ -f "$APP_DIR/deploy/fluent-bit.conf" ]]; then
  write_if_changed /etc/fluent-bit/fluent-bit.conf 644 < "$APP_DIR/deploy/fluent-bit.conf"
fi
if [[ -f "$APP_DIR/deploy/fluent-bit_slack.lua" ]]; then
  write_if_changed /etc/fluent-bit/slack.lua 644 < "$APP_DIR/deploy/fluent-bit_slack.lua"
fi
install -d -m 755 /etc/systemd/system/fluent-bit.service.d
write_if_changed /etc/systemd/system/fluent-bit.service.d/slack.conf 644 <<'EOF'
[Service]
EnvironmentFile=-/etc/fluent-bit/slack.env
EOF
slack_env_value() {
  local key="$1"
  local file="/etc/fluent-bit/slack.env"
  [[ -f "$file" ]] || return 0
  awk -v k="$key" 'index($0, k "=")==1 {print substr($0, length(k)+2); exit}' "$file"
}

slack_uri_from_url() {
  local url="$1"
  local label="${2:-SLACK_WEBHOOK_URL}"
  if [[ "$url" == *$'\n'* || "$url" == *$'\r'* ]]; then
    echo "${label} rejected (newline)" >&2
    return 1
  fi
  local rest="${url#https://}"
  local host="${rest%%/*}"
  local uri="/${rest#*/}"
  if [[ "$host" != "hooks.slack.com" ]]; then
    echo "${label} rejected (host)" >&2
    return 1
  fi
  if [[ "$uri" != /services/* ]]; then
    echo "${label} rejected (path)" >&2
    return 1
  fi
  printf '%s' "$uri"
}

slack_channel_uri() {
  local extra_url="$1"
  local label="$2"
  local default_uri="$3"
  if [[ -z "$extra_url" ]]; then
    printf '%s' "$default_uri"
    return 0
  fi
  local extra_uri
  extra_uri="$(slack_uri_from_url "$extra_url" "$label")" || extra_uri="$default_uri"
  printf '%s' "$extra_uri"
}

write_slack_env() {
  local url="$1"
  local uri
  uri="$(slack_uri_from_url "$url")" || return 1
  local app_uri batch_uri infra_uri quiet_uri
  app_uri="$(slack_channel_uri "${SLACK_WEBHOOK_URL_APP:-}" SLACK_WEBHOOK_URL_APP "$uri")"
  batch_uri="$(slack_channel_uri "${SLACK_WEBHOOK_URL_BATCH:-}" SLACK_WEBHOOK_URL_BATCH "$uri")"
  infra_uri="$(slack_channel_uri "${SLACK_WEBHOOK_URL_INFRA:-}" SLACK_WEBHOOK_URL_INFRA "$uri")"
  quiet_uri="$(slack_channel_uri "${SLACK_WEBHOOK_URL_QUIET:-}" SLACK_WEBHOOK_URL_QUIET "$infra_uri")"
  printf 'SLACK_WEBHOOK_URL=%s\nSLACK_WEBHOOK_URI=%s\nSLACK_WEBHOOK_URI_APP=%s\nSLACK_WEBHOOK_URI_BATCH=%s\nSLACK_WEBHOOK_URI_INFRA=%s\nSLACK_WEBHOOK_URI_QUIET=%s\n' \
    "$url" "$uri" "$app_uri" "$batch_uri" "$infra_uri" "$quiet_uri" | write_if_changed /etc/fluent-bit/slack.env 600
  chmod 600 /etc/fluent-bit/slack.env
}

slack_restore_channel_url() {
  local env_name="$1"
  local uri_key="$2"
  if [[ -n "${!env_name:-}" ]]; then
    return 0
  fi
  local existing_uri
  existing_uri="$(slack_env_value "$uri_key")"
  if [[ -n "$existing_uri" ]]; then
    printf -v "$env_name" '%s' "https://hooks.slack.com${existing_uri}"
  fi
}

if [[ -n "${SLACK_WEBHOOK_URL:-}" ]]; then
  write_slack_env "$SLACK_WEBHOOK_URL" || true
elif [[ -f /etc/fluent-bit/slack.env ]]; then
  existing_url="$(slack_env_value SLACK_WEBHOOK_URL)"
  slack_restore_channel_url SLACK_WEBHOOK_URL_APP SLACK_WEBHOOK_URI_APP
  slack_restore_channel_url SLACK_WEBHOOK_URL_BATCH SLACK_WEBHOOK_URI_BATCH
  slack_restore_channel_url SLACK_WEBHOOK_URL_INFRA SLACK_WEBHOOK_URI_INFRA
  slack_restore_channel_url SLACK_WEBHOOK_URL_QUIET SLACK_WEBHOOK_URI_QUIET
  if [[ -n "$existing_url" ]]; then
    write_slack_env "$existing_url" || true
  fi
fi
systemctl daemon-reload
if command -v fluent-bit >/dev/null 2>&1 || [[ -x /opt/fluent-bit/bin/fluent-bit ]]; then
  systemctl enable fluent-bit >/dev/null
  if [[ -f /etc/fluent-bit/slack.env ]] && grep -qE '^SLACK_WEBHOOK_URI=/services/.+' /etc/fluent-bit/slack.env; then
    systemctl restart fluent-bit
  else
    echo "fluent-bit enabled but not started (slack.env missing; set SLACK_WEBHOOK_URL and redeploy)"
  fi
else
  echo "fluent-bit missing; skip enable"
fi

# shellcheck source=monitoring/apply.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/monitoring/apply.sh"
if ! monitoring_apply; then
  echo "monitoring: apply failed (metrics/alerts incomplete; app deploy continues)" >&2
fi

# shellcheck source=tailscale.sh
# shellcheck disable=SC1091
source "$APP_DIR/deploy/tailscale.sh"
tailscale_apply

kernel_install_reboot_timer
if [[ "$defer_reboot" -eq 0 ]]; then
  echo "kernel reboot is not part of provision"
else
  echo "reboot deferred; stock-kernel-reboot.timer owns it"
fi

echo "provision ok domain=${DOMAIN} tz=$(timedatectl show -p Timezone --value 2>/dev/null || echo Asia/Tokyo)"
