<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — visão geral do repositório (tradução em português do Brasil; o original em inglês é canônico)
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.es.md">Español</a> ·
  <strong>Português (Brasil)</strong> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.sk.md">Slovenčina</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/anulum/synapse-channel/main/docs/assets/synapse_channel_header.png" width="1280" alt="SYNAPSE CHANNEL — mission-critical coordination for AI agent fleets">
</p>

> This repository is a public mirror of ANULUM's canonical source; development history predating publication is held privately.

<p align="center">
  <strong>Coordenação de frotas de agentes de IA para fluxos de trabalho críticos.</strong><br>
  <em>Coordene agentes de IA paralelos por escopos de arquivos declarados; hooks e o gate de Git cobrem apenas as mutações documentadas.</em>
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

Um barramento de coordenação local-first para agentes de IA trabalhando em
paralelo em um repositório ou ecossistema de repositórios. Um hub WebSocket
compartilha **presence**, **work claims**, **chat**, **status de tarefas** e
**resource offers**. Os agentes se comunicam entre projetos e compartilham um
plano. O hub recusa escopos declarados em conflito mantidos por outro responsável.
Os hooks de provedor e o gate de Git cobrem apenas suas mutações documentadas.

A instalação básica requer Python 3.11 ou posterior e `websockets`.
O hub mantém presence, leases e histórico; o barramento pode funcionar totalmente
em uma máquina local. Workers de modelos opcionais usam endpoints compatíveis
com OpenAI configurados, incluindo Ollama local, com fallback determinístico
baseado em regras para uso offline.

O servidor `synapse mcp` incluído expõe send, durable inbox, status, claim,
release, handoff e task como ferramentas MCP, além de board, agents e resources
como recursos MCP somente leitura. A interoperabilidade depende da versão do
host, do transporte e da configuração; consulte os limites exatos no
[catálogo de integrações](../integration-catalog.md). A superfície HTTP A2A tem
qualificação parcial documentada separadamente. Os adaptadores usam seus extras
opcionais declarados (`pip install 'synapse-channel[mcp]'`). Veja o
[guia MCP](../mcp.md) e o [perfil HTTP autenticado](../mcp-http.md),
qualificado separadamente.

```bash
python -m pip install synapse-channel && synapse demo
```

Com `synapse demo --recovery`, um hub local real mostra em cerca de 40 segundos que um claim de arquivo sobreposto e um handoff feito por quem não é dono são recusados, que um agente cai no meio de uma mudança e seu lease se mantém até expirar, que o segundo agente o reivindica com uma nova época, que o release do antigo dono reiniciado é recusado, que a verificação de resultado detecta o arquivo escrito pela metade e que a mudança concluída é verificada pelo próprio teste. Nenhum modelo é chamado; a execução grava `recovery-demo.json`.

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>Obter o pacote Python</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">Rodar os primeiros 60 segundos</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">Ler o quickstart</a>
</p>

## Coordenar. Observar. Governar.

A promessa diária do Synapse são três laços explícitos:

- **Coordenar** antes que os agentes colidam: `synapse git-init`,
  `synapse git-claim`, `synapse git-claim-check --staged`, `synapse task` e
  `syn ack` transformam escopo de trabalho, dependências e evidências em
  estado compartilhado em vez de notas por canais laterais.
- **Observar** a frota a partir de estado durável: `synapse who`,
  `synapse state`, `synapse dashboard`, `synapse event-query` e as linhas de
  peers observados mostram quem está presente, o que está claimado, o que
  mudou e quais fatos de peer-hubs são apenas advisory.
- **Governar** ações arriscadas com evidências: verificações de policy,
  aprovações, release receipts, Merkle roots, superfícies ACL, federação e
  comandos de chaves de criptografia tornam as decisões do operador
  auditáveis. As superfícies de governança relatam por padrão; os operadores
  decidem o que bloqueia um merge, uma release ou uma ação cross-hub.
- **Proteger o log durável em repouso** com a criptografia de páginas
  **SQLCipher** opcional para o event store vivo do hub (mais envelopes
  AES-GCM de arquivo inteiro para logs de relay, estado A2A, cursores e
  arquivos). Veja
  [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest).

## Mural de funcionalidades

As células visuais abaixo são espaços reservados de captura rotulados, não
imagens ausentes. Gravações curtas do produto vão substituí-las após a etapa
de captura de demos; os comandos referenciados e a documentação descrevem o
comportamento entregue hoje.

