#!/bin/sh
set -e # Exit immediately if a command exits with a non-zero status.

# 2026-12-28: re-exec under idle IO + low CPU priority. The nightly read stream
# (~1GB/s for 2.5h) was triggering host-wide reclaim/swap storms on aurora
# (iowait 60-86%, D-state pileups) because the backup ran full-priority.
# ionice -c3 = only use the disk when nothing else wants it.
if [ -z "$_BACKUP_NICE_REEXEC" ]; then
    export _BACKUP_NICE_REEXEC=1
    exec ionice -c3 nice -n 19 "$0" "$@"
fi

# Construct the repository path from environment variables passed by docker-compose
REPO="sftp:${SFTP_USER}@${SFTP_HOST}:${SFTP_PATH}"

fail() {
    echo "FATAL: $*" >&2
    exit 1
}

require_dir() {
    [ -d "$1" ] || fail "required backup source directory missing: $1"
}

require_file() {
    [ -f "$1" ] || fail "required backup source file missing: $1"
}

echo "--- Verifying backup source completeness ---"
require_dir /source/.ssh
require_dir /source/.skm
require_dir /source/dotfiles
require_dir /source/projects/personal
require_file /source/.skm/ghost/id_rsa
require_file /source/projects/personal/homelab-mono/dataops/systemd/restic-docker-compose/.env

project_count=$(find /source/projects/personal -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)
[ "$project_count" -ge 50 ] || fail "only $project_count project directories visible; refusing a partial backup"

env_count=$(find /source/projects/personal -maxdepth 2 -type f -name .env 2>/dev/null | wc -l)
[ "$env_count" -ge 20 ] || fail "only $env_count direct project .env files visible; refusing a partial backup"

echo "--- Backup source preflight OK ($project_count project dirs, $env_count direct project .env files) ---"

if [ "${PREFLIGHT_ONLY:-0}" = "1" ]; then
    exit 0
fi

# 1. Run the backup
# -----------------
echo "--- Starting backup for ${BACKUP_SOURCE} ---"
restic backup /source --verbose -r "${REPO}"
echo "--- Backup complete ---"

# 2. Clean up old snapshots according to the policy
# --------------------------------------------------
echo "--- Pruning old snapshots --- 
(Policy: keep last 7 daily, 4 weekly, 6 monthly)"
restic forget \
    --prune \
    --keep-daily 7 \
    --keep-weekly 4 \
    --keep-monthly 6 \
    -r "${REPO}"

echo "--- Backup and prune process finished successfully ---"
