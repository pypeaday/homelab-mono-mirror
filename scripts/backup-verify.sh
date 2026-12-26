#!/usr/bin/env bash
# backup-verify.sh — prove the restic repo actually restores.
#
#   backup-verify.sh                 # check + verified subset restore + freshness
#   CHECK_ONLY=1 backup-verify.sh    # integrity check only (fast, no restore)
#   FULL_RESTORE=1 RESTORE_TARGET=/large/empty/path backup-verify.sh
#
# Env:
#   RESTIC_REPO   default sftp:nic@192.168.1.9:/tank/encrypted/nas/nic-home/
#   RESTIC_KEY    default dataops/systemd/restic-docker-compose/.ssh/id_rsa
#   MAX_STALE_HOURS  default 24  (alert if newest snapshot is older)
#   MAX_STALE_DAYS   legacy fallback when MAX_STALE_HOURS is unset
#   RESTORE_TARGET  base directory for restore tests (default /tmp)
#   RESTORE_INCLUDES  optional whitespace-separated snapshot paths for subset restore
#   KEEP_RESTORE=1  keep the subset restore directory for inspection
#   GOTIFY_URL/GOTIFY_TOKEN  optional - notify on failure
set -euo pipefail

REPO="${RESTIC_REPO:-sftp:nic@192.168.1.9:/tank/encrypted/nas/nic-home/}"
SSH_IDENTITY="${RESTIC_KEY:-}"
repo_unlock_file="${RESTIC_PASSWORD_FILE:-}"
if [ -z "$SSH_IDENTITY" ]; then
  SSH_IDENTITY=dataops/systemd/restic-docker-compose/.ssh/id_rsa
fi
if [ -z "$repo_unlock_file" ]; then
  repo_unlock_file=dataops/systemd/restic-docker-compose/.restic-password
fi
if [ -n "${MAX_STALE_HOURS:-}" ]; then
  max_stale_hours="$MAX_STALE_HOURS"
else
  max_stale_hours=$(( ${MAX_STALE_DAYS:-1} * 24 ))
fi
RESTORE_BASE="${RESTORE_TARGET:-/tmp}"

export RESTIC_PASSWORD_FILE="$repo_unlock_file"
# accept-new: self-heals across host rebuilds; known_hosts in repo may be stale
SSH_OPTS="-i $SSH_IDENTITY -o StrictHostKeyChecking=accept-new -o BatchMode=yes"
if [ -n "${RESTIC_KNOWN_HOSTS:-}" ]; then
  SSH_OPTS="$SSH_OPTS -o UserKnownHostsFile=$RESTIC_KNOWN_HOSTS"
fi
RESTIC=(restic -r "$REPO" -o "sftp.args=$SSH_OPTS")

notify() {
  [ -n "${GOTIFY_URL:-}" ] && [ -n "${GOTIFY_TOKEN:-}" ] || return 0
  curl -sf -X POST "$GOTIFY_URL?token=$GOTIFY_TOKEN" \
    -F "title=${2:-backup-verify}" -F "message=$1" -F "priority=${3:-8}" || true
}

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

if ! command -v restic >/dev/null; then
  echo "installing restic..."
  restic_version=0.18.1
  restic_archive="/tmp/restic-${restic_version}-$$.bz2"
  restic_bin="/tmp/restic-${restic_version}-$$"
  restic_sha256=680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d
  curl -fsSL "https://github.com/restic/restic/releases/download/v${restic_version}/restic_${restic_version}_linux_amd64.bz2" \
    -o "$restic_archive"
  printf '%s  %s\n' "$restic_sha256" "$restic_archive" | sha256sum -c - >/dev/null
  bunzip2 -dc "$restic_archive" > "$restic_bin"
  chmod +x "$restic_bin"
  rm -f "$restic_archive"
  RESTIC[0]="$restic_bin"
fi

echo "=== restic check ==="
"${RESTIC[@]}" check
echo "check OK"

count=0
if [ "${CHECK_ONLY:-0}" != "1" ]; then
  mkdir -p "$RESTORE_BASE"

  if [ "${FULL_RESTORE:-0}" = "1" ]; then
    echo "=== restore test (FULL) ==="
    case "$RESTORE_BASE" in
      ""|/|/tmp|/var/tmp|"$HOME") fail "unsafe FULL_RESTORE target: $RESTORE_BASE" ;;
    esac
    target="$RESTORE_BASE"
    find "$target" -mindepth 1 -delete
    "${RESTIC[@]}" restore latest --target "$target" --verify
  else
    echo "=== restore test (verified subset) ==="
    target=$(mktemp -d "$RESTORE_BASE/restic-verify.XXXXXX")
    cleanup_target() {
      if [ "${KEEP_RESTORE:-0}" != "1" ]; then
        rm -rf -- "$target"
      fi
    }
    trap cleanup_target EXIT

    includes=()
    if [ -n "${RESTORE_INCLUDES:-}" ]; then
      read -r -a includes <<< "$RESTORE_INCLUDES"
    else
      includes=(
        /source/.ssh
        /source/.skm/ghost
        /source/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/.env
        /source/projects/personal/1man1band-website/.env
      )
    fi

    include_args=()
    for include in "${includes[@]}"; do
      include_args+=(--include "$include")
    done

    "${RESTIC[@]}" restore latest --target "$target" --verify "${include_args[@]}"
  fi

  count=$(find "$target" -type f | wc -l)
  size=$(du -s "$target" | cut -f1)
  echo "restored $count files (${size}K) in $target"
  [ "$count" -ge 5 ] && [ "$size" -gt 0 ] || fail "restore produced too little data"
fi

echo "=== snapshot freshness ==="
latest=$("${RESTIC[@]}" snapshots --json --latest 1 | python3 -c "import json,sys; print(max(e['time'] for e in json.load(sys.stdin)))")
now_epoch=$(date +%s)
latest_epoch=$(date -d "$latest" +%s)
age_seconds=$((now_epoch - latest_epoch))
age_hours=$((age_seconds / 3600))
max_stale_seconds=$((max_stale_hours * 3600))
echo "latest snapshot: $latest (${age_hours}h old; limit ${max_stale_hours}h)"
if [ "$age_seconds" -gt "$max_stale_seconds" ]; then
  notify "Latest backup snapshot is ${age_hours} hours old — backups appear STOPPED" "backup stale" 8
  fail "backup stale"
fi

echo "=== all good ==="
if [ "${NOTIFY_SUCCESS:-1}" != "0" ]; then
  notify "restic check+restore OK (${count:-0} files, snapshot ${age_hours}h old)" "backup verified" 3
fi
