# shellcheck shell=bash

agent_users_defaults() {
  : "${APP_DIR:=/home/stock/stock-analyzer}"
  : "${AGENT_USERS_SRC:=${APP_DIR}/deploy/agent_users}"
  : "${AGENT_USERS_AUTH_SRC:=${APP_DIR}/deploy/ssh/agent_users_authorized_keys}"
}

agent_users_validate() {
  agent_users_defaults
  local name line users=0 keys=0
  while IFS= read -r name || [[ -n "$name" ]]; do
    if [[ ! "$name" =~ ^ptagent[0-9]*$ ]]; then
      echo "agent_users: name not allowed: ${name}" >&2
      return 1
    fi
    users=$((users + 1))
  done < "$AGENT_USERS_SRC" || return 1
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ ! "$line" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [^[:space:]]+)?$ ]]; then
      echo "agent_users: not a plain ssh-ed25519 public key in ${AGENT_USERS_AUTH_SRC}" >&2
      return 1
    fi
    keys=$((keys + 1))
  done < "$AGENT_USERS_AUTH_SRC" || return 1
  if [[ "$users" -lt 1 || "$keys" -lt 1 ]]; then
    echo "agent_users: no users or no keys" >&2
    return 1
  fi
}

agent_users_add_keys() {
  local name="$1" home="$2"
  # shellcheck disable=SC2016
  runuser -u "$name" -- bash -c '
    set -euo pipefail
    umask 077
    mkdir -p "$1/.ssh"
    file="$1/.ssh/authorized_keys"
    touch "$file"
    [[ ! -s "$file" || -z "$(tail -c1 "$file")" ]] || echo >> "$file"
    while IFS= read -r key || [[ -n "$key" ]]; do
      grep -qxF -- "$key" "$file" || printf "%s\n" "$key" >> "$file"
    done
  ' bash "$home" < "$AGENT_USERS_AUTH_SRC"
}

agent_users_apply() {
  agent_users_defaults
  agent_users_validate || return 1
  local name home
  local -a names
  mapfile -t names < "$AGENT_USERS_SRC"
  for name in "${names[@]}"; do
    if ! getent passwd "$name" >/dev/null; then
      useradd -m -s /bin/bash "$name" || return 1
      chmod 750 "$(getent passwd "$name" | cut -d: -f6)" || return 1
      echo "agent_users: created ${name}"
    fi
    home="$(getent passwd "$name" | cut -d: -f6)"
    agent_users_add_keys "$name" "$home" || return 1
  done
}
