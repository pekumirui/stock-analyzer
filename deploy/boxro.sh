# shellcheck shell=bash

boxro_defaults() {
  : "${APP_DIR:=/home/stock/stock-analyzer}"
  : "${BOXRO_USER:=boxro}"
  : "${BOXRO_SHELL:=/usr/sbin/nologin}"
  : "${BOXRO_SRV:=/srv}"
  : "${BOXRO_CHROOT:=/srv/boxro}"
  : "${BOXRO_DATA_SRC:=${APP_DIR}/data}"
  : "${BOXRO_LOGS_SRC:=/var/log/app}"
  : "${BOXRO_FSTAB:=/etc/fstab}"
  : "${BOXRO_SSHD_DROPIN:=/etc/ssh/sshd_config.d/90-boxro.conf}"
  : "${BOXRO_AUTH_DIR:=/etc/ssh/authorized_keys}"
  : "${BOXRO_AUTH_DEST:=${BOXRO_AUTH_DIR}/boxro}"
  : "${BOXRO_AUTH_SRC:=${APP_DIR}/deploy/ssh/boxro_authorized_keys}"
  : "${BOXRO_SSHD:=sshd}"
  : "${BOXRO_SYSTEMCTL:=systemctl}"
}

boxro_root_owned() {
  local path="$1" mode="${2:-755}"
  if boxro_is_mountpoint "$path"; then
    return 0
  fi
  install -d -m "$mode" "$path"
  if [[ ${EUID} -eq 0 ]]; then
    chown root:root "$path"
  fi
  # install -d は既にあるディレクトリの mode を変えない。再プロビジョンでも戻す。
  chmod "$mode" "$path"
}

boxro_ensure_setfacl() {
  if command -v setfacl >/dev/null 2>&1; then
    return 0
  fi
  if declare -F apt_retry >/dev/null 2>&1; then
    apt_retry acl
    return 0
  fi
  echo "boxro: setfacl is missing" >&2
  return 1
}

boxro_install_file() {
  local src="$1" dest="$2" mode="${3:-644}"
  if [[ ${EUID} -eq 0 ]]; then
    install -o root -g root -m "$mode" "$src" "$dest"
  else
    install -m "$mode" "$src" "$dest"
  fi
}

boxro_ensure_user() {
  boxro_defaults
  if getent passwd "$BOXRO_USER" >/dev/null 2>&1; then
    echo "boxro: user ${BOXRO_USER} exists"
  else
    useradd --system --shell "$BOXRO_SHELL" --no-create-home "$BOXRO_USER"
    echo "boxro: created user ${BOXRO_USER}"
  fi
  passwd -l "$BOXRO_USER" >/dev/null
}

boxro_grant_chroot_traverse() {
  boxro_defaults
  boxro_ensure_setfacl
  # 検索だけ。クライアントは chroot の /data を開くので、直下の一覧（r）は要らない。
  # sshd は root 所有と group/other の書き込みビットだけを見る。x だけの ACL は mask に書き込みを足さない。
  setfacl -m "u:${BOXRO_USER}:x" "$BOXRO_CHROOT"
}

boxro_ensure_chroot() {
  boxro_defaults
  boxro_root_owned "$BOXRO_SRV" 755
  boxro_root_owned "$BOXRO_CHROOT" 750
  boxro_grant_chroot_traverse
  boxro_root_owned "${BOXRO_CHROOT}/data" 755
}

boxro_fstab_line() {
  local src="$1" dest="$2"
  printf '%s %s none bind,ro 0 0' "$src" "$dest"
}

