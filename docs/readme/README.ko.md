<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — 저장소 개요 (한국어 번역본이며, 영어 원문이 정본입니다)
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a> ·
  <a href="README.ja.md">日本語</a> ·
  <strong>한국어</strong> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.sk.md">Slovenčina</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/anulum/synapse-channel/main/docs/assets/synapse_channel_header.png" width="1280" alt="SYNAPSE CHANNEL — mission-critical coordination for AI agent fleets">
</p>

> This repository is a public mirror of ANULUM's canonical source; development history predating publication is held privately.

<p align="center">
  <strong>미션 크리티컬 워크플로를 위한 AI 에이전트 플릿 조정 계층.</strong><br>
  <em>선언한 파일 범위로 병렬 AI 에이전트를 조율하세요. 훅과 Git 게이트는 문서에 명시된 변경 범위만 다룹니다.</em>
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

한 저장소 또는 저장소 생태계에서 병렬로 일하는 AI 에이전트를 위한 로컬 우선
코디네이션 버스입니다. WebSocket 허브가 **presence**, **work claims**, **채팅**,
**작업 상태**, **resource offers**를 공유합니다. 에이전트는 프로젝트를 넘나들며
통신하고 플랜을 공유합니다. 허브는 다른 소유자가 보유한 선언된 범위와 충돌하는
claim을 거부합니다. 프로바이더 훅과 Git 게이트는 각각 문서에 명시된 변경만 다룹니다.

기본 설치에는 Python 3.11 이상과 `websockets`가 필요합니다.
허브가 presence, leases, 기록을 관리하며 버스는 전부 로컬에서 실행할 수 있습니다.
선택적 모델 워커는 로컬 Ollama를 포함한 설정된 OpenAI 호환 엔드포인트를 사용하며,
오프라인용 결정론적 규칙 기반 폴백도 제공합니다.

번들된 `synapse mcp` 서버는 send, durable inbox, status, claim, release,
handoff, task를 MCP 도구로 제공하고 board, agents, resources를 읽기 전용 MCP
리소스로 제공합니다. 상호 운용성은 호스트 버전, 전송 방식, 설정에 따라 달라집니다.
정확한 지원 범위는 [통합 목록](../integration-catalog.md)을 참조하세요.
A2A HTTP 인터페이스의 부분 검증 범위는 별도로 문서화되어 있습니다.
어댑터는 선언된 선택적 extras(`pip install 'synapse-channel[mcp]'`)를 사용합니다.
[MCP 가이드](../mcp.md)와 별도로 검증된
[인증 HTTP 프로필](../mcp-http.md)을 참조하세요.

```bash
python -m pip install synapse-channel && synapse demo
```

`synapse demo --recovery`를 실행하면 실제 로컬 허브가 약 40초 동안 다음을 보여 줍니다. 겹치는 파일 claim과 소유자가 아닌 handoff는 거부되고, 변경 도중 중단된 에이전트의 lease는 만료될 때까지 유지되며, 두 번째 에이전트가 새 epoch로 가져가고, 다시 시작한 이전 소유자의 release는 거부되며, 결과 검증은 절반만 쓰인 파일을 잡아내고, 완성된 변경은 자체 테스트로 검증됩니다. 모델은 호출되지 않으며 실행 결과는 `recovery-demo.json`에 기록됩니다.

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>Python 패키지 받기</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">첫 60초 실행하기</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">퀵스타트 읽기</a>
</p>

## 조율하고. 관찰하고. 통제한다.

Synapse의 일상적 약속은 세 가지 명시적인 루프입니다.

- **조율** — 에이전트들이 충돌하기 전에: `synapse git-init`,
  `synapse git-claim`, `synapse git-claim-check --staged`, `synapse task`,
  `syn ack`가 작업 범위, 의존 관계, 증거를 사이드 채널 메모가 아닌 공유
  상태로 바꿉니다.
- **관찰** — 지속 상태로부터 플릿을: `synapse who`, `synapse state`,
  `synapse dashboard`, `synapse event-query`, 그리고 관찰된 피어 행이 누가
  접속해 있고, 무엇이 claim되었고, 무엇이 바뀌었고, 어떤 피어 허브의 사실이
  advisory에 불과한지 보여 줍니다.
