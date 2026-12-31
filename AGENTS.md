# AGY OpenSpace HQ — Charte d'orchestration multi-agents

Ce workspace héberge le réseau d'agents et de sous-agents **AGY OpenSpace** piloté par **Aria Vance (`ceo`)**, visualisé en direct dans un **diorama isométrique natif Hyprland/Waybar** (PyCairo, GTK3, `GtkLayerShell`, rendu *dirty rects*, occlusion Hyprland) et géré depuis Waybar.

## Grille de triage (avant toute délégation)

Décision prise **directement par le CEO (`ceo`)**, sans sous-agent de triage intermédiaire. **Règle** : prendre le chemin le plus court qui donne un résultat fiable. Toute **modification** de code ou de configuration passe par une vérification effective de `qa-verifier` (Chloé) avant livraison.

- **Réponse directe du CEO, sans sous-agent** : question, explication, ou lecture et diagnostic courts, sans modification.
- **1 sous-agent ciblé** : recherche ou diagnostic long, ou tâche spécialisée bien délimitée (ex. `scout-researcher`, `dev-builder`, `dev-ui`, `dev-ops`, `usage-auditor` ou `context-optimizer`). Vérification par `qa-verifier` (Chloé) dès que du code ou une configuration change.
- **Équipe + revue (`devil-advocate` + `qa-verifier`)** : demande ambiguë, chantier multi-lots, refactor structurel ou changement à risque (config, routage, sécurité, UI critique).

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
   - **Règle bloquante** : aucune modification (y compris libellé UI, config ou routage) n'est validée ni livrée sans passage effectif par les tests et un verdict `PASS` de `qa-verifier`.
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
- **Léo / Mila / Samir** exécutent leur lot de bout en bout avec contrôle local avant revue (`Samir` gère aussi `--with-systemd`, l'unité `agy-openspace-wallpaper.service` et `agentic wallpaper run`).
- **Marcus Sterling (`devil-advocate`)** peut mobiliser **`qa-verifier` (Chloé)** pour confirmer un bug ou un test avant son verdict (`APPROUVÉ` / `À CORRIGER` / `BLOQUÉ`).
- **Iris Chen (`context-optimizer`)** lance la compaction **opt-in** (`auto_compact` + `notify-send`) des sessions inactives lourdes (`≥ 8 MB` ou `≥ 120k` tokens, via `agy conversations compact -y`, sauvegardes conservées) et peut mobiliser **`memory-scribe` (Victor)** pour rédiger une fiche de reprise (`handoff`).
- **Damien Morel (`usage-auditor`)** suit l'usage multi-sessions réel (`real` vs `inferred`), le *burn-rate pace* `5h`/`7j` et le mode `privacy_mode`, et peut mobiliser **`model-router` (Inès)** pour proposer un routage plus sobre des modèles et des prompts.

## Commandes rapides

- `agentic ceo` : ouvre Aria Vance (CEO) dans l'interface GTK intégrée (`--tty` pour Kitty)
- `agentic panel` : ouvre / ferme le Centre de contrôle Waybar
- `agentic wallpaper toggle` : affiche / masque l'openspace en fond d'écran (`run` en foreground pour systemd)
- `agentic demo toggle` : active / coupe la simulation visuelle de l'openspace
- `agentic list` : liste les conversations sauvegardées (alerte `≥ 8 MB`)
- `agentic resume <id>` : reprend une conversation dans l'interface GTK intégrée (`--tty` pour Kitty)
- `agentic rename <id> "<titre>"` : renomme une conversation (`--auto` pour suggérer, `--reset` pour réinitialiser)
- `agentic compact` : compacte les conversations inactives (avec sauvegarde)
- `agentic status --json` : résumé JSON de l'état live
- `agentic doctor` : vérifie agents, `hooks.json` (avec `PostInvocation`) et PID wallpaper

## Repères techniques & limites amont

- **Hooks & limites (`antigravity-cli#2464`)** : la télémétrie s'appuie sur `SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse` et `Stop` ; `PermissionRequest` et `Notification` restent absents côté CLI amont.
- **API interne (`archive_conversation_api`)** : repose sur `ConversationService/UpdateConversation` (`ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN`), non officielle et réservée au contexte d'une session `agy` active.
- **Coût des custom agents** : l'impact exact des agents personnalisés (`~/.gemini/config/agents/*.md`) sur les quotas reste **non confirmé**.
- **Piste `agentplay`** : piste future pour le replay déterministe et le test de scénarios multi-agents.
