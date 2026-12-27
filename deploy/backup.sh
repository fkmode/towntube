#!/usr/bin/env bash
# Sauvegarde TownTube : dump PostgreSQL + archive du stockage (vidéos/miniatures).
# Le fichier .env n'est PAS inclus (il contient les secrets) — sauvegardez-le séparément, hors ligne.
#
# Usage :
#   ./deploy/backup.sh [dossier_destination]
#   BACKUP_RETENTION_DAYS=21 ./deploy/backup.sh /mnt/backups
#
# Exemple de cron (tous les jours à 04:15 UTC) :
#   15 4 * * * cd /opt/towntube && ./deploy/backup.sh >> /var/log/towntube-backup.log 2>&1
set -euo pipefail

HUB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HUB_DIR"

mkdir -p "${1:-$HUB_DIR/backups}"
BACKUP_DIR="$(cd "${1:-$HUB_DIR/backups}" && pwd)"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"

# Charge .env pour POSTGRES_USER / POSTGRES_DB (sans afficher les valeurs).
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
PG_USER="${POSTGRES_USER:-towntube}"
PG_DB="${POSTGRES_DB:-towntube}"

echo "[backup] $(date -u +%FT%TZ) début -> $BACKUP_DIR"

# 1) Base de données (format SQL compressé, restaurable avec psql)
docker compose exec -T db pg_dump -U "$PG_USER" -d "$PG_DB" --no-owner --clean --if-exists \
  | gzip -9 > "$BACKUP_DIR/db-$STAMP.sql.gz"

# 2) Stockage applicatif (miniatures conservées ; vidéos sources si CLEANUP_SOURCE_AFTER_UPLOAD=false)
docker compose run --rm --no-deps -T \
  -v "$BACKUP_DIR:/backup" \
  worker tar czf "/backup/storage-$STAMP.tar.gz" -C /data/storage .

# 3) Rotation
find "$BACKUP_DIR" -maxdepth 1 -type f \
  \( -name 'db-*.sql.gz' -o -name 'storage-*.tar.gz' \) \
  -mtime +"$RETENTION_DAYS" -print -delete

echo "[backup] $(date -u +%FT%TZ) terminé"
ls -lh "$BACKUP_DIR" | tail -n +2
