#!/usr/bin/env bash
# Installation et diagnostic idempotents de AGY OpenSpace HQ (Arch Linux / Hyprland / Waybar / agy)
set -euo pipefail
CDPATH=""

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
AGENTS_SRC="${PROJECT_ROOT}/agents"
AGENTS_DST="${HOME}/.gemini/config/agents"
HOOKS_FILE="${HOME}/.gemini/config/hooks.json"
LOCAL_BIN="${HOME}/.local/bin"
WAYBAR_DIR="${HOME}/.config/waybar"
WAYBAR_LINK="${WAYBAR_DIR}/agentic_waybar.sh"
SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"
SYSTEMD_UNIT_SRC="${PROJECT_ROOT}/systemd/agy-openspace-wallpaper.service"
SYSTEMD_UNIT_DST="${SYSTEMD_USER_DIR}/agy-openspace-wallpaper.service"
TEMPLATES_DIR="${PROJECT_ROOT}/templates"

CHECK_ONLY=false
INSTALL_DEPS=false
SKIP_WAYBAR=false
WITH_SYSTEMD=false
PRINT_SNIPPETS=false

usage() {
    cat <<'EOF'
Usage: install.sh [OPTIONS]

Options:
  --check           Diagnostic seul (aucune modification de $HOME)
  --install-deps    Installe les paquets Arch manquants via sudo pacman -S --needed
  --skip-waybar     Ne crée pas le lien ~/.config/waybar/agentic_waybar.sh
  --with-systemd    Lie l'unité systemd utilisateur dans ~/.config/systemd/user/
  --print-snippets  Affiche les modèles Waybar / Hyprland (autonome sans modifier $HOME si utilisé seul)
  --help            Affiche cette aide
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --check) CHECK_ONLY=true ;;
        --install-deps) INSTALL_DEPS=true ;;
        --skip-waybar) SKIP_WAYBAR=true ;;
        --with-systemd) WITH_SYSTEMD=true ;;
        --print-snippets) PRINT_SNIPPETS=true ;;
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

print_templates() {
    echo ""
    echo "=== Modèles d'intégration (${TEMPLATES_DIR}) ==="
    for tpl in \
        "${TEMPLATES_DIR}/waybar-modules.jsonc" \
        "${TEMPLATES_DIR}/waybar-style.css" \
        "${TEMPLATES_DIR}/hyprland.conf" \
        "${TEMPLATES_DIR}/hyprland-lua.lua"; do
        if [ -f "$tpl" ]; then
            echo "  - $tpl"
            if [ "$PRINT_SNIPPETS" = true ]; then
                echo "----- $(basename -- "$tpl") -----"
                cat -- "$tpl"
                echo ""
            fi
        fi
    done
}

# --print-snippets autonome (si utilisé seul, sans --install-deps ni --check)
if [ "$PRINT_SNIPPETS" = true ] && [ "$INSTALL_DEPS" = false ] && [ "$CHECK_ONLY" = false ]; then
    print_templates
    exit 0
fi

MISSING_PACMAN_PKGS=()
MISSING_COUNT=0
AGY_MISSING=false

add_pkg() {
    local pkg="$1"
    local existing
    for existing in "${MISSING_PACMAN_PKGS[@]:-}"; do
        if [ "$existing" = "$pkg" ]; then
            return 0
        fi
    done
    MISSING_PACMAN_PKGS+=("$pkg")
}

check_cli() {
    local bin_name="$1"
    local pacman_pkg="$2"
    if command -v "$bin_name" >/dev/null 2>&1; then
        echo "[OK]       CLI : $bin_name ($(command -v "$bin_name"))"
    else
        echo "[MANQUANT] CLI : $bin_name"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        if [ "$bin_name" = "agy" ]; then
            AGY_MISSING=true
        elif [ -n "$pacman_pkg" ]; then
            add_pkg "$pacman_pkg"
        fi
    fi
}

check_python_gi() {
    local ns="$1"
    local ver="$2"
    local pacman_pkg="$3"
    if ! command -v python3 >/dev/null 2>&1; then
        echo "[MANQUANT] Python GI : ${ns} ${ver} (python3 absent)"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "$pacman_pkg"
        return 0
    fi
    if python3 - "$ns" "$ver" <<'PY' >/dev/null 2>&1
import sys, gi
gi.require_version(sys.argv[1], sys.argv[2])
__import__(f"gi.repository.{sys.argv[1]}")
PY
    then
        echo "[OK]       Python GI : ${ns} ${ver}"
    else
        echo "[MANQUANT] Python GI : ${ns} ${ver}"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "python-gobject"
        add_pkg "$pacman_pkg"
    fi
}

