#!/bin/bash
# Pull OPNsense config.xml over ssh (host alias: router -> dumbledore@192.168.1.1,
# wheel group can read /conf). Keeps current + last 30 dated copies in
# ~/backups/opnsense — inside aurora's /home/nic, so restic's nightly
# nas-backup sweeps it to ghost, which replicates to harbor + ghost-vault.
# Run weekly via host cron:
#   0 4 * * 0 /home/nic/projects/personal/homelab-mono/scripts/maintenance/backup-opnsense.sh
set -euo pipefail

DEST="${OPNSENSE_BACKUP_DIR:-$HOME/backups/opnsense}"
mkdir -p "$DEST"

ssh -o ConnectTimeout=10 -o BatchMode=yes router 'cat /conf/config.xml' > "$DEST/config.xml.tmp"
mv "$DEST/config.xml.tmp" "$DEST/config.xml"
cp -a "$DEST/config.xml" "$DEST/config-$(date +%F).xml"
ls -t "$DEST"/config-2*.xml 2>/dev/null | tail -n +31 | xargs -r rm -f

echo "opnsense config: $(wc -c < "$DEST/config.xml") bytes -> $DEST"
