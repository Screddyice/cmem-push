#!/usr/bin/env bash
# Nightly database backup. Run by the scheduler in each environment.
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL must be set}"
: "${APP_ENV:?APP_ENV must be set}"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
file="/tmp/backup-${APP_ENV}-${stamp}.sql.gz"

pg_dump --no-owner "$DATABASE_URL" | gzip > "$file"
echo "wrote $file"