check_python_mod() {
    local mod="$1"
    local pacman_pkg="$2"
    if ! command -v python3 >/dev/null 2>&1; then
        echo "[MANQUANT] Python module : ${mod} (python3 absent)"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "$pacman_pkg"
        return 0
    fi
    if python3 -c "import ${mod}" >/dev/null 2>&1; then
        echo "[OK]       Python module : ${mod}"
    else
        echo "[MANQUANT] Python module : ${mod}"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "$pacman_pkg"
    fi
}

check_font() {
    if ! command -v fc-list >/dev/null 2>&1; then
        echo "[MANQUANT] Police : JetBrainsMono Nerd Font (fc-list absent)"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "ttf-jetbrains-mono-nerd"
        return 0
    fi
    local families
    families="$(fc-list : family 2>/dev/null || true)"
    if grep -qi "JetBrainsMono Nerd Font" <<<"$families"; then
        echo "[OK]       Police : JetBrainsMono Nerd Font"
    else
        echo "[MANQUANT] Police : JetBrainsMono Nerd Font"
        MISSING_COUNT=$((MISSING_COUNT + 1))
        add_pkg "ttf-jetbrains-mono-nerd"
    fi
}

run_dependency_checks() {
    MISSING_PACMAN_PKGS=()
    MISSING_COUNT=0
    AGY_MISSING=false

    echo "=== Vérification des dépendances ==="
    check_cli "python3" "python"
    check_cli "agy" ""
    check_cli "hyprctl" "hyprland"
    check_cli "waybar" "waybar"
    check_cli "kitty" "kitty"
    check_cli "wl-paste" "wl-clipboard"
    check_cli "xdg-open" "xdg-utils"

    check_python_mod "gi" "python-gobject"
    check_python_gi "Gtk" "3.0" "gtk3"
    check_python_gi "GtkLayerShell" "0.1" "gtk-layer-shell"
    check_python_gi "Pango" "1.0" "pango"
    check_python_gi "PangoCairo" "1.0" "pango"
    check_python_mod "cairo" "python-cairo"
    check_font

    if [ "${#MISSING_PACMAN_PKGS[@]}" -gt 0 ]; then
        echo ""
        echo "Commande Arch Linux suggérée :"
        echo "  sudo pacman -S --needed ${MISSING_PACMAN_PKGS[*]}"
    fi
    if [ "$AGY_MISSING" = true ]; then
        echo ""
        echo "[NOTE] 'agy' (Antigravity CLI) n'est pas dans les dépôts pacman standard : installez-le séparément."
    fi
}

is_project_symlink() {
    local link="$1"
    [ -L "$link" ] || return 1
    local resolved
    resolved="$(readlink -m -- "$link" 2>/dev/null)" || return 1
    [[ "$resolved" == "${PROJECT_ROOT}/"* ]]
}

safe_symlink() {
    local src="$1"
    local dst="$2"
    if [ -d "$dst" ] && [ ! -L "$dst" ]; then
        echo "[ERREUR] Répertoire existant à l'emplacement du lien : $dst" >&2
        exit 1
    fi
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        if ! is_project_symlink "$dst"; then
            mv -f -- "$dst" "${dst}.bak"
            echo "[AVERTISSEMENT] Cible existante sauvegardée : ${dst}.bak"
        fi
    fi
    ln -sfn -- "$src" "$dst"
}

run_dependency_checks

if [ "$INSTALL_DEPS" = true ] && [ "$CHECK_ONLY" = false ] && [ "${#MISSING_PACMAN_PKGS[@]}" -gt 0 ]; then
    echo ""
    echo "=== Installation des paquets Arch manquants ==="
    if command -v pacman >/dev/null 2>&1; then
        sudo pacman -S --needed "${MISSING_PACMAN_PKGS[@]}"
        echo ""
        run_dependency_checks
    else
        echo "[ERREUR] pacman introuvable sur ce système." >&2
        exit 1
    fi
fi

if [ "$CHECK_ONLY" = true ]; then
    echo ""
    echo "=== État de l'installation actuelle ==="
    CHECK_FAILED=false

    if [ -L "${LOCAL_BIN}/agentic" ] && [ -e "${LOCAL_BIN}/agentic" ]; then
        echo "[OK]       CLI lié : ${LOCAL_BIN}/agentic -> $(readlink -- "${LOCAL_BIN}/agentic")"
    elif [ -L "${LOCAL_BIN}/agentic" ]; then
        echo "[MANQUANT] CLI lien cassé : ${LOCAL_BIN}/agentic"
        CHECK_FAILED=true
    else
        echo "[MANQUANT] CLI non lié : ${LOCAL_BIN}/agentic"
        CHECK_FAILED=true
    fi

    hook_diag="$(python3 - "$HOOKS_FILE" <<'PY'
