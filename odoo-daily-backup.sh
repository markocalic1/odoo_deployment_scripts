#!/bin/bash
# Load trusted instance settings and run the separate daily backup workflow.
set -euo pipefail
umask 077
[[ $# -ge 1 && $# -le 2 ]] || { echo 'Usage: odooctl daily-backup <instance|env-file> [--dry-run]' >&2; exit 1; }
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ENV_FILE="$1"
[[ "$ENV_FILE" == */* || "$ENV_FILE" == *.env ]] || ENV_FILE="/etc/odoo_deploy/$ENV_FILE.env"
python3 "$SCRIPT_DIR/odoo-daily-backup.py" --check-config "$ENV_FILE"
# Both files are administrator-owned shell configuration, never user input.
set -a
source "$ENV_FILE"
BACKUP_CONFIG="${DAILY_BACKUP_CONFIG:-${ENV_FILE%.env}.daily.env}"
python3 "$SCRIPT_DIR/odoo-daily-backup.py" --check-config "$BACKUP_CONFIG"
source "$BACKUP_CONFIG"
set +a
exec python3 "$SCRIPT_DIR/odoo-daily-backup.py" "${2:-}"
