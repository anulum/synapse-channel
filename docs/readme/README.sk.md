<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — prehľad repozitára (slovenský preklad; anglický originál je kanonický)
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.fr.md">Français</a> ·
  <strong>Slovenčina</strong>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/anulum/synapse-channel/main/docs/assets/synapse_channel_header.png" width="1280" alt="SYNAPSE CHANNEL — mission-critical coordination for AI agent fleets">
</p>

> This repository is a public mirror of ANULUM's canonical source; development history predating publication is held privately.

<p align="center">
  <strong>Koordinácia flotíl AI agentov pre kritické pracovné postupy.</strong><br>
  <em>Koordinujte paralelné AI agenty cez deklarované rozsahy súborov; hooky a Git gate kontrolujú iba dokumentované mutácie.</em>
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

Local-first koordinačná zbernica pre paralelne pracujúce AI agenty v jednom
repozitári alebo ekosystéme repozitárov. WebSocket hub zdieľa **presence**,
**work claims**, **chat**, **stav úloh** a **resource offers**. Agenti komunikujú
naprieč projektmi a zdieľajú jeden plán. Hub odmieta konfliktné deklarované rozsahy,
ktoré drží iný vlastník. Dokumentované provider hooky a Git gate kontrolujú len
mutácie, ktoré pokrývajú.

Základná inštalácia vyžaduje Python 3.11 alebo novší a `websockets`.
Hub spravuje presence, leases a históriu; zbernica môže bežať celá lokálne.
Voliteľní modeloví workeri používajú nakonfigurované OpenAI-kompatibilné endpointy
vrátane lokálneho Ollama servera; na offline použitie je dostupný deterministický
pravidlový fallback.

Pribalený server `synapse mcp` poskytuje send, durable inbox, status, claim,
release, handoff a task ako MCP nástroje, plus board, agents a resources ako
read-only MCP resources. Interoperabilita závisí od verzie hosta, transportu a
konfigurácie; presné hranice uvádza [katalóg integrácií](../integration-catalog.md).
HTTP rozhranie A2A má samostatne dokumentovanú čiastočnú kvalifikáciu. Adaptéry
používajú svoje deklarované voliteľné extras (`pip install 'synapse-channel[mcp]'`).
Pozri [MCP príručku](../mcp.md) a samostatne kvalifikovaný
[autentifikovaný HTTP profil](../mcp-http.md).

```bash
python -m pip install synapse-channel && synapse demo
```

S `synapse demo --recovery` skutočný lokálny hub za približne 40 sekúnd ukáže, že prekrývajúci sa claim súboru aj odovzdanie od agenta, ktorý nie je vlastníkom, sú odmietnuté, že agent spadne uprostred zmeny a jeho lease drží až do vypršania, že druhý agent ho prevezme pod novým epochom, že release reštartovaného starého vlastníka je odmietnutý, že overenie výsledku zachytí napoly zapísaný súbor a že dokončenú zmenu potvrdí jej vlastný test. Nevolá sa žiadny model; beh zapíše `recovery-demo.json`.

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>Získajte Python balík</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">Spustite prvých 60 sekúnd</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">Prečítajte si quickstart</a>
</p>

## Koordinovať. Pozorovať. Spravovať.

Každodenný prísľub Synapse tvoria tri explicitné slučky:

- **Koordinovať** skôr, než sa agenti zrazia: `synapse git-init`,
  `synapse git-claim`, `synapse git-claim-check --staged`, `synapse task`
  a `syn ack` premieňajú rozsah práce, závislosti a evidenciu na zdieľaný stav
  namiesto poznámok v bočných kanáloch.
- **Pozorovať** flotilu z trvalého stavu: `synapse who`, `synapse state`,
  `synapse dashboard`, `synapse event-query` a riadky pozorovaných peerov
  ukazujú, kto je prítomný, čo je claimnuté, čo sa zmenilo a ktoré fakty
  peer-hubov sú len advisory.
- **Spravovať** rizikové akcie s evidenciou: policy kontroly, schválenia,
  release receipts, Merkle roots, ACL plochy, federácia a príkazy pre šifrovacie
  kľúče robia rozhodnutia operátora auditovateľnými. Governance plochy štandardne
  reportujú; operátori rozhodujú, čo blokuje merge, release alebo cross-hub akciu.
- **Chrániť trvalý log v pokoji** voliteľným **SQLCipher** stránkovým šifrovaním
  živého event store hubu (plus celosúborové AES-GCM obálky pre relay logy,
  A2A stav, kurzory a archívy). Pozri
  [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest).

## Stena funkcií

Vizuálne bunky nižšie sú označené placeholdery záznamov, nie chýbajúce obrázky.
Krátke produktové nahrávky ich nahradia po demo-capture kole; odkazované príkazy
a dokumentácia opisujú dnes dodané správanie.