import json
import os
import sys
from pathlib import Path

hooks_path = Path(sys.argv[1])
if hooks_path.is_symlink() and not hooks_path.exists():
    print("BROKEN_LINK")
    raise SystemExit(0)
if not hooks_path.exists():
    print("ABSENT")
    raise SystemExit(0)
target = hooks_path.resolve()
if not target.is_file():
    print("NOT_FILE")
    raise SystemExit(0)
try:
    data = json.loads(target.read_text(encoding="utf-8"))
except Exception as exc:
    print(f"INVALID_JSON:{exc}")
    raise SystemExit(0)
if not isinstance(data, dict):
    print("NON_DICT")
    raise SystemExit(0)
entry = data.get("agy-openspace-telemetry")
if not isinstance(entry, dict):
    print("NO_KEY")
    raise SystemExit(0)

cmds = []
for key in ("SessionStart", "PreInvocation", "PostInvocation", "Stop"):
    for item in entry.get(key) or []:
        if isinstance(item, dict) and isinstance(item.get("command"), str):
            cmds.append(item["command"])
for key in ("PreToolUse", "PostToolUse"):
    for matcher in entry.get(key) or []:
        if isinstance(matcher, dict):
            for h in matcher.get("hooks") or []:
                if isinstance(h, dict) and isinstance(h.get("command"), str):
                    cmds.append(h["command"])

if not cmds:
    print("NO_CMD")
    raise SystemExit(0)
post_inv = entry.get("PostInvocation")
if not isinstance(post_inv, list) or not any(
    isinstance(i, dict)
    and isinstance(i.get("command"), str)
    and "hook_handler.py" in i["command"]
    for i in post_inv
):
    print("MISSING_POST_INVOCATION")
    raise SystemExit(0)
missing = [c for c in cmds if not os.path.exists(c)]
if missing:
    print(f"MISSING_CMD:{missing[0]}")
    raise SystemExit(0)
enabled = entry.get("enabled", True)
print("OK_ENABLED" if enabled else "OK_DISABLED")
PY
)"
    case "$hook_diag" in
        OK_ENABLED)
            echo "[OK]       Hook présent et actif dans ${HOOKS_FILE}"
            ;;
        OK_DISABLED)
            echo "[OK]       Hook présent (désactivé : enabled=false) dans ${HOOKS_FILE}"
            ;;
        BROKEN_LINK)
            echo "[ERREUR]   Hook symlink cassé : ${HOOKS_FILE}"
            CHECK_FAILED=true
            ;;
        INVALID_JSON:*|NON_DICT)
            echo "[ERREUR]   Hook JSON invalide dans ${HOOKS_FILE} (${hook_diag})"
            CHECK_FAILED=true
            ;;
        MISSING_CMD:*)
            echo "[MANQUANT] Commande hook introuvable (${hook_diag#MISSING_CMD:}) dans ${HOOKS_FILE}"
            CHECK_FAILED=true
            ;;
        MISSING_POST_INVOCATION)
            echo "[MANQUANT] Hook PostInvocation absent dans ${HOOKS_FILE} (relancez install.sh)"
            CHECK_FAILED=true
            ;;
        *)
            echo "[MANQUANT] Hook absent ou incomplet dans ${HOOKS_FILE} (${hook_diag})"
            CHECK_FAILED=true
            ;;
    esac

    if [ -L "$WAYBAR_LINK" ] && [ -e "$WAYBAR_LINK" ]; then
        echo "[OK]       Script Waybar lié : ${WAYBAR_LINK} -> $(readlink -- "$WAYBAR_LINK")"
    elif [ -L "$WAYBAR_LINK" ]; then
        echo "[MANQUANT] Script Waybar lien cassé : ${WAYBAR_LINK}"
    else
        echo "[INFO]     Script Waybar non lié : ${WAYBAR_LINK}"
    fi

    if [ -L "$SYSTEMD_UNIT_DST" ] && [ -e "$SYSTEMD_UNIT_DST" ]; then
        echo "[OK]       Unité systemd liée : ${SYSTEMD_UNIT_DST} -> $(readlink -- "$SYSTEMD_UNIT_DST")"
    elif [ -L "$SYSTEMD_UNIT_DST" ]; then
        echo "[MANQUANT] Unité systemd lien cassé : ${SYSTEMD_UNIT_DST}"
        if [ "$WITH_SYSTEMD" = true ]; then
            CHECK_FAILED=true
        fi
    else
        if [ "$WITH_SYSTEMD" = true ]; then
            echo "[MANQUANT] Unité systemd non liée : ${SYSTEMD_UNIT_DST}"
            CHECK_FAILED=true
        else
            echo "[INFO]     Unité systemd non liée : ${SYSTEMD_UNIT_DST} (option --with-systemd)"
        fi
    fi

    if [[ ":${PATH}:" != *":${LOCAL_BIN}:"* ]]; then
        echo "[AVIS]     ${LOCAL_BIN} n'est pas dans \$PATH"
    fi
    print_templates
    if [ "$MISSING_COUNT" -gt 0 ] || [ "$CHECK_FAILED" = true ]; then
        exit 1
    fi
    exit 0
