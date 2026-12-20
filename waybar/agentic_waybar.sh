#!/usr/bin/env bash
set -euo pipefail
CDPATH=""
SCRIPT_DIR="$(cd -- "$(dirname -- "$(readlink -f -- "$0")")" && pwd)"
exec python3 "${SCRIPT_DIR}/../ui/waybar_status.py"
