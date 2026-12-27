# shellcheck shell=bash

ssh_key_only_defaults() {
  : "${SSH_KEY_ONLY_DIR:=/etc/ssh/sshd_config.d}"
  : "${SSH_KEY_ONLY_BACKUP_DIR:=/var/backups/ssh-key-only}"
  : "${SSH_KEY_ONLY_SSHD:=sshd}"
  : "${SSH_KEY_ONLY_SYSTEMCTL:=systemctl}"
}

ssh_key_only_body() {
  cat <<'EOF'
PermitRootLogin prohibit-password
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
EOF
}

ssh_key_only_effective() {
  local effective want
  "$SSH_KEY_ONLY_SSHD" -t || return 1
  effective="$("$SSH_KEY_ONLY_SSHD" -T)" || return 1
  for want in "pubkeyauthentication yes" "passwordauthentication no" "kbdinteractiveauthentication no"; do
    if ! grep -xF "$want" <<< "$effective"; then
      echo "ssh_key_only: sshd -T does not say: ${want}" >&2
      return 1
    fi
  done
}

ssh_key_only_restore() {
  local name
  for name in "$@"; do
    if [[ -f "$SSH_KEY_ONLY_BACKUP_DIR/$name" ]]; then
      install -m 644 "$SSH_KEY_ONLY_BACKUP_DIR/$name" "$SSH_KEY_ONLY_DIR/$name"
    else
      rm -f "$SSH_KEY_ONLY_DIR/$name"
    fi
  done
}

ssh_key_only_write() {
  local tmp rc=0
  tmp="$(mktemp)" || return 1
  ssh_key_only_body > "$tmp" && install -m 644 "$tmp" "$1" || rc=1
  rm -f "$tmp"
  return "$rc"
}

ssh_key_only_apply() {
  ssh_key_only_defaults
  local first=00-key-only.conf legacy=99-key-only.conf name
  local -a touched=()
  if ! ssh_key_only_body | cmp -s - "$SSH_KEY_ONLY_DIR/$first"; then
    touched+=("$first")
  fi
  if [[ -e "$SSH_KEY_ONLY_DIR/$legacy" ]]; then
    touched+=("$legacy")
  fi
  if [[ ${#touched[@]} -gt 0 ]]; then
    install -d -m 755 "$SSH_KEY_ONLY_DIR" || return 1
    install -d -m 700 "$SSH_KEY_ONLY_BACKUP_DIR" || return 1
    for name in "${touched[@]}"; do
      rm -f "$SSH_KEY_ONLY_BACKUP_DIR/$name" || return 1
      if [[ -f "$SSH_KEY_ONLY_DIR/$name" ]]; then
        install -m 600 "$SSH_KEY_ONLY_DIR/$name" "$SSH_KEY_ONLY_BACKUP_DIR/$name" || return 1
      fi
    done
    if ! ssh_key_only_write "$SSH_KEY_ONLY_DIR/$first" || ! rm -f "$SSH_KEY_ONLY_DIR/$legacy"; then
      ssh_key_only_restore "${touched[@]}"
      echo "ssh_key_only: write failed; restored" >&2
      return 1
    fi
    echo "ssh_key_only: updated ${touched[*]}"
  fi
  if ! ssh_key_only_effective; then
    if [[ ${#touched[@]} -gt 0 ]]; then
      ssh_key_only_restore "${touched[@]}"
    fi
    echo "ssh_key_only: not applied; sshd is not reloaded" >&2
    return 1
  fi
  "$SSH_KEY_ONLY_SYSTEMCTL" reload ssh 2>/dev/null || "$SSH_KEY_ONLY_SYSTEMCTL" reload sshd 2>/dev/null || true
}