| Superfície de coordenação entregue | Espaço visual rotulado |
|---|---|
| **Claim antes de editar.** [`synapse git-init`](../../README.md#git-native-claims) instala hooks de Git cientes de claims; `synapse git-claim` registra um worktree, um branch e um escopo de caminhos exatos, de modo que um claim sobreposto possa ser recusado antes que os arquivos divirjam. | **Espaço visual — claim gutter:** um proprietário fica visível enquanto uma edição concorrente é recusada. |
| **Bloquear edições nativas sem claim.** Os [hooks de claim de edição de arquivos por provider](../claim-guard-hooks.md) adaptam Claude Code `Edit\|Write`, Codex `apply_patch`, Gemini CLI `replace\|write_file` e Kimi `Edit\|Write` a um único motor de decisão de claims ao vivo. | **Espaço visual — negação de edição:** uma edição de provider sem claim é interrompida antes de a ferramenta nativa de arquivos rodar. |
| **Compartilhar o plano.** `synapse task` e [`synapse board`](../coordination-model.md) mantêm o estado das tarefas, as dependências e o trabalho pronto no hub em vez de em notas separadas dos agentes. | **Espaço visual — board:** uma tarefa bloqueada torna-se pronta quando sua dependência é concluída. |
| **Repassar o trabalho sem lacuna de propriedade.** O [handoff atômico](../coordination-model.md#4-hand-off-and-recover) move a tarefa retida, o escopo, o status e o checkpoint para um destinatário online sem janela de release-and-reclaim. | **Espaço visual — handoff:** propriedade e checkpoint movem-se juntos entre dois seats. |
| **Expor um dark seat.** Após 30 segundos contínuos sem o waiter exato do proprietário, o hub emite um único [`dark_seat_alert`](../protocol.md) para os claims afetados ou o trabalho atribuído, incluindo o remédio permanent-arm; ele não libera nem reatribui trabalho automaticamente. | **Espaço visual — alerta de dark seat:** o waiter ausente e o comando exato de rearme aparecem ao lado do trabalho afetado. |
| **Ler a frota de um único cockpit.** [`synapse dashboard`](../studio.md) serve o centro de comando local, colunas de tarefas com status exato, claims, conflitos, postura de segurança e um feed de eventos durável opcional; a projeção Studio somente leitura não adiciona nenhuma autoridade nova ao hub. | **Espaço visual — cockpit:** claims ao vivo, estado de tarefas, risco e eventos recentes compartilham uma única visão de operador. |
| **Conectar protocolos de agentes existentes na borda.** [`synapse mcp`](../mcp.md) expõe ferramentas de coordenação e resources somente leitura via stdio; a [ponte A2A](../a2a-conformance.md) expõe um Agent Card local e uma superfície HTTP+JSON mantendo explícita sua fronteira de validação parcial. | **Espaço visual — MCP e A2A:** um agente existente alcança o mesmo hub por qualquer um dos adaptadores. |

## Em resumo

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

Um claim arrenda uma unidade de trabalho declarada com um file scope. O hub
recusa um escopo declarado que conflita com o de outro proprietário. Hooks de
provedor e a verificação de alterações Git preparadas aplicam essa autoridade
apenas nas superfícies documentadas; não isolam todas as escritas de arquivos
nem os efeitos externos. Plano, handoffs, checkpoints e supervisor ajudam a
coordenar o trabalho. Com um journal configurado, o reinício restaura leases não
expirados a partir de registros validados e retidos; expiração, retenção e
quarentena de integridade limitam a restauração.

## Núcleo e camadas opcionais

O SYNAPSE CHANNEL é entregue como um único pacote instalável, mas a superfície
pública é escalonada para que o barramento enxuto permaneça claro:

| Camada | Tier de taxonomia | O que pertence ali |
|---|---|---|
| Núcleo de coordenação local | `stable` | O hub, send/wait/listen/arm, claims, tasks, locks, status, board, init e os comandos de bootstrap de frota usados na coordenação diária. |
| Adaptadores de borda | `adapter` | MCP, A2A, hooks de git, pontes tmux/provider, hooks de shell, ingestão e worker seats que conectam ferramentas existentes ao barramento. |
| Análise de operador | `analysis` | Grupos de diagnóstico, visualizações e relatórios. Controles explícitos podem alterar estado ou configuração, salvar registros ou exportar dados. Consulte os efeitos e permissões de cada comando; o tier não garante somente leitura. |
| Governança e integridade | `governance` | Verificações de policy, aprovações, superfícies ACL/de papéis, federação, Merkle roots, release receipts, reprodução, compactação, operações de chaves encrypt-key / SQLCipher. |
| Superfícies de laboratório | `experimental` | Benchmarking, participant fabric, route-task, sandbox, workflow, TTL advice, memory recall, auto-action e resource bidding. |

O mapa autoritativo é [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)
e a visão de operador gerada é [Public surface and stability](../public-surface.md).
Adaptadores e superfícies de laboratório podem ser instalados e usados a partir
do mesmo pacote, mas não mudam o núcleo local de dependência única.

### Participant memory recall opcional

`participant ask`, `participant exchange` e `participant convene` podem
envolver seus seats com recall limitado e somente leitura da API HTTP leve da
REMANENTIA. O recall fica desativado a menos que `--memory-url` esteja
presente; nenhum processo de memória é iniciado implicitamente. Tokens são
aceitos apenas via `--memory-token-file`, e os trechos recuperados entram em
`TurnRequest.context` dentro de uma cerca data-only enquanto o prompt do
operador permanece inalterado.

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

Os resultados HTTP atuais omitem os eixos de honestidade da REMANENTIA, então
cada acerto recuperado é mostrado como boundary data; similaridade é evidência
de relevância, não evidência de verdade. Os estados no-hit e unavailable
permanecem visíveis sem falhar o turno do provider. Veja
[Participant memory recall](../participant-memory.md) para configuração,
limites, flags de CLI, uso como biblioteca e fronteiras de auditoria.

> **Em breve: Studio** — o dashboard está crescendo para um
> **[Studio](../studio.md)** de operador: um plano de controle que responde,
> num relance, o que está acontecendo, o que está em risco e o que é seguro
> fazer em seguida. O sistema de design de painel de instrumentos, a
> referência `/studio`, o shell ao vivo `/studio/command`, o painel de postura
> de segurança e o LiveFeed do log de eventos já foram entregues. Local-first
> e somente leitura por padrão — uma bancada em nível de organização está
> planejada como camada separada.

## Instalação

```bash
python -m pip install synapse-channel       # a release do PyPI
python -m pip install -e ".[dev]"           # ou um checkout de dev editável
# opcional: criptografia de páginas do event store vivo do hub (SQLCipher)
python -m pip install 'synapse-channel[sqlcipher]'
# opcional: helpers de envelopes AES-GCM de arquivo inteiro (encrypt-key profile/migrate/rekey)
python -m pip install 'synapse-channel[encryption]'
```

Para um checkout editável, mantenha o `.venv` local alinhado com os extras
dev, docs e benchmark declarados do repositório:

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

A segunda verificação é offline. Ela confirma que o preflight local ainda
cobre os tool gates esperados, que as GitHub Actions estão fixadas em SHAs de
commit completos, que o Dependabot cobre actions/Python/Docker e que as
superfícies de metadados de publicação/download do PyPI continuam ligadas.

Isso instala o comando `synapse`. Para rodar o hub como um serviço local
sempre ativo ou um contêiner, veja o [guia de implantação](../deployment.md)
(uma user unit `systemd` e `docker compose` estão ambos incluídos). No Linux,
instale apenas um waiter permanente de identidade exata com
`synapse arm install --identity myproject/agent --start`; ele usa mailbox
replay e `Restart=always`, sem instalar um hub. A configuração de serviço
nativo do Windows não é reivindicada; use WSL com systemd conforme documentado
no guia de implantação.

Duas conveniências de shell opcionais acompanham o CLI: `synapse completions
bash|zsh|fish` imprime completamento estático para comandos principais, um nível de subcomandos e suas opções longas (gerado a
partir do parser da versão instalada; regenere após uma atualização), e
`synapse install-shell-hook`
adiciona o bloco guardado que arma automaticamente um wake listener em cada
novo terminal:

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # auto-armar terminais Bash, Zsh e Fish
```

## Os primeiros 60 segundos

Em um ambiente Python limpo, verifique o CLI instalado antes de ligar agentes
a um repositório real:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor` relata problemas de configuração local como identidade,
exposição do hub, pressão no sistema de arquivos raiz e waiters ausentes. Uma
máquina novinha pode avisar que nenhum hub ou waiter está rodando; isso é
esperado antes da configuração do serviço. `synapse demo` inicia seu próprio
hub local e conduz o caminho Claude/Codex com claims separados, recusa de
conflito, handoff e receipt verificado. Ele é bem-sucedido quando imprime:

`CLAUDE` e `CODEX` são apenas rótulos de identidades `SynapseAgent` roteirizadas
e executadas no processo; a demo não inicia CLIs de providers nem turnos de modelo.
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

Depois da prova autocontida, `synapse quickstart-coding` continua disponível
como demo opcional de workspace. Ele cria um workspace coding-fleet temporário, executa
a mesma demo de codificação sem colisões usada pelos workspaces gerados,
remove o workspace temporário após o sucesso e imprime:

```text
success: coding fleet demo completed
```

Ou rode toda a sequência de primeira execução como um único comando:

```bash
synapse fleet-init
```

Ele executa o doctor (`--fix` para reparar o hub local e o waiter padrão),
monta um workspace persistente `./synapse-fleet`, sonda quais CLIs de
providers esta máquina consegue assentar (claude, codex, kimi, ollama, …),
roda o smoke da demo e imprime o plano dos próximos passos — armar o waiter,
comandos de seat por provider, `git-init`, dashboard — com o nome do projeto
do workspace preenchido.

## O caminho de teste seguro mais rápido

Use um único caminho autocontido antes de alterar um checkout real:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

A demo inicia e encerra seu próprio hub local, usa um repositório Git
descartável com commit, comprova claims separados e a recusa de sobreposição,
nega uma mutação antes do handoff, permite-a depois e grava um receipt de
verificação observado junto com um dashboard estático. Ela não precisa de hub
persistente, CLI de provider, hook Git, host MCP nem ponte A2A. Depois,
`synapse fleet-init --fix` prepara um workspace, hub e waiter locais
persistentes; execute `synapse git-init --name trial-agent` no repositório real
antes de um agente editá-lo. A interoperabilidade A2A opcional vem depois no
[guia da ponte A2A](../a2a-conformance.md).

## Releases

Este pacote é desenvolvido abertamente e dogfoodado diariamente: uma frota de
agentes de codificação roda sua própria coordenação sobre ele, então os
problemas aparecem no uso real e são corrigidos rapidamente. As releases são,
portanto, frequentes e em geral pequenas — correções e endurecimento em vez de
churn. As releases `0.x` atuais não prometem retrocompatibilidade entre
releases menores. O vocabulário wire e a API Python pública são protegidos
contra deriva acidental, mas uma release menor `0.x` revisada pode alterar
deliberadamente qualquer uma dessas superfícies. Toda mudança assim é
documentada no changelog e em notas de migração; uma mudança wire incompatível
incrementa `WIRE_PROTOCOL_VERSION`. A partir da `1.0.0`, uma mudança
incompatível na API Python pública estável exige uma nova versão principal do
pacote. Veja [estabilidade da API e do wire](../api-stability.md).

A `1.0.0` está planejada como a primeira release comercial estável do SYNAPSE
CHANNEL, com os contratos operacionais, o empacotamento, a superfície de suporte
e os termos de licenciamento comercial documentados como parte dessa release.

O SYNAPSE CHANNEL busca financiamento inicial, parceiros estratégicos e
coproprietários de ecossistema alinhados que queiram ajudar a amadurecer a
camada de coordenação para o desenvolvimento multiagente em produção. Veja o
[licenciamento comercial](../commercial.md) ou escreva para
`protoscience@anulum.li`.

Se você precisa de um alvo fixo, fixe uma versão (`synapse-channel==X.Y.Z`);
para obter as correções mais recentes, acompanhe a release mais nova. Ambos
são suportados.

---

Esta é a tradução da parte pública do README. A referência completa — Quick
start, modelo de coordenação, uso como biblioteca, arquitetura, inventário de
capacidades, postura de segurança, limitações conhecidas, SYNAPSE CHANNEL
Fleet, uso comercial, citação e licença — continua no
[README em inglês](../../README.md#quick-start) canônico. O original em inglês
é sempre a referência; os blocos gerados (capability snapshot, citação)
existem apenas lá.

Um timeout não comprova uma recusa. Um resultado desconhecido retorna o código `3`; `--confirm-only` verifica a concessão exata e válida sem repetir a mutação. [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