- **통제** — 위험한 행동을 증거와 함께: policy 검사, 승인, release receipts,
  Merkle roots, ACL 표면, 페더레이션, 암호화 키 명령이 운영자의 결정을 감사
  가능하게 만듭니다. 거버넌스 표면은 기본적으로 보고만 하며, 무엇이 merge,
  release, 크로스 허브 행동을 막을지는 운영자가 결정합니다.
- **저장 시 지속 로그 보호** — 허브의 라이브 이벤트 스토어를 위한 선택적
  **SQLCipher** 페이지 암호화(그리고 릴레이 로그, A2A 상태, 커서, 아카이브를
  위한 파일 전체 AES-GCM 봉투). 자세한 내용은
  [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest)를
  참고하세요.

## 기능 월

아래 비주얼 셀은 라벨이 붙은 캡처 자리 표시자이지, 누락된 이미지가 아닙니다.
데모 캡처 작업 후 짧은 제품 녹화가 이를 대체할 예정이며, 링크된 명령과
문서는 오늘 출하된 동작을 설명합니다.

| 출하된 코디네이션 표면 | 라벨이 붙은 비주얼 슬롯 |
|---|---|
| **편집 전에 claim.** [`synapse git-init`](../../README.md#git-native-claims)이 claim 인식 Git 훅을 설치하고, `synapse git-claim`이 정확한 worktree, 브랜치, 경로 범위를 기록하므로, 겹치는 claim은 파일이 갈라지기 전에 거절될 수 있습니다. | **비주얼 자리 표시자 — claim gutter:** 경쟁하는 편집이 거절되는 동안 한 명의 소유자가 표시됩니다. |
| **claim 없는 네이티브 파일 편집 차단.** [프로바이더 파일 편집 claim 훅](../claim-guard-hooks.md)은 Claude Code `Edit\|Write`, Codex `apply_patch`, Gemini CLI `replace\|write_file`, Kimi `Edit\|Write`를 하나의 라이브 claim 결정 엔진에 적응시킵니다. | **비주얼 자리 표시자 — 편집 거부:** claim 없는 프로바이더 편집이 네이티브 파일 도구가 실행되기 전에 멈춥니다. |
| **플랜 공유.** `synapse task`와 [`synapse board`](../coordination-model.md)는 작업 상태, 의존 관계, 준비된 작업을 에이전트별 메모가 아닌 허브 위에 유지합니다. | **비주얼 자리 표시자 — 보드:** 막혀 있던 작업이 의존 작업이 완료되면 준비 상태가 됩니다. |
| **소유권 공백 없이 작업 인계.** [원자적 handoff](../coordination-model.md#4-hand-off-and-recover)는 보유 중인 작업, 범위, 상태, 체크포인트를 release-and-reclaim 창 없이 온라인 수신자에게 옮깁니다. | **비주얼 자리 표시자 — handoff:** 소유권과 체크포인트가 두 seat 사이를 함께 이동합니다. |
| **dark seat 드러내기.** 소유자의 정확한 waiter가 30초 연속 부재하면, 허브는 영향을 받는 claims나 할당된 작업에 대해 permanent-arm 해결책을 포함한 [`dark_seat_alert`](../protocol.md)를 한 번 발행합니다. 작업을 자동으로 해제하거나 재할당하지는 않습니다. | **비주얼 자리 표시자 — dark seat 경보:** 누락된 waiter와 정확한 재무장 명령이 영향을 받는 작업 옆에 나타납니다. |
| **하나의 콕핏에서 플릿 읽기.** [`synapse dashboard`](../studio.md)는 로컬 커맨드 센터, 정확한 상태의 작업 열, claims, 충돌, 보안 태세, 그리고 선택적인 지속 이벤트 피드를 제공합니다. 읽기 전용 Studio 프로젝션은 허브에 어떤 새로운 권한도 더하지 않습니다. | **비주얼 자리 표시자 — 콕핏:** 라이브 claims, 작업 상태, 리스크, 최근 이벤트가 하나의 운영자 뷰를 공유합니다. |
| **기존 에이전트 프로토콜을 엣지에서 연결.** [`synapse mcp`](../mcp.md)는 코디네이션 도구와 읽기 전용 resources를 stdio로 노출하고, [A2A 브리지](../a2a-conformance.md)는 부분 검증이라는 경계를 명시적으로 유지하면서 로컬 Agent Card와 HTTP+JSON 표면을 노출합니다. | **비주얼 자리 표시자 — MCP와 A2A:** 기존 에이전트가 어느 어댑터로든 같은 허브에 도달합니다. |

## 한눈에 보기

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

claim은 선언된 작업 단위를 file scope와 함께 리스합니다. 허브는 다른
소유자가 보유한 범위와 충돌하는 선언된 범위를 거부합니다. 공급자 훅과
스테이징된 Git 변경 검사는 문서화된 작업에만 권한을 적용하며, 모든 파일
쓰기나 외부 효과를 격리하지는 않습니다. 플랜, handoff, 체크포인트와 정체
감독자는 작업 조정을 돕습니다. journal이 설정된 경우 재시작은 검증되고
보존된 기록에서 만료되지 않은 leases를 복원합니다. 만료, 보존 기간 및
무결성 격리는 복원 가능한 범위를 제한합니다.

## 코어와 선택적 레이어

SYNAPSE CHANNEL은 설치 가능한 하나의 패키지로 출하되지만, 날렵한 버스를
명료하게 유지하기 위해 공개 표면은 단계화되어 있습니다.

| 레이어 | 택소노미 tier | 거기에 속하는 것 |
|---|---|---|
| 로컬 코디네이션 코어 | `stable` | 허브, send/wait/listen/arm, claims, tasks, locks, status, board, init, 그리고 일상적 코디네이션에 쓰이는 플릿 부트스트랩 명령들. |
| 엣지 어댑터 | `adapter` | MCP, A2A, git 훅, tmux/프로바이더 브리지, 셸 훅, 인제스천, 기존 도구를 버스에 연결하는 worker seats. |
| 운영자 분석 | `analysis` | 진단, 조회와 보고 중심의 명령 그룹입니다. 명시적 제어 모드는 상태나 설정을 변경하고 기록을 저장하거나 데이터를 내보낼 수 있습니다. 각 명령의 효과와 권한을 확인하세요. tier는 읽기 전용을 보장하지 않습니다. |
| 거버넌스와 무결성 | `governance` | policy 검사, 승인, ACL/역할 표면, 페더레이션, Merkle roots, release receipts, 재현, 컴팩션, encrypt-key / SQLCipher 키 작업. |
| 랩 표면 | `experimental` | 벤치마킹, participant fabric, route-task, sandbox, workflow, TTL advice, memory recall, auto-action, resource bidding. |

권위 있는 지도는 [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)이고,
생성된 운영자 뷰는 [Public surface and stability](../public-surface.md)입니다.
어댑터와 랩 표면은 같은 패키지에서 설치해 사용할 수 있지만, 단일 의존성
로컬 코어를 바꾸지는 않습니다.

### 선택적 Participant memory recall

`participant ask`, `participant exchange`, `participant convene`은
REMANENTIA의 경량 HTTP API로부터의 한정된 읽기 전용 recall로 자기 seat를
감쌀 수 있습니다. `--memory-url`이 없으면 recall은 비활성화되며, 어떤 메모리
프로세스도 암묵적으로 시작되지 않습니다. 토큰은 `--memory-token-file`로만
받아들여지고, 호출된 스니펫은 data-only 울타리 안에서
`TurnRequest.context`로 들어가며 운영자 프롬프트는 그대로 유지됩니다.

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

현재 HTTP 결과에는 REMANENTIA의 honesty 축이 빠져 있으므로, 호출된 모든
히트는 boundary data로 표시됩니다. 유사도는 관련성의 증거이지 진실의 증거가
아닙니다. no-hit과 unavailable 상태는 프로바이더 턴을 실패시키지 않으면서
계속 보입니다. 설정, 한계, CLI 플래그, 라이브러리 사용, 감사 경계는
[Participant memory recall](../participant-memory.md)을 참고하세요.

> **곧 출시: Studio** — 대시보드는 운영자용 **[Studio](../studio.md)**로
> 성장하는 중입니다. 무슨 일이 일어나고 있는지, 무엇이 위험한지, 다음에
> 무엇을 해도 안전한지 한눈에 답하는 컨트롤 플레인입니다. 계기판 디자인
> 시스템, `/studio` 레퍼런스, 라이브 `/studio/command` 셸, 보안 태세 패널,
> 이벤트 로그 LiveFeed가 출하되었습니다. 로컬 우선이며 기본은 읽기 전용 —
> 조직 수준 워크벤치는 별도 레이어로 계획되어 있습니다.

## 설치

```bash
python -m pip install synapse-channel       # PyPI의 릴리스
python -m pip install -e ".[dev]"           # 또는 편집 가능한 dev 체크아웃
# 선택: 라이브 허브 이벤트 스토어 페이지 암호화 (SQLCipher)
python -m pip install 'synapse-channel[sqlcipher]'
# 선택: 파일 전체 AES-GCM 봉투 헬퍼 (encrypt-key profile/migrate/rekey)
python -m pip install 'synapse-channel[encryption]'
```

편집 가능한 체크아웃에서는 로컬 `.venv`를 저장소가 선언한 dev, docs,
benchmark extras와 맞춰 두세요.

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

두 번째 검사는 오프라인입니다. 로컬 preflight가 기대되는 도구 게이트를
여전히 커버하는지, GitHub Actions가 전체 커밋 SHA에 고정되어 있는지,
Dependabot이 actions/Python/Docker를 커버하는지, PyPI 게시/다운로드
메타데이터 표면이 연결된 상태인지 검증합니다.

이것으로 `synapse` 명령이 설치됩니다. 허브를 상시 가동 로컬 서비스나
컨테이너로 돌리는 방법은 [배포 가이드](../deployment.md)를 참고하세요
(`systemd` 사용자 유닛과 `docker compose`가 모두 포함되어 있습니다).
Linux에서는
`synapse arm install --identity myproject/agent --start`로 영구적인
exact-identity waiter만 설치할 수 있습니다. 이는 mailbox replay와
`Restart=always`를 사용하며 허브는 설치하지 않습니다. 네이티브 Windows
서비스 설정은 주장하지 않습니다. 배포 가이드에 문서화된 대로 systemd가 있는
WSL을 사용하세요.

CLI에는 두 가지 선택적 셸 편의 기능이 딸려 있습니다. `synapse completions
bash|zsh|fish`는 최상위 명령, 한 단계의 하위 명령과 긴 옵션의 정적 완성을 출력하고(라이브 파서에서
설치된 버전에 맞춰 생성하며 업데이트 후에는 다시 생성해야 합니다), `synapse install-shell-hook`은 새
터미널마다 wake 리스너를 자동 무장하는 보호된 블록을 추가합니다.

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # Bash, Zsh, Fish 터미널 자동 무장
```

## 첫 60초

깨끗한 Python 환경에서, 에이전트를 실제 저장소에 연결하기 전에 설치된
CLI를 검증하세요.

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor`는 아이덴티티, 허브 노출, 루트 파일시스템 압박, waiter 부재
같은 로컬 설정 문제를 보고합니다. 완전히 새 머신은 허브나 waiter가 돌고
있지 않다고 경고할 수 있는데, 서비스 설정 전이라면 그게 정상입니다.
`synapse demo`는 자체 로컬 허브를 시작해 Claude/Codex의 분리된 claim,
충돌 거부, handoff, 검증된 receipt 흐름을 구동하고, 다음을 출력하면
성공입니다.

`CLAUDE`와 `CODEX`는 스크립트로 실행되는 인프로세스 `SynapseAgent`
식별자일 뿐입니다. 이 데모는 프로바이더 CLI나 모델 턴을 시작하지 않습니다.
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

자체 완결형 증명 후에도 `synapse quickstart-coding`은 선택적인 워크스페이스
데모로 사용할 수 있습니다. 임시 coding-fleet 워크스페이스를 만들고,
생성된 워크스페이스가 쓰는 것과 같은 무충돌 코딩 데모를 실행한 뒤, 성공
후 임시 워크스페이스를 제거하고 다음을 출력합니다.

```text
success: coding fleet demo completed
```

또는 첫 실행 시퀀스 전체를 하나의 명령으로 실행하세요.

```bash
synapse fleet-init
```

이는 doctor를 실행하고(`--fix`로 기본 로컬 허브와 waiter를 복구), 지속적인
`./synapse-fleet` 워크스페이스를 골격화하고, 이 머신이 어떤 프로바이더
CLI를 앉힐 수 있는지 탐지하고(claude, codex, kimi, ollama, …), 데모
스모크를 실행한 뒤, 워크스페이스의 프로젝트 이름이 채워진 다음 단계 플랜 —
waiter 무장, 프로바이더별 seat 명령, `git-init`, 대시보드 — 을 출력합니다.

## 가장 빠른 안전 시험 경로

실제 체크아웃을 변경하기 전에 하나의 자체 완결형 경로를 실행하세요.

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

데모는 자체 로컬 허브를 시작하고 종료하며, commit된 일회용 Git 저장소에서
분리된 claim과 중복 거부를 증명합니다. handoff 전의 변경은 거부하고 handoff
후에는 허용하며, 관측된 검증 receipt와 정적 대시보드를 기록합니다. 영구 허브,
프로바이더 CLI, Git 훅, MCP 호스트, A2A 브리지는 필요하지 않습니다. 그다음
`synapse fleet-init --fix`로 영구 로컬 workspace, hub, waiter를 준비하고,
에이전트가 실제 저장소를 편집하기 전에 `synapse git-init --name trial-agent`를
실행하세요. 선택적 A2A 상호운용은 [A2A 브리지 가이드](../a2a-conformance.md)의 후속
단계입니다.

## 릴리스

이 패키지는 공개적으로 개발되고 매일 도그푸딩됩니다. 코딩 에이전트 플릿이
그 위에서 자기 자신의 코디네이션을 돌리므로, 문제는 실사용에서 드러나고
빠르게 고쳐집니다. 따라서 릴리스는 잦고 대부분 작습니다 — 휘젓기가 아니라
수정과 강화입니다. 현재 `0.x` 릴리스는 마이너 릴리스 간 하위 호환성을
보장하지 않습니다. 와이어 어휘와 공개 Python API는 의도치 않은 드리프트를
막는 테스트로 보호되지만, 검토된 `0.x` 마이너 릴리스에서 의도적으로 바뀔 수
있습니다. 이런 변경은 체인지로그와 마이그레이션 노트에 기록하며, 와이어
비호환 변경은 `WIRE_PROTOCOL_VERSION`을 올립니다. `1.0.0`부터 안정 공개
Python API의 파괴적 변경에는 새로운 패키지 메이저 릴리스가 필요합니다.
[API 및 와이어 안정성](../api-stability.md)을 참고하세요.

`1.0.0`은 SYNAPSE CHANNEL의 첫 안정 상용 릴리스로 계획되어 있으며, 운영
계약, 패키징, 지원 표면, 상용 라이선스 조건이 그 릴리스의 일부로
문서화됩니다.

SYNAPSE CHANNEL은 프로덕션 멀티 에이전트 개발을 위한 코디네이션 레이어를
성숙시키는 데 힘을 보태고 싶은 스타트업 자금, 전략적 파트너, 뜻을 같이하는
생태계 공동 소유자를 찾고 있습니다. [상용 라이선스](../commercial.md)를
참고하거나 `protoscience@anulum.li`로 연락 주세요.

고정된 대상이 필요하면 버전을 고정하세요(`synapse-channel==X.Y.Z`). 최신
수정을 원하면 최신 릴리스를 따라가세요. 둘 다 지원됩니다.

---

이것은 README 공개 부분의 번역입니다. 전체 레퍼런스 — Quick start,
코디네이션 모델, 라이브러리 사용, 아키텍처, 능력 인벤토리, 보안 태세, 알려진
한계, SYNAPSE CHANNEL Fleet, 상용 이용, 인용, 라이선스 — 는 정본인
[영어 README](../../README.md#quick-start)에서 이어집니다. 영어 원문이 항상
기준이며, 생성 블록(capability snapshot, 인용)은 그곳에만 존재합니다.

시간 초과는 거부를 의미하지 않습니다. 알 수 없는 결과의 종료 코드는 `3`입니다. `--confirm-only`는 변경을 재전송하지 않고 정확한 유효 임대를 확인합니다. [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
