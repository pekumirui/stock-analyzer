# shellcheck shell=bash

kernel_apt() {
  "${KERNEL_APT_GET:-apt-get}" "$@"
}

kernel_shutdown() {
  "${KERNEL_SHUTDOWN:-shutdown}" "$@"
}

kernel_systemctl() {
  "${KERNEL_SYSTEMCTL:-systemctl}" "$@"
}

kernel_packages_upgrade() {
  export DEBIAN_FRONTEND="${DEBIAN_FRONTEND:-noninteractive}"
  echo "kernel upgrade: linux-image-generic linux-headers-generic"
  kernel_apt -o Acquire::ForceIPv4=true \
    install -y --only-upgrade \
    linux-image-generic \
    linux-headers-generic
}

kernel_jobs_dir() {
  if [[ -n "${KERNEL_JOBS_DIR:-}" ]]; then
    printf '%s' "$KERNEL_JOBS_DIR"
    return 0
  fi
  local home
  home="$(getent passwd "${STOCK_USER:-stock}" 2>/dev/null | cut -d: -f6 || true)"
  if [[ -z "$home" ]]; then
    home="/home/${STOCK_USER:-stock}"
  fi
  printf '%s' "$home/jobs"
}

kernel_proc_root() {
  printf '%s' "${KERNEL_PROC_ROOT:-/proc}"
}

kernel_pid_alive() {
  local pid="$1"
  local proc
  if [[ "$pid" -le 1 ]]; then
    return 1
  fi
  proc="$(kernel_proc_root)"
  if [[ -n "${KERNEL_PROC_ROOT:-}" ]]; then
    [[ -d "$proc/$pid" ]]
    return
  fi
  kill -0 "$pid" 2>/dev/null
}

kernel_is_cron_run() {
  local file="$1/cmdline" arg
  [[ -r "$file" ]] || return 1
  while IFS= read -r -d '' arg || [[ -n "$arg" ]]; do
    case "$arg" in
      */cron-run.sh) return 0 ;;
    esac
  done < "$file"
  return 1
}

kernel_cwd() {
  local path="$1/cwd"
  if [[ -L "$path" ]]; then
    readlink "$path" 2>/dev/null || true
    return 0
  fi
  if [[ -f "$path" ]]; then
    tr -d '\n' < "$path" 2>/dev/null || true
    return 0
  fi
  printf '%s' ""
}