boxro_ensure_fstab_line() {
  local line="$1"
  local fstab dest
  boxro_defaults
  fstab="$BOXRO_FSTAB"
  if [[ ! -e "$fstab" ]]; then
    : > "$fstab"
  fi
  if grep -qxF "$line" "$fstab"; then
    return 0
  fi
  dest="$(awk '{print $2}' <<<"$line")"
  if awk -v d="$dest" '$2 == d { found = 1 } END { exit !found }' "$fstab"; then
    echo "boxro: fstab already has ${dest}"
    return 0
  fi
  if [[ -s "$fstab" ]]; then
    local last
    last="$(tail -c 1 "$fstab" || true)"
    if [[ "$last" != $'\n' ]]; then
      printf '\n' >> "$fstab"
    fi
  fi
  printf '%s\n' "$line" >> "$fstab"
  echo "boxro: fstab added ${line}"
}

boxro_is_mountpoint() {
  local dest="$1"
  if type mountpoint >/dev/null 2>&1; then
    mountpoint -q -- "$dest"
  else
    findmnt -n --mountpoint "$dest" >/dev/null 2>&1
  fi
}

boxro_mount_ro_bind() {
  local src="$1" dest="$2" opts
  if [[ ! -d "$src" ]]; then
    echo "boxro: bind source missing: ${src}" >&2
    return 1
  fi
  if boxro_is_mountpoint "$dest"; then
    mount -o remount,bind,ro "$dest"
    echo "boxro: remount ro ${dest}"
  else
    install -d -m 755 "$dest"
    mount --bind "$src" "$dest"
    mount -o remount,bind,ro "$dest"
    echo "boxro: mounted ${src} -> ${dest} (ro bind)"
  fi
  if ! boxro_is_mountpoint "$dest"; then
    echo "boxro: ${dest} is not a mountpoint after bind" >&2
    return 1
  fi
  opts="$(findmnt -n -o OPTIONS --mountpoint "$dest" 2>/dev/null || true)"
  if [[ -n "$opts" && ",${opts}," != *,ro,* ]]; then
    echo "boxro: ${dest} is not read-only (${opts})" >&2
    return 1
  fi
}

boxro_ensure_binds() {
  boxro_defaults
  local data_dest
  data_dest="${BOXRO_CHROOT}/data"
  boxro_ensure_fstab_line "$(boxro_fstab_line "$BOXRO_DATA_SRC" "$data_dest")"
  boxro_mount_ro_bind "$BOXRO_DATA_SRC" "$data_dest"
}

boxro_remove_exact_fstab_line() {
  local line="$1"
  local fstab tmp rc=0
  boxro_defaults
  fstab="$BOXRO_FSTAB"
  [[ -f "$fstab" ]] || return 0
  grep -qxF "$line" "$fstab" || return 0
  tmp="$(mktemp)"
  cp -a "$fstab" "${fstab}.boxro.bak"
  echo "boxro: fstab backup ${fstab}.boxro.bak"
  grep -vxF "$line" "${fstab}.boxro.bak" > "$tmp" || rc=$?
  if [[ "$rc" -gt 1 ]]; then
    rm -f "$tmp"
    echo "boxro: fstab filter failed" >&2
    return 1
  fi
  if ! cat "$tmp" > "$fstab"; then
    cp -a "${fstab}.boxro.bak" "$fstab"
    rm -f "$tmp"
    echo "boxro: fstab write failed; restored backup" >&2
    return 1
  fi
  rm -f "$tmp"
  echo "boxro: fstab removed ${line}"
}

boxro_drop_logs_bind() {
  boxro_defaults
  local dest="${BOXRO_CHROOT}/logs"
  local prod_line="/var/log/app /srv/boxro/logs none bind,ro 0 0"
  local cfg_line
  cfg_line="$(boxro_fstab_line "${BOXRO_LOGS_SRC}" "$dest")"
  if boxro_is_mountpoint "$dest"; then
    if umount -- "$dest" 2>/dev/null || umount -l -- "$dest"; then
      echo "boxro: unmounted ${dest}"
    else
      echo "boxro: umount ${dest} failed" >&2
      return 1
    fi
  fi
  boxro_remove_exact_fstab_line "$prod_line"
  if [[ "$cfg_line" != "$prod_line" ]]; then
    boxro_remove_exact_fstab_line "$cfg_line"
  fi
  if [[ -d "$dest" ]] && ! boxro_is_mountpoint "$dest"; then
    if rmdir "$dest" 2>/dev/null; then
      echo "boxro: removed empty ${dest}"
    else
      echo "boxro: ${dest} not empty; leaving (did not touch /var/log/app)"
    fi
  fi
}

