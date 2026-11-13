#!/bin/bash
# Load trusted instance settings and run the separate daily backup workflow.
set -euo pipefail
umask 077
[[ $# -ge 1 && $# -le 2 ]] || { echo 'Usage: odooctl daily-backup <instance|env-file> [--dry-run]' >&2; exit 1; }
ENV_FILE="$1"
[[ "$ENV_FILE" == */* || "$ENV_FILE" == *.env ]] || ENV_FILE="/etc/odoo_deploy/$ENV_FILE.env"
[[ -r "$ENV_FILE" ]] || { echo 'Missing instance env file' >&2; exit 1; }
# Both files are administrator-owned shell configuration, never user input.
set -a
source "$ENV_FILE"
BACKUP_CONFIG="${DAILY_BACKUP_CONFIG:-${ENV_FILE%.env}.daily.env}"
[[ -r "$BACKUP_CONFIG" ]] || { echo 'Missing daily backup config' >&2; exit 1; }
source "$BACKUP_CONFIG"
set +a
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
exec python3 "$SCRIPT_DIR/odoo-daily-backup.py" "${2:-}"
