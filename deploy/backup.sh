#!/bin/sh
# 毎日のDBバックアップ（14日分保持）。cron 例:
#   30 3 * * * /opt/spi/deploy/backup.sh >> /opt/spi/backups/backup.log 2>&1
set -eu
cd "$(dirname "$0")/.."
mkdir -p backups
FILE="backups/spi_$(date +%Y%m%d_%H%M).sql.gz"
docker compose exec -T db pg_dump -U spi -d spi --no-owner | gzip > "$FILE"
find backups -name 'spi_*.sql.gz' -mtime +14 -delete
echo "$(date '+%F %T') backup ok: $FILE"