boxro_validate_authorized_keys() {
  local src="$1"
  local keys=0 line
  if [[ ! -f "$src" ]]; then
    echo "boxro: missing authorized_keys source ${src}" >&2
    return 1
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "${line// }" || "$line" == \#* ]] && continue
    case "$line" in
      restrict[[:space:]]*|restrict,*)
        keys=$((keys + 1))
        ;;
      *)
        echo "boxro: authorized_keys line must start with restrict: ${line}" >&2
        return 1
        ;;
    esac
  done < "$src"
  if [[ "$keys" -lt 1 ]]; then
    echo "boxro: ${src} has no keys" >&2
    return 1
  fi
}

boxro_sync_authorized_keys() {
  boxro_defaults
  boxro_validate_authorized_keys "$BOXRO_AUTH_SRC"
  boxro_root_owned "$BOXRO_AUTH_DIR" 755
  if [[ -f "$BOXRO_AUTH_DEST" ]] && cmp -s "$BOXRO_AUTH_SRC" "$BOXRO_AUTH_DEST"; then
    echo "boxro: authorized_keys unchanged"
    return 0
  fi
  boxro_install_file "$BOXRO_AUTH_SRC" "$BOXRO_AUTH_DEST" 644
  echo "updated ${BOXRO_AUTH_DEST}"
}

boxro_sshd_dropin_body() {
  cat <<'EOF'
Match User boxro
    AuthorizedKeysFile /etc/ssh/authorized_keys/boxro
    ChrootDirectory /srv/boxro
    ForceCommand internal-sftp -R
    AllowTcpForwarding no
    X11Forwarding no
    PermitTTY no
    PasswordAuthentication no
EOF
}

boxro_reload_sshd() {
  boxro_defaults
  if "${BOXRO_SYSTEMCTL}" reload ssh 2>/dev/null; then
    echo "boxro: reloaded ssh"
    return 0
  fi
  if "${BOXRO_SYSTEMCTL}" reload sshd 2>/dev/null; then
    echo "boxro: reloaded sshd"
    return 0
  fi
  echo "boxro: ssh reload failed" >&2
  return 1
}

boxro_apply_sshd_dropin() {
  boxro_defaults
  local dest tmp backup=""
  dest="$BOXRO_SSHD_DROPIN"
  install -d -m 755 "$(dirname "$dest")"
  tmp="$(mktemp)"
  boxro_sshd_dropin_body > "$tmp"
  if [[ -f "$dest" ]] && cmp -s "$tmp" "$dest"; then
    rm -f "$tmp"
    echo "boxro: sshd drop-in unchanged"
    return 0
  fi
  if [[ -f "$dest" ]]; then
    backup="$(mktemp)"
    cp -a "$dest" "$backup"
  fi
  boxro_install_file "$tmp" "$dest" 644
  rm -f "$tmp"
  echo "updated ${dest}"
  if ! "${BOXRO_SSHD}" -t; then
    echo "sshd -t failed; restoring ${dest}" >&2
    if [[ -n "$backup" ]]; then
      boxro_install_file "$backup" "$dest" 644
    else
      rm -f "$dest"
    fi
    rm -f "$backup"
    return 1
  fi
  rm -f "$backup"
  boxro_reload_sshd
}

boxro_apply() {
  boxro_defaults
  boxro_ensure_user
  boxro_ensure_chroot
  boxro_drop_logs_bind
  boxro_ensure_binds
  boxro_sync_authorized_keys
  boxro_apply_sshd_dropin
}
