<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — 仓库概览（简体中文翻译；英文原文为准）
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <strong>简体中文</strong> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a> ·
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
  <strong>面向关键任务工作流的 AI 智能体集群协调层。</strong><br>
  <em>通过声明的文件范围协调并行 AI 智能体；hook 和 Git 检查仅覆盖各自文档规定的修改边界。</em>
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

一条本地优先的协调总线，服务于在单个仓库或仓库生态中并行工作的 AI 智能体。
WebSocket 中枢共享 **presence**、**work claims**、**聊天**、**任务状态**和
**resource offers**。智能体跨项目通信并共享计划。中枢拒绝与其他所有者持有的
已声明范围冲突的 claim。provider hook 和 Git 检查仅覆盖各自文档规定的修改边界。

基础安装需要 Python 3.11 或更新版本以及 `websockets`。
中枢管理 presence、leases 和历史记录；总线可以完全在本地运行。
可选的模型 worker 使用已配置的 OpenAI 兼容端点，包括本地 Ollama；
离线使用可选择确定性的规则回退。

随附的 `synapse mcp` 服务器将 send、durable inbox、status、claim、release、
handoff、task 暴露为 MCP 工具，将 board、agents、resources 暴露为只读 MCP
resources。互操作性取决于宿主版本、传输方式和配置；具体支持边界见
[集成目录](../integration-catalog.md)。A2A HTTP 接口的部分验证范围单独说明。
适配器使用声明的可选 extras（`pip install 'synapse-channel[mcp]'`）。参见
[MCP 指南](../mcp.md)和单独验证的[认证 HTTP 配置](../mcp-http.md)。

```bash
python -m pip install synapse-channel && synapse demo
```

运行 `synapse demo --recovery`，真实的本地 hub 会在约 40 秒内展示：重叠的文件 claim 和非所有者发起的 handoff 被拒绝；代理在修改中途崩溃，其 lease 在到期前一直有效；第二个代理以新的 epoch 认领；重启后的旧所有者的 release 被拒绝；结果验证发现写了一半的文件；完成的修改由其自身测试验证。不调用任何模型；运行会写出 `recovery-demo.json`。

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>获取 Python 包</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">运行最初 60 秒</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">阅读快速入门</a>
</p>

## 协调。观察。治理。

Synapse 的日常承诺是三条显式回路：

- **协调** — 在智能体相撞之前：`synapse git-init`、`synapse git-claim`、
  `synapse git-claim-check --staged`、`synapse task` 和 `syn ack` 把工作
  范围、依赖关系和证据变成共享状态，而不是旁路笔记。
- **观察** — 从持久状态读取舰队：`synapse who`、`synapse state`、
  `synapse dashboard`、`synapse event-query` 以及被观察的对等行展示谁在线、
  什么被 claim、什么发生了变化、哪些对等 hub 的事实只是 advisory。
- **治理** — 用证据约束高风险操作：policy 检查、审批、release receipts、
  Merkle roots、ACL 表面、联邦（federation）和加密密钥命令使操作员的决策
  可审计。治理表面默认只报告；由操作员决定什么会阻止一次 merge、release
  或跨 hub 操作。
- **保护静态的持久日志** — 为 hub 的实时事件存储提供可选的 **SQLCipher**
  页级加密（另有面向中继日志、A2A 状态、游标和归档的整文件 AES-GCM 信封）。
  参见 [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest)。

## 功能墙

下方的视觉单元格是带标签的截屏占位符，不是缺失的图片。短的产品录像会在
演示捕捉环节之后替换它们；链接的命令和文档描述的是今天已交付的行为。

