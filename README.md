# AGY OpenSpace HQ

Réseau d'agents et sous-agents natifs Antigravity (`agy`), pilotable depuis **Waybar** et visualisé en direct dans un **fond d'écran openspace isométrique interactif** sous Arch Linux / Hyprland.

![AGY OpenSpace HQ](docs/preview.png)

## Fonctionnalités

- **7 bureaux / 14 agents spécialisés** (`ceo`, `prompt-refiner`, `scope-guardian`, `scout-researcher`, `systems-architect`, `dev-builder`, `dev-ui`, `dev-ops`, `devil-advocate`, `qa-verifier`, `context-optimizer`, `memory-scribe`, `usage-auditor`, `model-router`) liés nativement dans `~/.gemini/config/agents/`.
- **Diorama isométrique low-poly interactif** (fond d'écran Wayland via `GtkLayerShell`, rendu vectoriel Cairo par *dirty rects*, halos d'activité, paquets animés entre bureaux, clics directs sur les bureaux et consoles murales).
- **Centre de contrôle GTK3 multi-onglets** :
  - **Chat multi-onglets** en parallèle : rendu Markdown Pango (liens cliquables, blocs de code), pièces jointes images/fichiers (sélecteur, glisser-déposer ou `Ctrl+V` presse-papiers Wayland), sélecteur d'effort de raisonnement (`--effort` : *Auto*, *Éco*, *Équil.*, *Haut*, *Max*) et relais de contexte (*handoff*).
  - **Conversations**, **Bureaux**, **Contexte** et **Journal** en temps réel.
- **Observatoire Usage & Tokens** : affichage des quotas officiels 5h / 7j (Gemini et modèles tiers via `agy usage`), taux de cache global et suivi multi-sessions.
- **Auto-compact hybride (Iris Chen)** : compaction autonome ou manuelle des conversations inactives lourdes (`≥ 8 MB` ou `≥ 120k` tokens, inactives depuis `≥ 15 min`, avec sauvegardes conservées par `agy`).

## Architecture des 7 bureaux (14 agents)

| Bureau | Agent | Rôle | Modèle |
| :--- | :--- | :--- | :--- |
| **Direction Générale** | Aria Vance (`ceo`) | Orchestration & arbitrage final | `pro` |
| **Cadrage & Brief** | Solène Mercier (`prompt-refiner`) | Reformule la demande brute en brief clair | `flash` |
| **Cadrage & Brief** | Théo Moreau (`scope-guardian`) | Anti-sur-ingénierie, challenge le périmètre | `flash` |
| **Étude & Archi** | Kael Laurent (`scout-researcher`) | Exploration codebase & docs (lecture seule) | `flash` |
| **Étude & Archi** | Noé Bernard (`systems-architect`) | Architecture modulaire & découpage en lots | `pro` |
| **Développement** | Léo Takahashi (`dev-builder`) | Logique métier, scripts, CLI | `inherit` |
| **Développement** | Mila Costa (`dev-ui`) | UI GTK3, Cairo, Waybar, CSS, ergonomie | `inherit` |
| **Développement** | Samir Haddad (`dev-ops`) | Hyprland, Waybar, tmux, sauvegardes | `flash` |
| **Revue & QA** | Marcus Sterling (`devil-advocate`) | Avocat du diable (`APPROUVÉ`/`À CORRIGER`/`BLOQUÉ`) | `pro` |
| **Revue & QA** | Chloé Dubois (`qa-verifier`) | Tests exécutés & vérifications visuelles | `flash` |
| **Centre Contexte & Mémoire** | Iris Chen (`context-optimizer`) | Suivi tokens, cache & auto-compaction | `flash_lite` |
| **Centre Contexte & Mémoire** | Victor Lefèvre (`memory-scribe`) | Fiches de reprise (`handoff`) | `flash` |
| **Observatoire Usage & Tokens** | Damien Morel (`usage-auditor`) | Audit multi-sessions & quotas 5h/7j | `flash` |
| **Observatoire Usage & Tokens** | Inès Benali (`model-router`) | Optimisation des prompts & routage de modèles | `flash_lite` |

## Installation rapide (1 commande)

Via SSH :

```bash
git clone git@github.com:Ceil-Studio/agy-openspace-hq.git ~/.local/share/agy-openspace && ~/.local/share/agy-openspace/scripts/install.sh --install-deps
```

Via HTTPS :

```bash
git clone https://github.com/Ceil-Studio/agy-openspace-hq.git ~/.local/share/agy-openspace && ~/.local/share/agy-openspace/scripts/install.sh --install-deps
```

