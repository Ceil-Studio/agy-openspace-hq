# AGY OpenSpace HQ — Charte d'orchestration multi-agents

Ce workspace héberge le réseau d'agents et de sous-agents **AGY OpenSpace** piloté par **Aria Vance (`ceo`)**, visualisé en direct dans un fond d'écran openspace interactif et géré depuis Waybar.

## Flux de travail standard

1. **Cadrage & Reformulation** (pour toute demande complexe ou ambiguë)
   - `prompt-refiner` (Solène) reformule la demande en objectif, contraintes et critères de réussite.
   - `scope-guardian` (Théo) remet en question le périmètre et élimine toute sur-ingénierie.
2. **Exploration & Architecture**
   - `scout-researcher` (Kael) cartographie l'existant en lecture seule (aucune supposition).
   - `systems-architect` (Noé) découpe le travail en lots indépendants.
3. **Exécution spécialisée**
   - `dev-builder` (Léo) : logique métier, Python/Node/Bash, CLI.
   - `dev-ui` (Mila) : GTK3, CSS, Waybar, Cairo, ergonomie visuelle.
   - `dev-ops` (Samir) : Hyprland, systemd, tmux, sauvegardes, scripts système.
4. **Revue contradictoire & Vérification**
   - `devil-advocate` (Marcus) remet en question les décisions d'archi, de sécurité et de code (`APPROUVÉ` / `À CORRIGER` / `BLOQUÉ`).
   - `qa-verifier` (Chloé) exécute tests, contrôles syntaxiques et vérifications visuelles.
5. **Contexte, Mémoire & Observatoire Usage**
   - `context-optimizer` (Iris) surveille la taille du contexte et recommande la compaction ou le découpage en sous-agents.
   - `memory-scribe` (Victor) rédige des fiches courtes de reprise (`handoff`).
   - `usage-auditor` (Damien) supervise la consommation multi-sessions (tokens, cache, sorties, outils).
   - `model-router` (Inès) audite le routage de modèles (`pro`/`flash`/`flash_lite`) et la sobriété des prompts.

## Autonomie hiérarchique des bureaux

Chaque bureau traite de façon **autonome** toute demande confiée par son supérieur (1 niveau de délégation max, sans boucle infinie) :

- **Aria Vance (`ceo`)** pilote l'ensemble et arbitre les livrables finaux.
- **Solène Mercier (`prompt-refiner`)** peut mobiliser **`scope-guardian` (Théo)** pour simplifier un brief avant de le renvoyer au CEO.
- **Noé Bernard (`systems-architect`)** peut mobiliser **`scout-researcher` (Kael)** pour vérifier les faits du dépôt avant de figer son architecture.
- **Léo / Mila / Samir** exécutent leur lot de bout en bout avec contrôle local avant revue.
- **Marcus Sterling (`devil-advocate`)** peut mobiliser **`qa-verifier` (Chloé)** pour confirmer un bug ou un test avant son verdict (`APPROUVÉ` / `À CORRIGER` / `BLOQUÉ`).
- **Iris Chen (`context-optimizer`)** lance la compaction autonome des sessions inactives lourdes (`agy conversations compact -y`, sauvegardes conservées) et peut mobiliser **`memory-scribe` (Victor)** pour rédiger une fiche de reprise (`handoff`).
- **Damien Morel (`usage-auditor`)** suit l'usage multi-sessions réel et peut mobiliser **`model-router` (Inès)** pour proposer un routage plus sobre des modèles et des prompts.

## Commandes rapides

- `agentic ceo` : ouvre Aria Vance (CEO) dans l'interface GTK intégrée (`--tty` pour Kitty)
- `agentic panel` : ouvre / ferme le Centre de contrôle Waybar
- `agentic wallpaper toggle` : affiche / masque l'openspace en fond d'écran
- `agentic demo toggle` : active / coupe la simulation visuelle de l'openspace
- `agentic list` : liste les conversations sauvegardées
- `agentic resume <id>` : reprend une conversation dans l'interface GTK intégrée (`--tty` pour Kitty)
- `agentic compact` : compacte les conversations inactives (avec sauvegarde)
- `agentic status --json` : résumé JSON de l'état live