| 已交付的协调表面 | 带标签的视觉插槽 |
|---|---|
| **先 claim 再编辑。** [`synapse git-init`](../../README.md#git-native-claims) 安装感知 claim 的 Git 钩子；`synapse git-claim` 记录精确的 worktree、分支和路径范围，使重叠的 claim 可以在文件分叉之前被拒绝。 | **视觉占位 — claim gutter：** 一个所有者可见，而一个竞争编辑被拒绝。 |
| **阻止未 claim 的原生文件编辑。** [各提供商的文件编辑 claim 钩子](../claim-guard-hooks.md)把 Claude Code `Edit\|Write`、Codex `apply_patch`、Gemini CLI `replace\|write_file` 和 Kimi `Edit\|Write` 适配到同一个实时 claim 决策引擎。 | **视觉占位 — 编辑拒绝：** 未 claim 的提供商编辑在原生文件工具运行之前就被停下。 |
| **共享计划。** `synapse task` 和 [`synapse board`](../coordination-model.md) 把任务状态、依赖关系和就绪工作保存在 hub 上，而不是各个智能体分散的笔记里。 | **视觉占位 — 看板：** 被阻塞的任务在其依赖完成后变为就绪。 |
| **交接工作而不产生所有权空档。** [原子 handoff](../coordination-model.md#4-hand-off-and-recover) 把持有的任务、范围、状态和检查点移交给在线接收者，没有 release-and-reclaim 的窗口期。 | **视觉占位 — handoff：** 所有权和检查点在两个 seat 之间一起移动。 |
| **揭露 dark seat。** 当所有者的精确 waiter 连续缺席 30 秒后，hub 会针对受影响的 claims 或已分配的工作发出一条 [`dark_seat_alert`](../protocol.md)，并附上 permanent-arm 补救方法；它不会自动释放或重新分配工作。 | **视觉占位 — dark seat 警报：** 缺失的 waiter 和精确的重新武装命令出现在受影响工作的旁边。 |
| **从一个座舱读取整个舰队。** [`synapse dashboard`](../studio.md) 提供本地指挥中心、精确状态的任务列、claims、冲突、安全态势和可选的持久事件流；只读的 Studio 投影不为 hub 增加任何新权限。 | **视觉占位 — 座舱：** 实时 claims、任务状态、风险和近期事件共享同一个操作员视图。 |
| **在边缘接入既有的智能体协议。** [`synapse mcp`](../mcp.md) 通过 stdio 暴露协调工具和只读 resources；[A2A 桥](../a2a-conformance.md)暴露本地 Agent Card 和 HTTP+JSON 表面，同时让其部分验证的边界保持显式。 | **视觉占位 — MCP 与 A2A：** 既有智能体通过任一适配器到达同一个 hub。 |

## 一览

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

claim 以 file scope 租用已声明的工作单元。hub 会拒绝与另一所有者持有的
范围冲突的已声明范围。提供商 hooks 和 staged Git 检查只在文档列出的操作
范围内执行权限检查，并不隔离所有文件写入或外部效果。计划、handoff、
检查点和停滞监督者帮助协调工作。配置 journal 后，重启会从经过验证且仍然
保留的记录中恢复未过期的 leases；过期、保留策略和完整性隔离会限制可恢复的范围。

## 核心与可选层

SYNAPSE CHANNEL 以单个可安装的包交付，但公开表面是分层的，以保持精简总线
的清晰：

| 层 | 分类 tier | 归属内容 |
|---|---|---|
| 本地协调核心 | `stable` | hub、send/wait/listen/arm、claims、tasks、locks、status、board、init，以及日常协调使用的舰队引导命令。 |
| 边缘适配器 | `adapter` | MCP、A2A、git 钩子、tmux/提供商桥、shell 钩子、摄取，以及把既有工具接到总线上的 worker seats。 |
| 操作员分析 | `analysis` | 以诊断、视图和报告为主的命令组。显式控制模式可以修改状态或配置、保存记录或导出数据。请核对每个命令的效果与权限；tier 不保证只读。 |
| 治理与完整性 | `governance` | policy 检查、审批、ACL/角色表面、联邦、Merkle roots、release receipts、复现、压实，以及 encrypt-key / SQLCipher 密钥操作。 |
| 实验表面 | `experimental` | 基准测试、participant fabric、route-task、sandbox、workflow、TTL advice、memory recall、auto-action 和 resource bidding。 |

权威地图是 [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)，
生成的操作员视图是 [Public surface and stability](../public-surface.md)。
适配器和实验表面可以从同一个包安装和使用，但它们不改变单一依赖的本地核心。

### 可选的 Participant memory recall

`participant ask`、`participant exchange` 和 `participant convene` 可以用
来自 REMANENTIA 轻量 HTTP API 的受限只读 recall 包裹它们的 seat。除非提供
`--memory-url`，否则 recall 处于禁用状态；不会隐式启动任何记忆进程。令牌
只通过 `--memory-token-file` 接受，被召回的片段在 data-only 围栏内进入
`TurnRequest.context`，而操作员的提示词保持不变。

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

当前的 HTTP 结果不含 REMANENTIA 的 honesty 轴，因此每个被召回的命中都显示
为 boundary data；相似度是相关性证据，不是真实性证据。no-hit 和 unavailable
状态保持可见，而不会让提供商的回合失败。设置、限制、CLI 标志、库用法和
审计边界参见 [Participant memory recall](../participant-memory.md)。

> **即将到来：Studio** — dashboard 正在成长为一个操作员
> **[Studio](../studio.md)**：一个一眼就能回答正在发生什么、什么有风险、
> 接下来做什么是安全的控制平面。仪表盘设计系统、`/studio` 参考、实时
> `/studio/command` shell、安全态势面板和事件日志 LiveFeed 均已交付。
> 本地优先且默认只读 — 组织级工作台计划作为独立的一层。

## 安装

```bash
python -m pip install synapse-channel       # 来自 PyPI 的发行版
python -m pip install -e ".[dev]"           # 或可编辑的开发检出
# 可选：hub 实时事件存储的页级加密（SQLCipher）
python -m pip install 'synapse-channel[sqlcipher]'
# 可选：整文件 AES-GCM 信封助手（encrypt-key profile/migrate/rekey）
python -m pip install 'synapse-channel[encryption]'
```

对于可编辑的检出，请让本地 `.venv` 与仓库声明的 dev、docs 和 benchmark
extras 保持对齐：

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

第二个检查是离线的。它验证本地 preflight 仍然覆盖预期的工具门禁、GitHub
Actions 已固定到完整的提交 SHA、Dependabot 覆盖 actions/Python/Docker，
且 PyPI 发布/下载元数据表面保持接线。

这会安装 `synapse` 命令。要把 hub 作为常驻本地服务或容器运行，参见
[部署指南](../deployment.md)（`systemd` 用户单元和 `docker compose` 均已
附带）。在 Linux 上，用
`synapse arm install --identity myproject/agent --start` 只安装一个永久的
精确身份 waiter；它使用 mailbox replay 和 `Restart=always`，不安装 hub。
不主张原生的 Windows 服务安装；请按部署指南所述使用带 systemd 的 WSL。

CLI 附带两个可选的 shell 便利：`synapse completions bash|zsh|fish` 为顶层命令、一层子命令及其长选项
输出静态补全（从已安装版本的解析器生成；升级后须重新生成），而
`synapse install-shell-hook` 添加受保护的代码块，在每个新终端中自动武装
一个 wake 监听器：

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # 自动武装 Bash、Zsh 和 Fish 终端
```

## 最初 60 秒

在干净的 Python 环境上，先验证已安装的 CLI，再把智能体接入真实仓库：

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor` 报告本地设置问题，例如身份、hub 暴露、根文件系统压力和
缺失的 waiter。全新的机器可能会警告没有 hub 或 waiter 在运行；在服务设置
之前这是预期的。`synapse demo` 启动自己的本地 hub，执行 Claude/Codex
分离 claim、冲突拒绝、handoff 和已验证 receipt 的完整流程，并在打印以下
内容时成功：

`CLAUDE` 和 `CODEX` 只是脚本化进程内 `SynapseAgent` 身份的标签；此演示
不会启动提供商 CLI 或模型轮次。
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

完成自包含验证后，`synapse quickstart-coding` 仍可作为可选工作区演示使用。
它会创建一个临时的 coding-fleet 工作区，运行与生成
的工作区相同的无碰撞编码演示，成功后删除临时工作区，并打印：

```text
success: coding fleet demo completed
```

或者把整个首次运行序列作为一条命令执行：

```bash
synapse fleet-init
```

它运行 doctor（`--fix` 修复默认的本地 hub 和 waiter），搭建持久的
`./synapse-fleet` 工作区，探测这台机器能安置哪些提供商 CLI（claude、
codex、kimi、ollama、…），运行演示冒烟测试，并打印下一步计划 — waiter
武装、每个提供商的 seat 命令、`git-init`、dashboard — 并填好工作区的
项目名。

## 最快的安全试用路径

在修改真实检出之前，先运行一条自包含路径：

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

演示会启动并停止自己的本地 hub，在一次性且已有 commit 的 Git 仓库中证明
分离的 claim 与重叠拒绝；它在 handoff 前拒绝变更，在 handoff 后允许变更，
并写入观测到的验证 receipt 和静态 dashboard。它不需要持久 hub、提供商 CLI、
Git 钩子、MCP 主机或 A2A 桥。之后用 `synapse fleet-init --fix` 准备持久的本地
workspace、hub 和 waiter，并在智能体编辑真实仓库之前运行 `synapse git-init
--name trial-agent`。可选 A2A 互操作只是
[A2A 桥指南](../a2a-conformance.md)中的后续步骤。

## 发行

这个包公开开发并且每天自用（dogfood）：一支编码智能体舰队在它上面运行自己
的协调，因此问题会在真实使用中浮现并被快速修复。所以发行频繁且大多很小 —
是修复和加固，而不是折腾。当前 `0.x` 发行不承诺跨次版本的向后兼容。wire
词汇和公开 Python API 有测试防止意外漂移，但经过评审的 `0.x` 次版本仍可
有意修改任一接口面。此类变更必须写入 changelog 和迁移说明；wire 不兼容
变更还必须提升 `WIRE_PROTOCOL_VERSION`。从 `1.0.0` 起，稳定公开 Python API
的破坏性变更需要新的包主版本。参见
[API 与 wire 稳定性](../api-stability.md)。

`1.0.0` 已规划为 SYNAPSE CHANNEL 的第一个稳定商业发行，其运营契约、打包、
支持面和商业许可条款将作为该发行的一部分写入文档。

SYNAPSE CHANNEL 正在寻求启动资金、战略伙伴和志同道合的生态共同拥有者，
一起把协调层打磨到适合生产环境的多智能体开发。参见
[商业许可](../commercial.md)，或写信至 `protoscience@anulum.li`。

如果你需要固定目标，请固定一个版本（`synapse-channel==X.Y.Z`）；要获得
最新修复，请跟随最新发行。两者都受支持。

---

这是 README 公开部分的翻译。完整参考 — Quick start、协调模型、库用法、
架构、能力清单、安全态势、已知限制、SYNAPSE CHANNEL Fleet、商业使用、引用
和许可 — 在权威的[英文 README](../../README.md#quick-start) 中继续。英文
原文始终为准；生成的区块（capability snapshot、引用）只存在于那里。

超时不代表拒绝。结果未知时退出码为 `3`；`--confirm-only` 验证完全匹配且仍有效的租约，不重复提交变更。 [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