> Le script vérifie les dépendances, crée les symlinks idempotents (`~/.gemini/config/agents/`, `~/.local/bin/agentic`, `~/.config/waybar/agentic_waybar.sh`), configure le hook `agy-openspace-telemetry` dans `~/.gemini/config/hooks.json` (avec sauvegarde `.bak` uniquement si le fichier change) et lance `agentic doctor`.

## Prérequis (Arch Linux)

- **Système & WM** : Arch Linux, `hyprland`, `waybar`, `kitty`, `wl-clipboard` (`wl-paste`), `xdg-utils` (`xdg-open`).
- **Python & GTK3** : `python`, `python-gobject` (`Gtk 3.0`, `GtkLayerShell 0.1`, `Pango 1.0`, `PangoCairo 1.0`), `python-cairo`, `gtk-layer-shell`.
- **Police** : `ttf-jetbrains-mono-nerd` (*JetBrainsMono Nerd Font*).
- **CLI Antigravity** : `agy` installé et disponible dans `$PATH` (fourni séparément des dépôts `pacman`).

Diagnostic seul sans rien modifier :

```bash
~/.local/share/agy-openspace/scripts/install.sh --check
```

Options de `scripts/install.sh` : `--check`, `--install-deps`, `--skip-waybar`, `--print-snippets`, `--help`.

## Intégration Waybar & Hyprland

Des modèles prêts à copier (sans aucune configuration personnelle) sont fournis dans [`templates/`](templates/) :

- [`templates/waybar-modules.jsonc`](templates/waybar-modules.jsonc) : module `group/agentic` + 5 sous-modules `custom/agentic*` à ajouter à `~/.config/waybar/config.jsonc`.
- [`templates/waybar-style.css`](templates/waybar-style.css) : styles `#agentic`, `#group-agentic` et `#custom-agentic*` pour `~/.config/waybar/style.css`.
- [`templates/hyprland.conf`](templates/hyprland.conf) : `exec-once` + raccourcis `Super + A` et `Super + Shift + A` pour Hyprland classique.
- [`templates/hyprland-lua.lua`](templates/hyprland-lua.lua) : snippet `hl.exec_cmd` / `hl.bind` pour les utilisateurs de `hyprland-lua`.

Pour afficher directement tous les extraits dans le terminal :

```bash
~/.local/share/agy-openspace/scripts/install.sh --check --print-snippets
```

## Utilisation dans Waybar & raccourcis

- **Capsule `󰚩`** :
  - **Clic gauche** : ouvrir / fermer le Centre de contrôle
  - **Clic droit** : afficher / masquer le fond d'écran OpenSpace
  - **Clic milieu** : ouvrir une nouvelle session **CEO** dans l'interface GTK
  - **Au survol** : tiroir rapide (`󰐕` CEO, `󰭹` Conversations, `󰍹` OpenSpace, `󰘚` Contexte)
- **Raccourcis Hyprland** :
  - `Super + A` : ouvrir / fermer le Centre de contrôle
  - `Super + Shift + A` : afficher / masquer le fond d'écran OpenSpace

## Commandes CLI (`agentic`)

```bash
agentic ceo                    # Ouvrir Aria Vance (CEO) dans l'UI GTK (--tty pour Kitty)
agentic agent devil-advocate   # Ouvrir un agent spécialisé dans l'UI GTK (--tty pour Kitty)
agentic panel                  # Ouvrir / fermer le Centre de contrôle
agentic wallpaper toggle       # Afficher / masquer le fond d'écran OpenSpace
agentic demo toggle            # Activer / couper la simulation visuelle
agentic list                   # Lister les conversations sauvegardées
agentic resume <id>            # Reprendre dans l'UI GTK (--tty pour focaliser/reprendre Kitty)
agentic close <id>             # Fermer proprement le terminal actif d'une conv.
agentic compact --dry-run      # Aperçu avant compaction des sessions inactives
agentic auto-compact status    # État de l'auto-compaction hybride (on/off/now/status)
agentic delete <id>            # Supprimer une conversation
agentic status                 # Résumé de la télémétrie en direct (--json disponible)
agentic doctor                 # Vérifier l'installation
```

## Mise à jour & désinstallation

Mettre à jour depuis le dépôt :

```bash
cd ~/.local/share/agy-openspace && git pull && ./scripts/install.sh
```

Désinstaller proprement (supprime uniquement les symlinks pointant vers le dépôt et la clé `agy-openspace-telemetry` de `~/.gemini/config/hooks.json`, sans jamais supprimer vos conversations ni vos fichiers Waybar/Hyprland) :

```bash
~/.local/share/agy-openspace/scripts/uninstall.sh --dry-run
~/.local/share/agy-openspace/scripts/uninstall.sh
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```
