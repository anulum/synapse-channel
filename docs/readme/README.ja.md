<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — リポジトリ概要（日本語訳。英語原文が正本です）
-->

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.es.md">Español</a> ·
  <a href="README.pt-BR.md">Português (Brasil)</a> ·
  <strong>日本語</strong> ·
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
  <strong>ミッションクリティカルなワークフローのための AI エージェント群の協調基盤。</strong><br>
  <em>宣言したファイル範囲で並列 AI エージェントを調整します。フックと Git ゲートは文書化された変更範囲だけを対象にします。</em>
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

単一リポジトリやリポジトリのエコシステムで並列に働く AI エージェントのための、
ローカルファーストな調整バスです。WebSocket ハブが **presence**、**work claims**、
**チャット**、**タスク状態**、**resource offers** を共有します。エージェントは
プロジェクトを越えて通信し、プランを共有します。ハブは、別の所有者が保持する
宣言済み範囲と競合する claim を拒否します。プロバイダーフックと Git ゲートは、
それぞれ文書化された変更範囲だけを対象にします。

Python 3.11 以降と `websockets` が必要です。
ハブが presence、leases、履歴を管理し、バスはすべてローカルで実行できます。
任意で使用するモデルワーカーは、ローカル Ollama を含む設定済みの OpenAI 互換
エンドポイントを使用します。オフライン用の決定論的なルールベースの
フォールバックもあります。

同梱の `synapse mcp` サーバーは send、durable inbox、status、claim、release、
handoff、task を MCP ツールとして、board、agents、resources を読み取り専用
MCP リソースとして公開します。相互運用性はホストのバージョン、トランスポート、
設定に依存します。正確な対応範囲は[統合カタログ](../integration-catalog.md)を
参照してください。A2A HTTP インターフェースの部分的な検証範囲は別途記載されています。
アダプターは宣言済みの任意 extras（`pip install 'synapse-channel[mcp]'`）を
使用します。[MCP ガイド](../mcp.md)と、別途検証された
[認証付き HTTP プロファイル](../mcp-http.md)を参照してください。

```bash
python -m pip install synapse-channel && synapse demo
```

`synapse demo --recovery` を実行すると、実際のローカル hub が約 40 秒で次を示します。重なるファイル claim と所有者以外による handoff は拒否され、変更途中でクラッシュしたエージェントの lease は期限切れまで保持され、2 番目のエージェントが新しい epoch で取得し、再起動した旧所有者の release は拒否され、結果検証は書きかけのファイルを検出し、完成した変更は自身のテストで検証されます。モデルは呼び出されず、実行は `recovery-demo.json` を書き出します。

<p align="center">
  <a href="https://pypi.org/project/synapse-channel/"><strong>Python パッケージを入手</strong></a>
  &nbsp;·&nbsp;
  <a href="../../README.md#first-60-seconds">最初の 60 秒を実行</a>
  &nbsp;·&nbsp;
  <a href="../quickstart.md">クイックスタートを読む</a>
</p>

## 調整する。観測する。統制する。

Synapse の日々の約束は、3 つの明示的なループです。

- **調整する** — エージェントが衝突する前に：`synapse git-init`、
  `synapse git-claim`、`synapse git-claim-check --staged`、`synapse task`、
  `syn ack` が、作業スコープ・依存関係・証跡を、サイドチャネルのメモではなく
  共有状態に変えます。
- **観測する** — 永続状態からフリートを：`synapse who`、`synapse state`、
  `synapse dashboard`、`synapse event-query`、および観測されたピアの行が、
  誰が在席し、何が claim され、何が変わり、どのピアハブの事実が advisory に
  すぎないのかを示します。
- **統制する** — リスクのある操作を証跡付きで：policy チェック、承認、
  release receipts、Merkle roots、ACL サーフェス、フェデレーション、
  暗号鍵コマンドが、オペレーターの判断を監査可能にします。ガバナンスの
  サーフェスは既定では報告のみを行い、何が merge・release・クロスハブ操作を
  ブロックするかはオペレーターが決めます。