fi

echo ""
echo "=== Installation dans ${HOME} ==="
# Pré-validation stricte de hooks.json avant toute modification de $HOME
python3 - "$HOOKS_FILE" <<'PY'
import json
import sys
from pathlib import Path

hooks_path = Path(sys.argv[1])
if hooks_path.is_symlink():
    if not hooks_path.exists():
        print(f"[ERREUR] Lien symbolique cassé : {hooks_path}", file=sys.stderr)
        raise SystemExit(1)
    target_path = hooks_path.resolve()
else:
    target_path = hooks_path

if target_path.is_dir():
    print(f"[ERREUR] {target_path} est un répertoire.", file=sys.stderr)
    raise SystemExit(1)

if target_path.is_file():
    raw = target_path.read_text(encoding="utf-8")
    if raw.strip():
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"[ERREUR] JSON invalide dans {hooks_path} : {exc}", file=sys.stderr)
            raise SystemExit(1)
        if not isinstance(loaded, dict):
            print(f"[ERREUR] Racine JSON non-objet dans {hooks_path} (attendu: dict).", file=sys.stderr)
            raise SystemExit(1)
PY

mkdir -p -- "$AGENTS_DST" "$LOCAL_BIN" "$(dirname -- "$HOOKS_FILE")"

# 1. Nettoyage des symlinks morts pointant strictement vers ${PROJECT_ROOT}/ puis liens des agents
for link in "${AGENTS_DST}"/*.md; do
    [ -L "$link" ] || continue
    if is_project_symlink "$link" && [ ! -e "$link" ]; then
        rm -f -- "$link"
    fi
done

agent_count=0
for md in "${AGENTS_SRC}"/*.md; do
    [ -f "$md" ] || continue
    name="$(basename -- "$md")"
    safe_symlink "$md" "${AGENTS_DST}/${name}"
    agent_count=$((agent_count + 1))
done
echo "[OK] ${agent_count} agents liés dans ${AGENTS_DST}"

# 2. Permissions exécutables et CLI global ~/.local/bin/agentic
for exe in \
    "${PROJECT_ROOT}/bin/agentic" \
    "${PROJECT_ROOT}/waybar/agentic_waybar.sh" \
    "${PROJECT_ROOT}/core/hook_handler.py" \
    "${PROJECT_ROOT}/ui/openspace_wallpaper.py" \
    "${PROJECT_ROOT}/ui/control_panel.py" \
    "${PROJECT_ROOT}/ui/waybar_status.py" \
    "${PROJECT_ROOT}/scripts/install.sh" \
    "${PROJECT_ROOT}/scripts/uninstall.sh"; do
    if [ -f "$exe" ]; then
        chmod +x -- "$exe"
    fi
done
safe_symlink "${PROJECT_ROOT}/bin/agentic" "${LOCAL_BIN}/agentic"
echo "[OK] CLI lié : ${LOCAL_BIN}/agentic"

# 3. Wrapper Waybar (si dossier présent et sans --skip-waybar)
if [ "$SKIP_WAYBAR" = false ] && [ -d "$WAYBAR_DIR" ]; then
    safe_symlink "${PROJECT_ROOT}/waybar/agentic_waybar.sh" "$WAYBAR_LINK"
    echo "[OK] Script Waybar lié : ${WAYBAR_LINK}"
elif [ "$SKIP_WAYBAR" = true ]; then
    echo "[INFO] Liaison Waybar ignorée (--skip-waybar)"
else
    echo "[INFO] Dossier ${WAYBAR_DIR} absent : lien Waybar ignoré"
fi

# 3b. Unité systemd utilisateur (opt-in --with-systemd)
if [ "$WITH_SYSTEMD" = true ]; then
    if [ -f "$SYSTEMD_UNIT_SRC" ]; then
        mkdir -p -- "$SYSTEMD_USER_DIR"
        safe_symlink "$SYSTEMD_UNIT_SRC" "$SYSTEMD_UNIT_DST"
        echo "[OK] Unité systemd liée : ${SYSTEMD_UNIT_DST}"
        echo "     Activation : systemctl --user daemon-reload && systemctl --user enable --now agy-openspace-wallpaper.service"
    else
        echo "[ERREUR] Unité systemd introuvable : ${SYSTEMD_UNIT_SRC}" >&2
        exit 1
    fi
fi

# 4. Fusion atomique de agy-openspace-telemetry dans ~/.gemini/config/hooks.json
#    - Refuse toute réécriture si JSON malformé, racine non-dict ou symlink cassé.
#    - Préserve le symlink éventuel en écrivant sur la cible résolue (+ flush/fsync).
#    - Préserve enabled=false existant et ne crée .bak que si le contenu réel change.
hook_status="$(python3 - "$HOOKS_FILE" "${PROJECT_ROOT}/core/hook_handler.py" <<'PY'
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

hooks_path = Path(sys.argv[1])
handler_cmd = sys.argv[2]

if hooks_path.is_symlink():
    if not hooks_path.exists():
        print(f"[ERREUR] Lien symbolique cassé : {hooks_path}", file=sys.stderr)
        raise SystemExit(1)
    target_path = hooks_path.resolve()
else:
    target_path = hooks_path

if target_path.is_dir():
    print(f"[ERREUR] {target_path} est un répertoire.", file=sys.stderr)
    raise SystemExit(1)

old_text = None
data = {}
if target_path.is_file():
    old_text = target_path.read_text(encoding="utf-8")
    if old_text.strip():
        try:
            loaded = json.loads(old_text)
        except json.JSONDecodeError as exc:
            print(f"[ERREUR] JSON invalide dans {hooks_path} : {exc}", file=sys.stderr)
            raise SystemExit(1)
        if not isinstance(loaded, dict):
            print(f"[ERREUR] Racine JSON non-objet dans {hooks_path} (attendu: dict).", file=sys.stderr)
            raise SystemExit(1)
        data = loaded

existing_entry = data.get("agy-openspace-telemetry")
enabled_val = existing_entry.get("enabled", True) if isinstance(existing_entry, dict) else True
if not isinstance(enabled_val, bool):
    enabled_val = True

data["agy-openspace-telemetry"] = {
    "enabled": enabled_val,
    "SessionStart": [
        {"type": "command", "command": handler_cmd, "timeout": 5}
    ],
    "PreInvocation": [
        {"type": "command", "command": handler_cmd, "timeout": 5}
    ],
    "PostInvocation": [
        {"type": "command", "command": handler_cmd, "timeout": 5}
    ],
    "PreToolUse": [
        {
            "matcher": "*",
            "hooks": [
                {"type": "command", "command": handler_cmd, "timeout": 5}
            ],
        }
    ],
    "PostToolUse": [
        {
            "matcher": "*",
            "hooks": [
                {"type": "command", "command": handler_cmd, "timeout": 5}
            ],
        }
    ],
    "Stop": [
        {"type": "command", "command": handler_cmd, "timeout": 5}
    ],
}

new_text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
if old_text == new_text:
    print("UNCHANGED")
    raise SystemExit(0)

if old_text is not None:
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

print("BACKUP_AND_UPDATED" if old_text is not None else "CREATED")
PY
)"

case "$hook_status" in
    UNCHANGED)
        echo "[OK] Hook télémétrie déjà à jour dans ${HOOKS_FILE} (aucun .bak créé)"
        ;;
    BACKUP_AND_UPDATED)
        echo "[OK] Hook télémétrie mis à jour dans ${HOOKS_FILE} (sauvegarde .bak créée)"
        ;;
    CREATED)
        echo "[OK] Hook télémétrie créé dans ${HOOKS_FILE}"
        ;;
esac

if [[ ":${PATH}:" != *":${LOCAL_BIN}:"* ]]; then
    echo ""
    echo "[AVERTISSEMENT] ${LOCAL_BIN} n'est pas dans votre \$PATH."
    echo "Ajoutez par exemple dans ~/.bashrc ou ~/.zshrc :"
    echo "  export PATH=\"\${HOME}/.local/bin:\${PATH}\""
fi

print_templates

if [ -x "${PROJECT_ROOT}/bin/agentic" ]; then
    echo ""
    echo "=== Vérification finale (agentic doctor) ==="
    "${PROJECT_ROOT}/bin/agentic" doctor || true
fi