| Dodaná koordinačná plocha | Označený vizuálny slot |
|---|---|
| **Claim pred editom.** [`synapse git-init`](../../README.md#git-native-claims) inštaluje claim-aware Git hooky; `synapse git-claim` zaznamená presný worktree, vetvu a rozsah ciest, takže prekrývajúci sa claim možno odmietnuť skôr, než sa súbory rozídu. | **Vizuálny placeholder — claim gutter:** jeden vlastník je viditeľný, zatiaľ čo konkurenčný edit je odmietnutý. |
| **Blokovanie neclaimnutých natívnych editov súborov.** [Provider file-edit claim hooky](../claim-guard-hooks.md) adaptujú Claude Code `Edit\|Write`, Codex `apply_patch`, Gemini CLI `replace\|write_file` a Kimi `Edit\|Write` na jeden živý claim-rozhodovací engine. | **Vizuálny placeholder — odmietnutie editu:** neclaimnutý provider edit sa zastaví skôr, než sa spustí natívny súborový nástroj. |
| **Zdieľanie plánu.** `synapse task` a [`synapse board`](../coordination-model.md) držia stav úloh, závislosti a pripravenú prácu na hube namiesto oddelených poznámok agentov. | **Vizuálny placeholder — board:** blokovaná úloha sa stane pripravenou, keď sa jej závislosť dokončí. |
| **Odovzdanie práce bez medzery vo vlastníctve.** [Atomický handoff](../coordination-model.md#4-hand-off-and-recover) presúva držanú úlohu, rozsah, stav a checkpoint na online príjemcu bez okna release-and-reclaim. | **Vizuálny placeholder — handoff:** vlastníctvo a checkpoint sa presúvajú spolu medzi dvoma seatmi. |
| **Odhalenie dark seatu.** Po 30 nepretržitých sekundách bez presného waitera vlastníka hub vyšle jeden [`dark_seat_alert`](../protocol.md) pre dotknuté claims alebo pridelenú prácu, vrátane permanent-arm nápravy; prácu automaticky neuvoľňuje ani nepresúva. | **Vizuálny placeholder — dark-seat alert:** chýbajúci waiter a presný re-arm príkaz sa zobrazia vedľa dotknutej práce. |
| **Čítanie flotily z jedného kokpitu.** [`synapse dashboard`](../studio.md) servíruje lokálne veliteľské centrum, stĺpce úloh s presným stavom, claims, konflikty, bezpečnostný postoj a voliteľný trvalý event feed; read-only Studio projekcia nepridáva hubu žiadnu novú autoritu. | **Vizuálny placeholder — kokpit:** živé claims, stav úloh, riziko a nedávne udalosti zdieľajú jeden operátorský pohľad. |
| **Pripojenie existujúcich agentových protokolov na okraji.** [`synapse mcp`](../mcp.md) sprístupňuje koordinačné nástroje a read-only resources cez stdio; [A2A bridge](../a2a-conformance.md) sprístupňuje lokálnu Agent Card a HTTP+JSON plochu, pričom jej hranica čiastočnej validácie zostáva explicitná. | **Vizuálny placeholder — MCP a A2A:** existujúci agent sa dostane k tomu istému hubu cez ktorýkoľvek adaptér. |

## Na prvý pohľad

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

Claim prenajíma deklarovanú jednotku práce s file scope. Hub odmietne
konfliktný deklarovaný rozsah, ktorý už drží iný vlastník. Provider hooky a
kontrola staged Git zmien vynucujú túto autoritu iba na dokumentovaných plochách;
neizolujú všetky zápisy do súborov ani externé účinky. Plán, handoffy,
checkpointy a stall supervisor pomáhajú koordinovať prácu. S nakonfigurovaným
journalom reštart obnoví neexpirované leases z overených zachovaných záznamov;
expirácia, retencia a karanténa poškodených záznamov obmedzujú obnovu.

## Jadro a voliteľné vrstvy

SYNAPSE CHANNEL sa dodáva ako jeden inštalovateľný balík, ale verejná plocha je
odstupňovaná, aby štíhla zbernica zostala prehľadná:

| Vrstva | Taxonomický tier | Čo tam patrí |
|---|---|---|
| Lokálne koordinačné jadro | `stable` | Hub, send/wait/listen/arm, claims, tasks, locks, status, board, init a fleet bootstrap príkazy používané na každodennú koordináciu. |
| Edge adaptéry | `adapter` | MCP, A2A, git hooky, tmux/provider mosty, shell hooky, ingescia a worker seaty, ktoré pripájajú existujúce nástroje na zbernicu. |
| Operátorská analýza | `analysis` | Skupiny zamerané na diagnostiku, pohľady a reporty. Explicitné ovládacie režimy môžu meniť stav alebo konfiguráciu, ukladať záznamy či exportovať údaje. Overte účinky a oprávnenia konkrétneho príkazu; tier nezaručuje iba čítanie. |
| Governance a integrita | `governance` | Policy kontroly, schválenia, ACL/rolové plochy, federácia, Merkle roots, release receipts, reprodukcia, kompakcia, encrypt-key / SQLCipher kľúčové operácie. |
| Laboratórne plochy | `experimental` | Benchmarking, participant fabric, route-task, sandbox, workflow, TTL advice, memory recall, auto-action a resource bidding. |

Autoritatívna mapa je [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)
a generovaný operátorský pohľad je [Public surface and stability](../public-surface.md).
Adaptéry a laboratórne plochy možno inštalovať a používať z toho istého balíka,
ale nemenia lokálne jadro s jedinou závislosťou.

### Voliteľný Participant memory recall

`participant ask`, `participant exchange` a `participant convene` môžu obaliť
svoje seaty ohraničeným, read-only recallom z ľahkého HTTP API REMANENTIE.
Recall je vypnutý, pokiaľ nie je prítomné `--memory-url`; žiadny pamäťový proces
sa nespúšťa implicitne. Tokeny sa prijímajú len cez `--memory-token-file`
a recallnuté úryvky vstupujú do `TurnRequest.context` vo vnútri data-only
ohraničenia, zatiaľ čo operátorský prompt zostáva nezmenený.

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

Aktuálne HTTP výsledky vynechávajú honesty osi REMANENTIE, takže každý
recallnutý hit sa zobrazuje ako boundary data; podobnosť je evidencia
relevancie, nie evidencia pravdy. No-hit a unavailable stavy zostávajú viditeľné
bez zlyhania provider turnu. Pozri
[Participant memory recall](../participant-memory.md) pre setup, limity, CLI
flagy, knižničné použitie a hranice auditu.

> **Prichádza: Studio** — dashboard rastie do operátorského **[Studia](../studio.md)**:
> riadiacej roviny, ktorá na prvý pohľad odpovedá, čo sa deje, čo je v riziku
> a čo je bezpečné urobiť ďalej. Dizajnový systém prístrojovej dosky, `/studio`
> referencia, živý `/studio/command` shell, panel bezpečnostného postoja
> a event-log LiveFeed už boli dodané. Local-first a štandardne read-only —
> workbench na úrovni organizácie je plánovaný ako samostatná vrstva.

## Inštalácia

```bash
python -m pip install synapse-channel       # release z PyPI
python -m pip install -e ".[dev]"           # alebo editovateľný dev checkout
# voliteľné: stránkové šifrovanie živého hub event-store (SQLCipher)
python -m pip install 'synapse-channel[sqlcipher]'
# voliteľné: celosúborové AES-GCM envelope helpery (encrypt-key profile/migrate/rekey)
python -m pip install 'synapse-channel[encryption]'
```

Pri editovateľnom checkoute držte lokálny `.venv` zarovnaný s deklarovanými
dev, docs a benchmark extra závislosťami repozitára:

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

Druhá kontrola je offline. Overuje, že lokálny preflight stále pokrýva očakávané
tool gates, GitHub Actions sú pripnuté na plné commit SHA, Dependabot pokrýva
actions/Python/Docker a plochy PyPI publish/download metadát zostávajú zapojené.

Toto nainštaluje príkaz `synapse`. Ako spustiť hub ako vždy zapnutú lokálnu
službu alebo kontajner, pozri [deployment príručku](../deployment.md)
(`systemd` user unit aj `docker compose` sú pribalené). Na Linuxe nainštalujete
len permanentný exact-identity waiter cez
`synapse arm install --identity myproject/agent --start`; používa mailbox replay
a `Restart=always`, bez inštalácie hubu. Natívny Windows service setup nie je
deklarovaný; použite WSL so systemd podľa deployment príručky.

S CLI sa dodávajú dve voliteľné shell pohodlia: `synapse completions
bash|zsh|fish` vypíše statické completion pre hlavné príkazy, jednu úroveň podpríkazov a ich dlhé prepínače (generované zo živého
parsera nainštalovanej verzie; po aktualizácii ho vygenerujte znova) a
`synapse install-shell-hook` pridá strážený
blok, ktorý v každom novom termináli automaticky armuje wake listener:

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # auto-arm Bash, Zsh a Fish terminálov
```

## Prvých 60 sekúnd

Na čistom Python prostredí overte nainštalované CLI skôr, než zapojíte agentov
do skutočného repozitára:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor` reportuje lokálne setup problémy ako identita, expozícia hubu,
tlak na root filesystem a chýbajúce waitery. Úplne nový stroj môže varovať, že
nebeží žiadny hub ani waiter; pred setupom služby je to očakávané. `synapse
demo` spustí vlastný lokálny hub a prevedie Claude/Codex tok s oddelenými
claimami, odmietnutím konfliktu, handoffom a overeným receiptom. Uspeje, keď
vypíše:

Mená `CLAUDE` a `CODEX` sú iba štítky skriptovaných in-process objektov
`SynapseAgent`; demo nespúšťa provider CLI ani modelové turny.
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

Po samostatnom dôkaze zostáva `synapse quickstart-coding` dostupný ako voliteľné
workspace demo. Vytvorí dočasný coding-fleet workspace, spustí to
isté bezkolízne coding demo používané generovanými workspacemi, po úspechu
dočasný workspace odstráni a vypíše:

```text
success: coding fleet demo completed
```

Alebo spustite celú first-run sekvenciu ako jeden príkaz:

```bash
synapse fleet-init
```

Spustí doctor (`--fix` na opravu predvoleného lokálneho hubu a waitera),
vyskladá perzistentný `./synapse-fleet` workspace, sonduje, ktoré provider CLI
tento stroj vie usadiť (claude, codex, kimi, ollama, …), spustí demo smoke
a vypíše plán ďalších krokov — armovanie waitera, per-provider seat príkazy,
`git-init`, dashboard — s doplneným menom projektu workspacu.

## Najrýchlejšia bezpečná skúšobná cesta

Pred zmenou skutočného checkoutu použite jednu samostatnú cestu:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

Demo spustí a ukončí vlastný lokálny hub, použije jednorazový commitnutý Git
repozitár, preukáže oddelené claimy a odmietnutie prekrytia, odmietne mutáciu
pred handoffom, po handoffe ju povolí a zapíše pozorovaný verifikačný receipt
so statickým dashboardom. Nepotrebuje perzistentný hub, provider CLI, Git hook,
MCP host ani A2A bridge. Potom `synapse fleet-init --fix` pripraví perzistentný
lokálny workspace, hub a waiter; `synapse git-init --name trial-agent` spustite
v skutočnom repozitári pred prvou editáciou agentom. Voliteľná A2A
interoperabilita je až nadväzujúci krok v
[A2A bridge príručke](../a2a-conformance.md).

## Releasy

Tento balík sa vyvíja otvorene a denne sa dogfooduje: flotila kódovacích agentov
na ňom prevádzkuje vlastnú koordináciu, takže problémy sa objavia v reálnom
použití a rýchlo sa opravia. Releasy sú preto časté a väčšinou malé — opravy
a hardening namiesto churnu. Aktuálne `0.x` releasy nesľubujú spätnú
kompatibilitu medzi minor releasmi. Wire slovník a verejné Python API chránia
testy pred náhodným driftom, no skontrolovaný `0.x` minor release môže
ktorúkoľvek z týchto plôch zámerne zmeniť. Každá taká zmena musí byť v
changelogu a migračných poznámkach; nekompatibilná wire zmena zvýši
`WIRE_PROTOCOL_VERSION`. Od `1.0.0` vyžaduje breaking zmena stabilného verejného
Python API novú major verziu balíka. Pozri
[stabilitu API a wire protokolu](../api-stability.md).

`1.0.0` je plánovaný ako prvý stabilný komerčný release SYNAPSE CHANNEL
s operačnými kontraktmi, balením, support plochou a podmienkami komerčného
licencovania zdokumentovanými ako súčasť toho releasu.

SYNAPSE CHANNEL hľadá startup financovanie, strategických partnerov a spriaznených
spoluvlastníkov ekosystému, ktorí chcú pomôcť dozrieť koordinačnú vrstvu pre
produkčný multi-agentový vývoj. Pozri [komerčné licencovanie](../commercial.md)
alebo napíšte na `protoscience@anulum.li`.

Ak potrebujete pevný cieľ, pripnite verziu (`synapse-channel==X.Y.Z`); ak chcete
najnovšie opravy, sledujte najnovší release. Oboje je podporované.

---

Toto je preklad verejnej časti README. Kompletná referencia — Quick start,
model koordinácie, použitie ako knižnica, architektúra, inventár schopností,
bezpečnostný postoj, známe obmedzenia, SYNAPSE CHANNEL Fleet, komerčné použitie,
citácia a licencia — pokračuje v kanonickom
[anglickom README](../../README.md#quick-start). Anglický originál je vždy
smerodajný; generované bloky (capability snapshot, citácia) existujú len tam.

Timeout nepotvrdzuje zamietnutie claimu. Neznámy výsledok má kód `3`; `--confirm-only` overí presnú platnú lease bez opakovania mutácie. [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