- **永続ログを保存時に保護する** — ハブのライブイベントストア向けの
  オプションの **SQLCipher** ページ暗号化（さらにリレーログ、A2A 状態、
  カーソル、アーカイブ向けのファイル全体 AES-GCM エンベロープ）。
  [SQLCipher live event store](../../README.md#sqlcipher-live-event-store-at-rest)
  を参照してください。

## 機能ウォール

以下のビジュアルセルはラベル付きのキャプチャ用プレースホルダーであり、
欠けている画像ではありません。デモキャプチャの工程の後に短いプロダクト録画へ
置き換わります。リンクされたコマンドとドキュメントは、今日出荷済みの挙動を
記述しています。

| 出荷済みの調整サーフェス | ラベル付きビジュアルスロット |
|---|---|
| **編集の前に claim。** [`synapse git-init`](../../README.md#git-native-claims) が claim 対応の Git フックをインストールし、`synapse git-claim` が正確な worktree・ブランチ・パスのスコープを記録するため、重複する claim はファイルが分岐する前に拒否できます。 | **ビジュアルプレースホルダー — claim gutter：** 競合する編集が拒否される間、1 人の所有者が可視化されます。 |
| **claim されていないネイティブなファイル編集をブロック。** [プロバイダーのファイル編集 claim フック](../claim-guard-hooks.md)は、Claude Code `Edit\|Write`、Codex `apply_patch`、Gemini CLI `replace\|write_file`、Kimi `Edit\|Write` を単一のライブ claim 判定エンジンに適合させます。 | **ビジュアルプレースホルダー — 編集拒否：** claim のないプロバイダー編集は、ネイティブのファイルツールが動く前に停止します。 |
| **プランを共有。** `synapse task` と [`synapse board`](../coordination-model.md) は、タスク状態・依存関係・準備完了の作業を、エージェントごとの別々のメモではなくハブ上に保ちます。 | **ビジュアルプレースホルダー — ボード：** ブロックされたタスクは、依存先が完了すると準備完了になります。 |
| **所有権の空白なしに作業を引き継ぐ。** [アトミックな handoff](../coordination-model.md#4-hand-off-and-recover) は、保持中のタスク・スコープ・状態・チェックポイントを、release-and-reclaim の窓なしにオンラインの受け手へ移します。 | **ビジュアルプレースホルダー — handoff：** 所有権とチェックポイントが 2 つの seat の間を一緒に移動します。 |
| **dark seat を暴く。** 所有者の正確な waiter が 30 秒間連続で不在になると、ハブは影響を受ける claims や割り当て済み作業について [`dark_seat_alert`](../protocol.md) を 1 回発行し、permanent-arm の対処法も含めます。作業を自動的に解放したり再割り当てしたりはしません。 | **ビジュアルプレースホルダー — dark seat アラート：** 欠けている waiter と正確な再アームコマンドが、影響を受ける作業の隣に表示されます。 |
| **1 つのコックピットからフリートを読む。** [`synapse dashboard`](../studio.md) は、ローカルの司令センター、正確な状態のタスク列、claims、競合、セキュリティ態勢、オプションの永続イベントフィードを提供します。読み取り専用の Studio プロジェクションはハブに新しい権限を一切追加しません。 | **ビジュアルプレースホルダー — コックピット：** ライブの claims、タスク状態、リスク、直近のイベントが 1 つのオペレータービューを共有します。 |
| **既存のエージェントプロトコルをエッジで接続。** [`synapse mcp`](../mcp.md) は調整ツールと読み取り専用 resources を stdio 上で公開し、[A2A ブリッジ](../a2a-conformance.md)はローカルの Agent Card と HTTP+JSON サーフェスを公開しつつ、部分検証という境界を明示し続けます。 | **ビジュアルプレースホルダー — MCP と A2A：** 既存のエージェントがどちらのアダプター経由でも同じハブに到達します。 |

## ひと目でわかる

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

claim は宣言された作業単位を file scope 付きでリースします。ハブは、
別の所有者が保持する範囲と競合する宣言済みの範囲を拒否します。
プロバイダーのフックとステージ済み Git 変更の検査が権限を強制するのは、
文書化された対象操作だけです。すべてのファイル書き込みや外部への作用を
隔離するものではありません。プラン、handoff、チェックポイント、
ストール監視が調整を支援します。journal を設定した場合、再起動は検証済みの
保持された記録から未失効の leases を復元します。失効、保持期間、
整合性の問題による隔離は、復元できる範囲を制限します。

## コアとオプションのレイヤー

SYNAPSE CHANNEL は 1 つのインストール可能なパッケージとして出荷されますが、
無駄のないバスを明快に保つため、公開サーフェスは段階化されています。

| レイヤー | タクソノミーの tier | そこに属するもの |
|---|---|---|
| ローカル調整コア | `stable` | ハブ、send/wait/listen/arm、claims、tasks、locks、status、board、init、そして日常の調整に使うフリートのブートストラップコマンド。 |
| エッジアダプター | `adapter` | MCP、A2A、git フック、tmux/プロバイダーのブリッジ、シェルフック、インジェスト、既存ツールをバスに接続する worker seats。 |
| オペレーター分析 | `analysis` | 診断、表示、レポートを中心とするコマンド群。明示的な操作モードは状態や設定を変更し、記録を保存またはエクスポートできます。各コマンドの作用と権限を確認してください。tier は読み取り専用を保証しません。 |
| ガバナンスと完全性 | `governance` | policy チェック、承認、ACL/ロールのサーフェス、フェデレーション、Merkle roots、release receipts、再現、コンパクション、encrypt-key / SQLCipher の鍵操作。 |
| ラボサーフェス | `experimental` | ベンチマーキング、participant fabric、route-task、sandbox、workflow、TTL advice、memory recall、auto-action、resource bidding。 |

正式なマップは [`synapse_channel.surface_taxonomy`](../../src/synapse_channel/surface_taxonomy.py)
で、生成されたオペレータービューは [Public surface and stability](../public-surface.md)
です。アダプターとラボサーフェスは同じパッケージからインストールして使えますが、
単一依存のローカルコアを変えることはありません。

### オプションの Participant memory recall

`participant ask`、`participant exchange`、`participant convene` は、
REMANENTIA の軽量 HTTP API からの、範囲を限った読み取り専用 recall で
自分の seat を包めます。`--memory-url` がなければ recall は無効で、メモリ
プロセスが暗黙に起動されることはありません。トークンは
`--memory-token-file` 経由でのみ受け付けられ、呼び出されたスニペットは
data-only のフェンス内で `TurnRequest.context` に入り、オペレーターの
プロンプトは変更されないままです。

```bash
synapse participant ask claude "review this design" \
  --memory-url http://127.0.0.1:8001 \
  --memory-token-file /run/secrets/remanentia
```

現在の HTTP 結果は REMANENTIA の honesty 軸を含まないため、呼び出された
ヒットはすべて boundary data として表示されます。類似度は関連性の証拠で
あって、真実の証拠ではありません。ヒットなし・利用不可の状態は、プロバイダー
のターンを失敗させることなく可視のままです。セットアップ、制限、CLI フラグ、
ライブラリでの利用、監査境界については
[Participant memory recall](../participant-memory.md) を参照してください。

> **近日公開：Studio** — ダッシュボードはオペレーター向けの
> **[Studio](../studio.md)** へ成長しつつあります。何が起きているか、何が
> リスクにあるか、次に何をしても安全かに、ひと目で答える制御プレーンです。
> 計器盤デザインシステム、`/studio` リファレンス、ライブの
> `/studio/command` シェル、セキュリティ態勢パネル、イベントログの LiveFeed
> は出荷済みです。ローカルファーストかつ既定で読み取り専用 — 組織レベルの
> ワークベンチは別レイヤーとして計画されています。

## インストール

```bash
python -m pip install synapse-channel       # PyPI のリリース
python -m pip install -e ".[dev]"           # または編集可能な dev チェックアウト
# オプション：ライブなハブのイベントストアのページ暗号化（SQLCipher）
python -m pip install 'synapse-channel[sqlcipher]'
# オプション：ファイル全体の AES-GCM エンベロープヘルパー（encrypt-key profile/migrate/rekey）
python -m pip install 'synapse-channel[encryption]'
```

編集可能なチェックアウトでは、ローカルの `.venv` をリポジトリが宣言する
dev・docs・benchmark のエクストラと揃えておいてください。

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

2 つ目のチェックはオフラインです。ローカルの preflight が期待されるツール
ゲートを依然カバーしていること、GitHub Actions が完全なコミット SHA に
ピン留めされていること、Dependabot が actions/Python/Docker をカバーして
いること、PyPI の公開/ダウンロードメタデータのサーフェスが配線されたままで
あることを検証します。

これで `synapse` コマンドがインストールされます。ハブを常時稼働のローカル
サービスやコンテナとして動かす方法は[デプロイメントガイド](../deployment.md)
を参照してください（`systemd` のユーザーユニットと `docker compose` の両方が
同梱されています）。Linux では、
`synapse arm install --identity myproject/agent --start` で恒久的な
exact-identity waiter だけをインストールできます。これは mailbox replay と
`Restart=always` を使い、ハブはインストールしません。ネイティブな Windows
サービスのセットアップは主張していません。デプロイメントガイドに記載の
とおり、systemd 付きの WSL を使ってください。

CLI には 2 つのオプションのシェル便利機能が付属します。`synapse completions
bash|zsh|fish` はトップレベルのコマンド、1 階層のサブコマンドとその長いオプションの静的補完を出力し（ライブなパーサー
からインストール済みバージョンに合わせて生成され、更新後は再生成が必要です）、`synapse install-shell-hook` は
新しいターミナルごとに wake リスナーを自動アームするガード付きブロックを
追加します。

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse
synapse install-shell-hook          # Bash・Zsh・Fish ターミナルを自動アーム
```

## 最初の 60 秒

クリーンな Python 環境で、エージェントを実際のリポジトリに配線する前に、
インストール済みの CLI を検証してください。

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

`synapse doctor` は、アイデンティティ、ハブの露出、ルートファイルシステムの
逼迫、waiter の不在といったローカルセットアップの問題を報告します。真新しい
マシンでは、ハブや waiter が動いていないと警告されるかもしれませんが、
サービスセットアップ前ならそれは想定どおりです。`synapse demo` は自前の
ローカルハブを起動し、Claude/Codex の個別 claim、競合拒否、handoff、
検証済み receipt までを実行し、次を出力すれば成功です。

`CLAUDE` と `CODEX` は、スクリプト化された同一プロセス内の
`SynapseAgent` 識別子です。このデモはプロバイダー CLI やモデルターンを起動しません。
<!-- demo-provider-boundary: scripted-in-process-no-provider-cli-no-model-turn -->

```text
success: coordination demo completed
```

自己完結型の検証後も、`synapse quickstart-coding` は任意のワークスペースデモ
として利用できます。一時的な coding-fleet ワークスペースを作り、
生成されたワークスペースが使うのと同じ無衝突コーディングデモを実行し、成功
後に一時ワークスペースを削除して、次を出力します。

```text
success: coding fleet demo completed
```

あるいは、最初の一連の手順全体を 1 コマンドで実行します。

```bash
synapse fleet-init
```

これは doctor を実行し（`--fix` で既定のローカルハブと waiter を修復）、
永続的な `./synapse-fleet` ワークスペースを組み立て、このマシンがどの
プロバイダー CLI を座らせられるかを調べ（claude、codex、kimi、ollama、…）、
デモのスモークを実行し、次のステップのプラン — waiter のアーム、
プロバイダーごとの seat コマンド、`git-init`、ダッシュボード — を
ワークスペースのプロジェクト名を埋めた形で出力します。

## 最速の安全なトライアルパス

実際のチェックアウトを変更する前に、自己完結した単一の経路を実行します。

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

デモは専用のローカルハブを起動して終了し、commit 済みの使い捨て Git
リポジトリで個別 claim と重複拒否を証明します。handoff 前の変更を拒否し、
handoff 後には許可し、観測した検証 receipt と静的ダッシュボードを書き出し
ます。永続ハブ、プロバイダー CLI、Git フック、MCP ホスト、A2A ブリッジは
不要です。その後 `synapse fleet-init --fix` で永続ローカル workspace、hub、
waiter を準備し、実リポジトリを agent が編集する前に `synapse git-init
--name trial-agent` を実行します。任意の A2A 相互運用は
[A2A ブリッジガイド](../a2a-conformance.md) の後続手順です。

## リリース

このパッケージはオープンに開発され、毎日ドッグフーディングされています。
コーディングエージェントのフリートが自らの調整をこの上で走らせているため、
問題は実利用の中で表面化し、素早く修正されます。だからリリースは頻繁で、
ほとんどが小さいもの — チャーンではなく修正と強化です。現在の `0.x`
リリースでは、マイナーリリースをまたぐ後方互換性を保証しません。ワイヤ語彙と
公開 Python API は意図しないドリフトを防ぐテストで保護されていますが、
レビュー済みの `0.x` マイナーリリースで意図的に変更される場合があります。
その場合は changelog と移行ノートを更新し、ワイヤ非互換なら
`WIRE_PROTOCOL_VERSION` を上げます。`1.0.0` 以降、安定版の公開 Python API
に破壊的変更を加えるにはパッケージのメジャーリリースが必要です。
[API とワイヤの安定性](../api-stability.md)を参照してください。

`1.0.0` は SYNAPSE CHANNEL の最初の安定商用リリースとして計画されており、
運用契約、パッケージング、サポートサーフェス、商用ライセンス条件がその
リリースの一部として文書化されます。

SYNAPSE CHANNEL は、本番のマルチエージェント開発のための調整レイヤーを
成熟させる手助けをしたい、スタートアップ資金、戦略的パートナー、志を同じく
するエコシステムの共同オーナーを求めています。
[商用ライセンス](../commercial.md)を参照するか、`protoscience@anulum.li`
までご連絡ください。

固定のターゲットが必要なら、バージョンをピン留めしてください
（`synapse-channel==X.Y.Z`）。最新の修正が欲しいなら、最新リリースを追って
ください。どちらもサポートされています。

---

これは README の公開部分の翻訳です。完全なリファレンス — Quick start、
調整モデル、ライブラリとしての利用、アーキテクチャ、能力インベントリ、
セキュリティ態勢、既知の制限、SYNAPSE CHANNEL Fleet、商用利用、引用、
ライセンス — は正本の[英語 README](../../README.md#quick-start) に続きます。
英語原文が常に正であり、生成ブロック（capability snapshot、引用）はそこに
しか存在しません。

タイムアウトは拒否を意味しません。不明な結果の終了コードは `3` です。`--confirm-only` は変更を再送せず、正確な有効リースを確認します。 [Claim recovery](../git-claims.md#claim-outcomes-and-recovery).
