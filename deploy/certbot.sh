# shellcheck shell=bash

certbot_bin() {
  printf '%s' "${CERTBOT_BIN:-certbot}"
}

certbot_openssl() {
  "${CERTBOT_OPENSSL:-openssl}" "$@"
}

cert_unexpired() {
  local cert="$1"
  certbot_openssl x509 -in "$cert" -noout -checkend 0 >/dev/null 2>&1
}

cert_covers_host() {
  local cert="$1" host="$2" out
  out="$(certbot_openssl x509 -in "$cert" -noout -checkhost "$host" 2>/dev/null || true)"
  [[ "$out" == *"Hostname ${host} does match certificate"* ]]
}

cert_live_ready() {
  local live="${CERT_LIVE}" domain="${DOMAIN}" www="${WWW:-}"
  local cert="${live}/fullchain.pem"
  local key="${live}/privkey.pem"
  [[ -n "$live" && -n "$domain" ]] || return 1
  [[ -f "$cert" && -f "$key" ]] || return 1
  cert_unexpired "$cert" || return 1
  cert_covers_host "$cert" "$domain" || return 1
  if [[ -n "$www" ]]; then
    cert_covers_host "$cert" "$www" || return 1
  fi
  return 0
}

certbot_issue_once() {
  local log rc=0 bin
  local -a names opts
  names=(-d "$DOMAIN")
  if [[ -n "${WWW:-}" ]]; then
    names+=(-d "$WWW")
  fi
  opts=(--non-interactive --agree-tos)
  if [[ -n "${CERTBOT_EMAIL:-}" ]]; then
    opts+=(--email "$CERTBOT_EMAIL")
  else
    opts+=(--register-unsafely-without-email)
  fi
  bin="$(certbot_bin)"
  log="$(mktemp)"
  if "$bin" certonly --webroot -w "$ACME_ROOT" --expand --cert-name "$DOMAIN" \
    --key-type rsa --rsa-key-size 2048 \
    "${names[@]}" "${opts[@]}" >"$log" 2>&1; then
    rc=0
  else
    rc=$?
  fi
  cat "$log"
  if [[ "$rc" -ne 0 ]] && grep -Fq "Another instance of Certbot is already running." "$log"; then
    rm -f "$log"
    return 75
  fi
  rm -f "$log"
  return "$rc"
}

certbot_ensure() {
  local tries sleep_s i rc
  tries="${CERTBOT_LOCK_TRIES:-36}"
  sleep_s="${CERTBOT_LOCK_SLEEP:-5}"
  if cert_live_ready; then
    echo "certbot: keep ${DOMAIN}${WWW:+ + ${WWW}}"
    return 0
  fi
  echo "certbot: issue ${DOMAIN}${WWW:+ + ${WWW}}"
  i=1
  while [[ "$i" -le "$tries" ]]; do
    rc=0
    certbot_issue_once || rc=$?
    if [[ "$rc" -eq 0 ]]; then
      return 0
    fi
    if [[ "$rc" -ne 75 ]]; then
      return "$rc"
    fi
    if cert_live_ready; then
      echo "certbot: keep ${DOMAIN}${WWW:+ + ${WWW}}"
      return 0
    fi
    if [[ "$i" -lt "$tries" ]]; then
      echo "certbot: another instance is running; wait ${sleep_s}s (${i}/${tries})"
      sleep "$sleep_s"
    fi
    i=$((i + 1))
  done
  echo "certbot: another instance is still running" >&2
  return 1
}
