#!/usr/bin/env bash
# Désinstallation propre de AGY OpenSpace HQ (liens et hook uniquement ; préserve conversations et configs perso)
set -euo pipefail
CDPATH=""

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
AGENTS_DST="${HOME}/.gemini/config/agents"
HOOKS_FILE="${HOME}/.gemini/config/hooks.json"
LOCAL_BIN="${HOME}/.local/bin"
WAYBAR_LINK="${HOME}/.config/waybar/agentic_waybar.sh"
SYSTEMD_UNIT_DST="${HOME}/.config/systemd/user/agy-openspace-wallpaper.service"

DRY_RUN=false

usage() {
    cat <<'EOF'
Usage: uninstall.sh [OPTIONS]

Options:
  --dry-run   Affiche les suppressions/modifications sans rien écrire
  --help      Affiche cette aide
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=true ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "[ERREUR] Option inconnue : $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

points_to_project() {
    local link="$1"
    [ -L "$link" ] || return 1
    local resolved
    resolved="$(readlink -m -- "$link" 2>/dev/null)" || return 1
    [[ "$resolved" == "${PROJECT_ROOT}/"* ]]
}

remove_project_symlink() {
    local link="$1"
    if points_to_project "$link"; then
        if [ "$DRY_RUN" = true ]; then
            echo "[DRY-RUN] Supprimerait le lien : $link -> $(readlink -- "$link")"
        else
            rm -f -- "$link"
            echo "[OK] Lien supprimé : $link"
        fi
    fi
}

echo "=== Désinstallation de AGY OpenSpace HQ ==="

if [ -d "$AGENTS_DST" ]; then
    for link in "${AGENTS_DST}"/*; do
        [ -L "$link" ] || continue
        remove_project_symlink "$link"
    done
fi

remove_project_symlink "${LOCAL_BIN}/agentic"
remove_project_symlink "$WAYBAR_LINK"
remove_project_symlink "$SYSTEMD_UNIT_DST"

if [ -e "$HOOKS_FILE" ] || [ -L "$HOOKS_FILE" ]; then
    hook_res="$(python3 - "$HOOKS_FILE" "$DRY_RUN" <<'PY'
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

hooks_path = Path(sys.argv[1])
dry_run = sys.argv[2] == "true"

if hooks_path.is_symlink():
    if not hooks_path.exists():
        print(f"[ERREUR] Lien symbolique cassé : {hooks_path}", file=sys.stderr)
        raise SystemExit(1)
    target_path = hooks_path.resolve()
else:
    target_path = hooks_path

if not target_path.is_file():
    print("ABSENT")
    raise SystemExit(0)

try:
    raw = target_path.read_text(encoding="utf-8")
    data = json.loads(raw)
except Exception as exc:
    print(f"ERROR:{exc}")
    raise SystemExit(0)

if not isinstance(data, dict) or "agy-openspace-telemetry" not in data:
    print("ABSENT")
    raise SystemExit(0)

if dry_run:
    print("DRY_RUN_REMOVE")
    raise SystemExit(0)

del data["agy-openspace-telemetry"]
new_text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
shutil.copy2(target_path, target_path.with_name(target_path.name + ".bak"))

fd, tmp_name = tempfile.mkstemp(prefix=".hooks.", suffix=".tmp", dir=str(target_path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(new_text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_name, target_path)
finally:
    if os.path.exists(tmp_name):
        os.unlink(tmp_name)

print("REMOVED")
PY
)"
    case "$hook_res" in
        REMOVED)
            echo "[OK] Clé 'agy-openspace-telemetry' retirée de ${HOOKS_FILE} (sauvegarde .bak créée)"
            ;;
        DRY_RUN_REMOVE)
            echo "[DRY-RUN] Retirerait 'agy-openspace-telemetry' de ${HOOKS_FILE} (avec sauvegarde .bak)"
            ;;
        ABSENT)
            echo "[INFO] Clé 'agy-openspace-telemetry' absente de ${HOOKS_FILE}"
            ;;
        ERROR:*)
            echo "[AVIS] Impossible d'analyser ${HOOKS_FILE} (${hook_res#ERROR:}) : fichier laissé intact"
            ;;
    esac
fi

echo "[INFO] Conversations (~/.gemini/antigravity-cli/) et configs Waybar/Hyprland préservées."