kernel_reboot_blocked() {
  local jobs pidfile pid proc dir cwd
  jobs="$(kernel_jobs_dir)"
  if [[ -d "$jobs" ]]; then
    for pidfile in "$jobs"/*/pid; do
      [[ -f "$pidfile" ]] || continue
      pid="$(tr -cd '0-9' < "$pidfile")"
      [[ -n "$pid" ]] || continue
      if kernel_pid_alive "$pid"; then
        return 0
      fi
    done
  fi
  proc="$(kernel_proc_root)"
  for dir in "$proc"/[0-9]*; do
    [[ -d "$dir" ]] || continue
    if kernel_is_cron_run "$dir"; then
      return 0
    fi
    if [[ -n "$jobs" ]]; then
      cwd="$(kernel_cwd "$dir")"
      if [[ "$cwd" == "$jobs" || "$cwd" == "$jobs"/* ]]; then
        return 0
      fi
    fi
  done
  return 1
}

kernel_reboot_already_scheduled() {
  local marker="${KERNEL_SHUTDOWN_STATE:-/run/systemd/shutdown/scheduled}"
  [[ -e "$marker" ]]
}

kernel_reboot_window_start_minute() {
  echo $((4 * 60 + 25))
}

kernel_reboot_window_end_minute() {
  echo $((4 * 60 + 45))
}

kernel_now_minute() {
  local stamp hh mm
  if [[ -n "${KERNEL_NOW:-}" ]]; then
    stamp="$KERNEL_NOW"
  else
    stamp="$(TZ=Asia/Tokyo date +%H:%M)"
  fi
  hh="${stamp:0:2}"
  mm="${stamp:3:2}"
  if [[ ! "$hh" =~ ^[0-9]{2}$ || ! "$mm" =~ ^[0-9]{2}$ ]]; then
    echo -1
    return 0
  fi
  echo $((10#$hh * 60 + 10#$mm))
}

kernel_in_reboot_window() {
  local now start end
  now="$(kernel_now_minute)"
  start="$(kernel_reboot_window_start_minute)"
  end="$(kernel_reboot_window_end_minute)"
  [[ "$now" -ge "$start" && "$now" -lt "$end" ]]
}

kernel_reboot_window_examples() {
  local start end in_h in_m out_min out_h out_m
  start="$(kernel_reboot_window_start_minute)"
  end="$(kernel_reboot_window_end_minute)"
  in_h=$((start / 60))
  in_m=$((start % 60))
  out_min=$(((end + 60) % (24 * 60)))
  out_h=$((out_min / 60))
  out_m=$((out_min % 60))
  printf 'in %02d:%02d\nout %02d:%02d\n' "$in_h" "$in_m" "$out_h" "$out_m"
}

kernel_deploy_in_progress() {
  local lock="${KERNEL_DEPLOY_LOCK:-${DEPLOY_LOCK:-/tmp/stock-analyzer-deploy.lock}}"
  if [[ ! -e "$lock" ]]; then
    return 1
  fi
  if flock -n "$lock" true; then
    return 1
  fi
  return 0
}

kernel_db_probe_print() {
  local py="$1" db="$2" user src
  src="$(cat <<'PY'
import sqlite3, sys
path = sys.argv[1]
try:
    conn = sqlite3.connect(path, timeout=0)
except sqlite3.OperationalError as exc:
    low = str(exc).lower()
    if "locked" in low or "busy" in low:
        print("busy")
    else:
        print("error")
    raise SystemExit(0)
try:
    conn.execute("BEGIN IMMEDIATE")
except sqlite3.OperationalError as exc:
    low = str(exc).lower()
    if "locked" in low or "busy" in low:
        print("busy")
    else:
        print("error")
    raise SystemExit(0)
conn.rollback()
conn.close()
print("clear")
PY
)"
  if [[ "$(id -u)" -eq 0 ]]; then
    user="${STOCK_USER:-stock}"
    if ! id -u "$user" >/dev/null 2>&1 || ! command -v runuser >/dev/null 2>&1; then
      printf '%s\n' error
      return 0
    fi
    runuser -u "$user" -- "$py" -c "$src" "$db"
    return
  fi
  "$py" -c "$src" "$db"
}

kernel_db_block_reason() {
  local db py verdict
  db="${KERNEL_DB_PATH:-${APP_DIR:-/home/stock/stock-analyzer}/stock.db}"
  if [[ ! -f "$db" ]]; then
    printf '%s\n' clear
    return 0
  fi
  py="${KERNEL_PYTHON:-python3}"
  if ! verdict="$(kernel_db_probe_print "$py" "$db")"; then
    printf '%s\n' error
    return 0
  fi
  case "$verdict" in
    clear|busy|error) printf '%s\n' "$verdict" ;;
    *) printf '%s\n' error ;;
  esac
}

kernel_cancel_scheduled_reboot() {
  if ! kernel_reboot_already_scheduled; then
    return 0
  fi
  kernel_shutdown -c || true
  echo "cancelled scheduled reboot"
}

kernel_install_reboot_timer() {
  local unit_dir app svc tmr
  unit_dir="${KERNEL_SYSTEMD_DIR:-/etc/systemd/system}"
  app="${APP_DIR:-/home/stock/stock-analyzer}"
  svc="$app/deploy/stock-kernel-reboot.service"
  tmr="$app/deploy/stock-kernel-reboot.timer"
  if [[ ! -f "$svc" || ! -f "$tmr" ]]; then
    echo "kernel reboot timer unit missing" >&2
    return 1
  fi
  install -d -m 755 "$unit_dir"
  install -m 644 "$svc" "$unit_dir/stock-kernel-reboot.service"
  install -m 644 "$tmr" "$unit_dir/stock-kernel-reboot.timer"
  kernel_systemctl daemon-reload
  kernel_systemctl enable --now stock-kernel-reboot.timer >/dev/null
  echo "kernel reboot timer enabled"
}

kernel_ensure_services() {
  local unit cve_unit
  for unit in stock-analyzer stock-analyzer-mcp; do
    if kernel_systemctl is-enabled --quiet "$unit"; then
      continue
    fi
    kernel_systemctl enable "$unit"
  done
  cve_unit="${KERNEL_CVE_UNIT:-/etc/systemd/system/cve-2026-98432.service}"
  if [[ -f "$cve_unit" ]]; then
    if ! kernel_systemctl is-enabled --quiet cve-2026-98432.service; then
      kernel_systemctl enable cve-2026-98432.service
    fi
  fi
}

kernel_maybe_reboot() {
  local required reason
  required="${KERNEL_REBOOT_REQUIRED:-/var/run/reboot-required}"
  if [[ ! -f "$required" ]]; then
    echo "reboot not required"
    return 0
  fi
  if ! kernel_in_reboot_window; then
    echo "reboot outside window"
    return 0
  fi
  if kernel_reboot_blocked; then
    echo "reboot pending"
    return 0
  fi
  if kernel_deploy_in_progress; then
    echo "reboot pending: deploy"
    return 0
  fi
  reason="$(kernel_db_block_reason)"
  case "$reason" in
    clear) ;;
    busy)
      echo "reboot pending: database write"
      return 0
      ;;
    *)
      echo "reboot pending: database probe failed"
      return 0
      ;;
  esac
  if kernel_reboot_already_scheduled; then
    echo "reboot already scheduled"
    return 0
  fi
  kernel_ensure_services
  kernel_shutdown -r +1
  echo "reboot scheduled: shutdown -r +1"
}
