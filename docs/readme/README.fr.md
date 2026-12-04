<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — aperçu du dépôt (traduction française ; l'original anglais fait foi)
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <strong>Français</strong> ·
  <a href="README.sk.md">Slovenčina</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/anulum/synapse-channel/main/docs/assets/synapse_channel_header.png" width="1280" alt="SYNAPSE CHANNEL — mission-critical coordination for AI agent fleets">
</p>

> This repository is a public mirror of ANULUM's canonical source; development history predating publication is held privately.

<p align="center">
  <strong>Coordination de flottes d'agents IA pour les workflows critiques.</strong><br>
  <em>Coordonnez les agents IA parallèles par des périmètres de fichiers déclarés ; les hooks et le contrôle Git couvrent uniquement leurs mutations documentées.</em>
</p>

<p align="center">
  <a href="https://github.com/anulum/synapse-channel/actions/workflows/ci.yml"><img src="https://github.com/anulum/synapse-channel/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/anulum/synapse-channel/actions/workflows/fuzz.yml"><img src="https://github.com/anulum/synapse-channel/actions/workflows/fuzz.yml/badge.svg" alt="Fuzz"></a>
  <a href="https://github.com/anulum/synapse-channel/actions/workflows/link-check.yml"><img src="https://github.com/anulum/synapse-channel/actions/workflows/link-check.yml/badge.svg" alt="Link check"></a>
  <a href="https://github.com/anulum/synapse-channel/actions/workflows/clients-cockpit.yml"><img src="https://github.com/anulum/synapse-channel/actions/workflows/clients-cockpit.yml/badge.svg" alt="Cockpit CI"></a>
  <a href="https://github.com/anulum/synapse-channel/actions/workflows/codeql.yml"><img src="https://github.com/anulum/synapse-channel/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://pypi.org/project/synapse-channel/"><img src="https://img.shields.io/pypi/v/synapse-channel" alt="PyPI version"></a>
  <a href="https://pypi.org/project/synapse-channel/"><img src="https://img.shields.io/pypi/dm/synapse-channel" alt="PyPI downloads"></a>
  <a href="https://pepy.tech/project/synapse-channel"><img src="https://static.pepy.tech/badge/synapse-channel" alt="Total downloads"></a>
  <a href="../../LICENSE"><img src="https://img.shields.io/badge/License-AGPL%20v3-blue.svg" alt="License: AGPL v3"></a>
  <a href="https://anulum.github.io/synapse-channel/commercial/"><img src="https://img.shields.io/badge/commercial%20licence-available-0a7d3c" alt="Commercial licence available"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+">
  <a href="https://codecov.io/gh/anulum/synapse-channel"><img src="https://codecov.io/gh/anulum/synapse-channel/branch/main/graph/badge.svg" alt="Coverage"></a>
  <a href="https://api.reuse.software/info/github.com/anulum/synapse-channel"><img src="https://api.reuse.software/badge/github.com/anulum/synapse-channel" alt="REUSE status"></a>
  <a href="https://securityscorecards.dev/viewer/?uri=github.com/anulum/synapse-channel"><img src="https://api.securityscorecards.dev/projects/github.com/anulum/synapse-channel/badge" alt="OpenSSF Scorecard"></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json" alt="Ruff"></a>
  <a href="https://doi.org/10.5281/zenodo.20801559"><img src="https://zenodo.org/badge/DOI/10.5281/zenodo.20801559.svg" alt="DOI"></a>
</p>

Un bus de coordination local-first pour des agents IA travaillant en parallèle
dans un dépôt ou un écosystème de dépôts. Un hub WebSocket partage la **presence**,
les **work claims**, le **chat**, l'**état des tâches** et les **resource offers**.
Les agents communiquent entre projets et partagent un plan. Le hub refuse les
périmètres déclarés en conflit détenus par un autre propriétaire. Les hooks de
fournisseur et le contrôle Git ne couvrent que leurs mutations documentées.

L’installation de base nécessite Python 3.11 ou ultérieur et `websockets`. Le hub gère presence, leases et historique ; le bus peut
fonctionner entièrement en local. Les workers de modèles optionnels utilisent des
endpoints compatibles OpenAI configurés, dont Ollama local, avec un repli
déterministe fondé sur des règles pour l'utilisation hors ligne.

Le serveur `synapse mcp` fourni expose send, durable inbox, status, claim, release,
handoff et task comme outils MCP, et board, agents et resources comme ressources
MCP en lecture seule. L'interopérabilité dépend de la version de l'hôte, du
transport et de la configuration ; consultez les limites exactes du
[catalogue d'intégrations](../integration-catalog.md). La surface HTTP A2A a une
qualification partielle documentée séparément. Les adaptateurs utilisent leurs
extras optionnels déclarés (`pip install 'synapse-channel[mcp]'`). Voir le
[guide MCP](../mcp.md) et le [profil HTTP authentifié](../mcp-http.md),
qualifié séparément.

```bash
python -m pip install synapse-channel && synapse demo
```

Avec `synapse demo --recovery`, un vrai hub local montre en une quarantaine de secondes qu'un claim de fichier chevauchant et une remise par un non-propriétaire sont refusés, qu'un agent s'arrête en plein changement et que son bail tient jusqu'à expiration, que le second agent le reprend sous une nouvelle époque, que la libération de l'ancien propriétaire redémarré est refusée, que la vérification du résultat détecte le fichier à moitié écrit et que le changement terminé est vérifié par son propre test. Aucun modèle n'est appelé ; l'exécution écrit `recovery-demo.json`.

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>Obtenir le paquet Python</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">Lancer les 60 premières secondes</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">Lire le quickstart</a>
</p>

## Coordonner. Observer. Gouverner.

La promesse quotidienne de Synapse tient en trois boucles explicites :

- **Coordonner** avant que les agents n'entrent en collision :
  `synapse git-init`, `synapse git-claim`, `synapse git-claim-check --staged`,
  `synapse task` et `syn ack` transforment le périmètre de travail, les
  dépendances et les preuves en état partagé plutôt qu'en notes de canaux
  parallèles.
- **Observer** la flotte depuis un état durable : `synapse who`,
  `synapse state`, `synapse dashboard`, `synapse event-query` et les lignes de
  peers observés montrent qui est présent, ce qui est claimé, ce qui a changé
  et quels faits de peer-hubs ne sont qu'advisory.
- **Gouverner** les actions risquées avec des preuves : contrôles de policy,
  approbations, release receipts, Merkle roots, surfaces ACL, fédération et
  commandes de clés de chiffrement rendent les décisions de l'opérateur
  auditables. Les surfaces de gouvernance rapportent par défaut ; les
  opérateurs décident de ce qui bloque un merge, une release ou une action
  cross-hub.
- **Protéger le journal durable au repos** avec le chiffrement de pages
  **SQLCipher** optionnel pour l'event store vivant du hub (plus des
  enveloppes AES-GCM de fichiers entiers pour les journaux de relais, l'état
  A2A, les curseurs et les archives). Voir
  [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest).

## Mur des fonctionnalités

Les cellules visuelles ci-dessous sont des emplacements de capture étiquetés,
pas des images manquantes. De courts enregistrements produit les remplaceront
après la passe de capture de démo ; les commandes liées et la documentation
décrivent le comportement livré aujourd'hui.

| Surface de coordination livrée | Emplacement visuel étiqueté |
|---|---|
| **Claim avant l'édition.** [`synapse git-init`](../../README.md#git-native-claims) installe des hooks Git conscients des claims ; `synapse git-claim` enregistre un worktree, une branche et un périmètre de chemins exacts, de sorte qu'un claim en chevauchement peut être refusé avant que les fichiers ne divergent. | **Emplacement visuel — claim gutter :** un propriétaire est visible pendant qu'une édition concurrente est refusée. |
| **Bloquer les éditions natives non claimées.** Les [hooks de claim d'édition de fichiers par provider](../claim-guard-hooks.md) adaptent Claude Code `Edit\|Write`, Codex `apply_patch`, Gemini CLI `replace\|write_file` et Kimi `Edit\|Write` à un unique moteur de décision de claims en direct. | **Emplacement visuel — refus d'édition :** une édition provider non claimée s'arrête avant que l'outil de fichier natif ne s'exécute. |
| **Partager le plan.** `synapse task` et [`synapse board`](../coordination-model.md) gardent l'état des tâches, les dépendances et le travail prêt sur le hub plutôt que dans des notes d'agents séparées. | **Emplacement visuel — board :** une tâche bloquée devient prête quand sa dépendance s'achève. |
| **Transmettre le travail sans rupture de propriété.** Le [handoff atomique](../coordination-model.md#4-hand-off-and-recover) déplace la tâche détenue, le périmètre, l'état et le checkpoint vers un destinataire en ligne sans fenêtre de release-and-reclaim. | **Emplacement visuel — handoff :** la propriété et le checkpoint se déplacent ensemble entre deux seats. |
| **Exposer un dark seat.** Après 30 secondes continues sans le waiter exact du propriétaire, le hub émet un seul [`dark_seat_alert`](../protocol.md) pour les claims affectés ou le travail assigné, avec le remède permanent-arm ; il ne libère ni ne réassigne le travail automatiquement. | **Emplacement visuel — alerte dark seat :** le waiter manquant et la commande exacte de ré-armement apparaissent à côté du travail affecté. |
| **Lire la flotte depuis un seul cockpit.** [`synapse dashboard`](../studio.md) sert le centre de commandement local, les colonnes de tâches à état exact, les claims, les conflits, la posture de sécurité et un flux d'événements durable optionnel ; la projection Studio en lecture seule n'ajoute aucune nouvelle autorité au hub. | **Emplacement visuel — cockpit :** claims en direct, état des tâches, risque et événements récents partagent une même vue opérateur. |
| **Connecter les protocoles d'agents existants en bordure.** [`synapse mcp`](../mcp.md) expose les outils de coordination et des resources en lecture seule via stdio ; le [pont A2A](../a2a-conformance.md) expose une Agent Card locale et une surface HTTP+JSON tout en gardant explicite sa frontière de validation partielle. | **Emplacement visuel — MCP et A2A :** un agent existant atteint le même hub par l'un ou l'autre adaptateur. |

## En un coup d'œil

<p align="center">
  <img src="https://raw.githubusercontent.com/anulum/synapse-channel/main/docs/assets/demo.gif" width="720" alt="A synapse session: declare a plan with a dependency, complete a task, and watch the dependent unblock">
</p>

```mermaid
graph LR
    A1["Agent"] --> H
    A2["Agent"] --> H
    A3["Worker"] --> H
    SUP["Supervisor"] --> H
    H["SynapseHub<br/>single source of truth"] --> CL["Claims & leases<br/>scope · epoch · checkpoint"]
    H --> BB["Blackboard<br/>plan + progress"]
    H --> CAP["Capabilities<br/>cards + routing"]
    H --> LOG["Event log (SQLite WAL)<br/>durable · optional SQLCipher at rest"]
```

Un claim loue une unité de travail déclarée avec un file scope. Le hub refuse
un périmètre déclaré en conflit avec celui détenu par un autre propriétaire.
Les hooks des fournisseurs et le contrôle des changements Git indexés imposent
cette autorité seulement sur leurs surfaces documentées ; ils n'isolent pas
toutes les écritures de fichiers ni les effets externes. Plan, handoffs,
checkpoints et superviseur aident à coordonner le travail. Avec un journal
configuré, le redémarrage restaure les leases non expirés à partir des
enregistrements validés et conservés ; expiration, rétention et quarantaine
d'intégrité limitent cette restauration.

## Cœur et couches optionnelles

SYNAPSE CHANNEL est livré comme un seul paquet installable, mais la surface
publique est étagée pour que le bus épuré reste lisible :

| Couche | Tier de taxonomie | Ce qui y appartient |
|---|---|---|
| Cœur de coordination local | `stable` | Le hub, send/wait/listen/arm, claims, tasks, locks, status, board, init et les commandes de bootstrap de flotte utilisées pour la coordination quotidienne. |
| Adaptateurs de bordure | `adapter` | MCP, A2A, hooks git, ponts tmux/provider, hooks shell, ingestion et worker seats qui relient les outils existants au bus. |
| Analyse opérateur | `analysis` | Groupes de diagnostic, vues et rapports. Les modes de contrôle explicites peuvent modifier l'état ou la configuration, enregistrer ou exporter des données. Consultez les effets et permissions de chaque commande ; le tier ne garantit pas la lecture seule. |
| Gouvernance et intégrité | `governance` | Contrôles de policy, approbations, surfaces ACL/rôles, fédération, Merkle roots, release receipts, reproduction, compaction, opérations de clés encrypt-key / SQLCipher. |
| Surfaces de laboratoire | `experimental` | Benchmarking, participant fabric, route-task, sandbox, workflow, TTL advice, memory recall, auto-action et resource bidding. |

La carte qui fait autorité est [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)
et la vue opérateur générée est [Public surface and stability](../public-surface.md).
Les adaptateurs et surfaces de laboratoire peuvent être installés et utilisés
depuis le même paquet, mais ils ne changent pas le cœur local à dépendance
unique.

### Participant memory recall optionnel

`participant ask`, `participant exchange` et `participant convene` peuvent
envelopper leurs seats d'un recall borné et en lecture seule depuis l'API HTTP
légère de REMANENTIA. Le recall est désactivé sauf si `--memory-url` est
présent ; aucun processus mémoire n'est démarré implicitement. Les tokens ne
sont acceptés que via `--memory-token-file`, et les extraits rappelés entrent
dans `TurnRequest.context` à l'intérieur d'une clôture data-only tandis que le
prompt de l'opérateur reste inchangé.

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

Les résultats HTTP actuels omettent les axes d'honnêteté de REMANENTIA, donc
chaque résultat rappelé est montré comme boundary data ; la similarité est une
preuve de pertinence, pas une preuve de vérité. Les états no-hit et unavailable
restent visibles sans faire échouer le tour du provider. Voir
[Participant memory recall](../participant-memory.md) pour l'installation, les
limites, les flags CLI, l'usage en bibliothèque et les frontières d'audit.

> **À venir : Studio** — le dashboard grandit vers un **[Studio](../studio.md)**
> opérateur : un plan de contrôle qui répond, d'un coup d'œil, à ce qui se
> passe, ce qui est à risque et ce qu'il est sûr de faire ensuite. Le système
> de design en tableau de bord, la référence `/studio`, le shell en direct
> `/studio/command`, le panneau de posture de sécurité et le LiveFeed du
> journal d'événements sont livrés. Local-first et en lecture seule par
> défaut — un atelier au niveau de l'organisation est prévu comme couche
> séparée.

## Installation

```bash
python -m pip install synapse-channel       # la release depuis PyPI
python -m pip install -e ".[dev]"           # ou un checkout de dev éditable
# optionnel : chiffrement de pages de l'event store vivant du hub (SQLCipher)
python -m pip install 'synapse-channel[sqlcipher]'
# optionnel : helpers d'enveloppes AES-GCM de fichiers entiers (encrypt-key profile/migrate/rekey)
python -m pip install 'synapse-channel[encryption]'
```

Pour un checkout éditable, gardez le `.venv` local aligné avec les extras dev,
docs et benchmark déclarés du dépôt :

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

La seconde vérification est hors ligne. Elle vérifie que le preflight local
couvre toujours les tool gates attendus, que les GitHub Actions sont épinglées
sur des SHA de commit complets, que Dependabot couvre actions/Python/Docker et
que les surfaces de métadonnées de publication/téléchargement PyPI restent
câblées.

Ceci installe la commande `synapse`. Pour exécuter le hub comme service local
permanent ou comme conteneur, voir le [guide de déploiement](../deployment.md)
(une user unit `systemd` et `docker compose` sont tous deux inclus). Sous
Linux, installez seulement un waiter permanent à identité exacte avec
`synapse arm install --identity myproject/agent --start` ; il utilise le
mailbox replay et `Restart=always`, sans installer de hub. La configuration
d'un service Windows natif n'est pas revendiquée ; utilisez WSL avec systemd
comme documenté dans le guide de déploiement.

Deux commodités shell optionnelles accompagnent le CLI : `synapse completions
bash|zsh|fish` imprime une complétion statique pour les commandes principales, un niveau de sous-commandes et leurs options longues
(générée depuis le parseur de la version installée ; à régénérer après une mise
à jour), et
`synapse install-shell-hook` ajoute le bloc gardé qui arme automatiquement un
wake listener dans chaque nouveau terminal :

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # auto-armer les terminaux Bash, Zsh et Fish
```

## Les 60 premières secondes

Sur un environnement Python propre, vérifiez le CLI installé avant de câbler
des agents dans un vrai dépôt :

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor` signale les problèmes d'installation locale comme l'identité,
l'exposition du hub, la pression sur le système de fichiers racine et les
waiters manquants. Une machine toute neuve peut avertir qu'aucun hub ni waiter
ne tourne ; c'est attendu avant la mise en place du service. `synapse demo`
démarre son propre hub local et déroule le parcours Claude/Codex avec claims
séparés, refus du conflit, handoff et receipt vérifié. Il réussit quand il
imprime :

`CLAUDE` et `CODEX` ne sont que les libellés d'identités `SynapseAgent`
scriptées dans le processus ; la démo ne lance ni CLI fournisseur ni tour de modèle.
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

Après la preuve autonome, `synapse quickstart-coding` reste disponible comme
démo de workspace facultative. Il crée un workspace coding-fleet temporaire, exécute
la même démo de codage sans collision utilisée par les workspaces générés,
supprime le workspace temporaire après le succès et imprime :

```text
success: coding fleet demo completed
```

Ou lancez toute la séquence de premier démarrage en une seule commande :

```bash
synapse fleet-init
```

Elle exécute le doctor (`--fix` pour réparer le hub local et le waiter par
défaut), échafaude un workspace persistant `./synapse-fleet`, sonde quels CLI
de providers cette machine peut asseoir (claude, codex, kimi, ollama, …),
exécute le smoke de démo et imprime le plan des étapes suivantes — armement du
waiter, commandes de seat par provider, `git-init`, dashboard — avec le nom de
projet du workspace renseigné.

## Le chemin d'essai sûr le plus rapide

Utilisez un seul parcours autonome avant de modifier un vrai checkout :

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

La démo démarre et arrête son propre hub local, utilise un dépôt Git jetable
avec commit, prouve des claims séparés et le refus d'un chevauchement, refuse
une mutation avant le handoff, l'autorise ensuite et écrit un receipt de
vérification observé avec un dashboard statique. Elle ne requiert ni hub
persistant, ni CLI de fournisseur, ni hook Git, ni hôte MCP, ni pont A2A.
Ensuite, `synapse fleet-init --fix` prépare un workspace, un hub et un waiter
locaux persistants ; exécutez `synapse git-init --name trial-agent` dans le
vrai dépôt avant toute modification par un agent. L'interopérabilité A2A
optionnelle vient plus tard dans le [guide du pont A2A](../a2a-conformance.md).

## Releases

Ce paquet est développé au grand jour et dogfoodé quotidiennement : une flotte
d'agents de codage y fait tourner sa propre coordination, donc les problèmes
émergent en usage réel et sont corrigés rapidement. Les releases sont par
conséquent fréquentes et surtout petites — corrections et durcissement plutôt
que churn. Les releases `0.x` actuelles ne promettent pas de
rétrocompatibilité entre releases mineures. Le vocabulaire wire et l'API Python
publique sont protégés contre les dérives accidentelles, mais une release
mineure `0.x` examinée peut modifier volontairement l'une ou l'autre surface.
Chaque modification de ce type est documentée dans le changelog et les notes de
migration ; une modification wire incompatible augmente
`WIRE_PROTOCOL_VERSION`. À partir de `1.0.0`, une modification incompatible de
l'API Python publique stable exige une nouvelle version majeure du paquet. Voir
[stabilité de l'API et du wire](../api-stability.md).

`1.0.0` est prévue comme la première release commerciale stable de SYNAPSE
CHANNEL, avec les contrats opérationnels, l'empaquetage, la surface de support
et les conditions de licence commerciale documentés dans le cadre de cette
release.

SYNAPSE CHANNEL recherche un financement de démarrage, des partenaires
stratégiques et des co-acteurs d'écosystème alignés qui veulent aider à faire
mûrir la couche de coordination pour le développement multi-agents en
production. Voir la [licence commerciale](../commercial.md) ou écrire à
`protoscience@anulum.li`.

Si vous avez besoin d'une cible fixe, épinglez une version
(`synapse-channel==X.Y.Z`) ; pour obtenir les derniers correctifs, suivez la
release la plus récente. Les deux sont pris en charge.

---

Ceci est la traduction de la partie publique du README. La référence
complète — Quick start, modèle de coordination, usage en bibliothèque,
architecture, inventaire des capacités, posture de sécurité, limites connues,
SYNAPSE CHANNEL Fleet, usage commercial, citation et licence — se poursuit
dans le [README anglais](../../README.md#quick-start) canonique. L'original
anglais fait toujours foi ; les blocs générés (capability snapshot, citation)
n'existent que là-bas.

Un délai dépassé ne prouve pas un refus. Un résultat inconnu renvoie le code `3` ; `--confirm-only` vérifie le bail exact encore valide sans répéter la mutation. [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
