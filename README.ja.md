# QGIS_code

[English](README.md) | 日本語

**Antigravity (`agy`)**、**Claude Code (`claude`)**、**Codex CLI (`codex`)** に対応した **QGIS 3.44–4.x**（PyQt5 / PyQt6 両対応）向け AI コーディング支援プラグインです。

## はじめに

1. AI の CLI を 1 つ用意してログインします（`agy`、`claude`、`codex` のいずれか。各社の利用契約と料金がかかります）。
2. [Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードします。
3. QGIS の **プラグイン → プラグインの管理とインストール → ZIP からインストール** で読み込みます。
4. ツールバーの **QGIS_code** を押し、上部で AI を選んで話しかけます。

最初は、生成されたコードを毎回確認する `Ask` モードです。使う前に[安全とプライバシー](#安全とプライバシー)を読んでください。動作確認は Windows のみです。

## 主な機能

- **マルチプロバイダ CLI 対応**: セッションごとに Antigravity / Claude Code / Codex CLI を切り替え可能。モデル・推論強度（Effort）の選択や、Windows の `.cmd` / `.bat` ラッパーをバイパスして Node.js から直接起動する処理に対応しています。
- **構造化実行プロトコル**: JSON Schema（`run` / `ask` / `finish`）を強制し、生成された PyQGIS コードと説明文を明確に分離。ストリーミング中も部分的な `"message"` 抽出により生の JSON 露出を防ぎます。
- **承認・安全モード**:
  - `Plan`: 読み取り専用の調査モード（変更を含むコードは確認を要求）。
  - `Ask`: 生成されたスクリプトを実行前に毎回確認。
  - `Auto`: 読み取り専用スクリプトは自動実行し、モデルまたは AST リスク検知が変更・ファイル書込・ネットワーク通信・動的評価を検知した場合は確認を要求。
  - `Full auto`: 確認なしで全スクリプトを実行。
- **事前検査・ランタイム保護**:
  - 隠れ文字（双方向制御文字等）の検出、構文チェック、PyQGIS 特有の罠（`mapLayersByName` のレイヤ名候補提示、`QgsSpatialIndex` 引数チェック）を事前検出。
  - 標準出力・エラーからのシークレット自動マスク（`sk-...`, `AIza...`, `Bearer` トークン, URI パスワード）。
  - 変更系コード実行前の `.qgz` プロジェクト自動スナップショット（直近 5 件保持）と、チャットカード上のワンクリック **Undo**。
- **ライブ QGIS ヘルパー & Processing プロバイダ**:
  - 実行名前空間に `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`, `layer(name_or_id)`, `alg_info(alg_id)`, `summary()`, `preview_canvas()`, `preview_layout(name=None)` を事前バインド。
  - `qgis_code:project_state`（CRS・楕円体・単位・アクティブレイヤ・キャンバス範囲・レイアウト・プロバイダ安全なレイヤ情報）と `qgis_code:download_file` を登録。
- **外部からの操作**: ターミナルの Claude Code などから、開いている QGIS を操作（[使い方](#使い方)）。
- **モダンなドック UI**:
  - QGIS のパレットに応じたライト／ダークテーマ自動適応。
  - ロール別メッセージカード（`You`、AI プロバイダ、折りたたみ可能な `QGIS output` / `QGIS error`）、**Copy** / **Undo** 付きコードビューア、ドラッグ＆ドロップ・削除チップ対応の一体型コンポーザ、空状態スタータープロンプト、SQLite セッション履歴。

## 動作要件

- **QGIS**: 3.44 以降（QGIS 3.x / 4.x）
- **CLI プロバイダ**: `agy`、`claude`、`codex` のうち少なくとも 1 つがインストールされ、認証済み（または Settings で API キー設定済み）であること

## インストール

[Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードします。QGIS の **プラグイン → プラグインの管理とインストール… → ZIP からインストール** で選び、プラグインメニューかツールバーの **QGIS_code** を開きます。

## 使い方

使い方は 2 通りあります。

| 方法 | AI がいる場所 | 向いている場面 |
|---|---|---|
| A. チャットパネル | QGIS の中 | QGIS で地図を見ながら頼む |
| B. 外部から操作 | ターミナルの Claude Code など | 他のファイル作業と合わせて頼む |

### A. チャットパネル

1. ツールバーの **QGIS_code** ボタンでパネルを開きます。
2. 上部で AI（Antigravity / Claude Code / Codex）を選びます。
3. 依頼を入力して Enter を押します。例：「露頭レイヤの属性を要約して」
4. `@レイヤ名` でレイヤを指定できます。`@point` と `@area` は地図上の位置を指定します。
5. 結果を戻すには、コード欄の **Undo** を押します。

### B. 外部から操作（Windows のみ）

1. **プラグイン → QGIS_code → Allow external control** をオンにします（既定はオフ）。
2. Python のコードをクライアントに渡します。

```bash
python client/qgis_remote.py script.py            # ファイルを実行
echo "summary()" | python client/qgis_remote.py   # コードを直接渡す
python client/qgis_remote.py --preview            # 地図の画像（幅 500px）を保存してパスを表示
```

Claude Code では、次のように日本語で頼むだけで使えるよう、クライアントを呼ぶ skill を用意すると便利です。

- 「今のレイヤ一覧を見せて」
- 「露頭点の周りにダミーのポリゴンを作って」
- 「hillshade を半透明にして」

`summary()` はレイヤごとに 1 行で、種類・件数・属性・CRS・範囲を表示します。未保存の変更があると `unsaved-changes` と出ます。

| 終了コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | コードがエラーになった |
| 2 | QGIS に接続できない（起動とメニューの設定を確認） |

> [!warning]
> オンの間は、同じユーザーで動くどのプログラムも、確認なしで QGIS 内のコードを実行できます。使わないときはオフにしてください。承認モードはこの経路には適用されません。

## 安全とプライバシー

> [!warning]
> このプラグインは、AI が書いた Python を QGIS の中で実行します。コードはあなたと同じ権限を持ちます。大事なデータは、先にコピーしてください。

**AI プロバイダに送るもの**

- 入力した文章と添付ファイル
- OS・QGIS のバージョン、有効なプラグイン名、レイヤの保存フォルダ
- 実行結果（レイヤ名、ファイルのパス、表示した属性値など）
- メモリ、スキルの一覧、直前のセッションの要約

公開できないデータを扱うときは、所属先の規則と各社の利用条件を確認してください。パスワードや API キーの形をした文字列は伏せ字にしますが、すべては検出できません。

**守りの仕組みと限界**

- `Auto` と `Plan` の危険判定は、コードの形を調べるだけです。サンドボックスではなく、すり抜けがあります。確実なのは `Ask` でコードを読むことです。
- **Undo** はプロジェクト（`.qgz`）を戻します。書き換えたデータファイルや、作成・削除したファイルは戻りません。
- レイヤの属性値や Web ページに仕込まれた指示に、AI が従うことがあります。出所の分からないデータでは `Ask` を使ってください。`Full auto` は使わないでください。

**CLI ごとの違い**

| CLI | CLI 自身のツール |
|---|---|
| Antigravity | ファイル・コマンド・URL・MCP をすべて拒否して起動 |
| Claude Code | すべて無効（Web 検索をオンにすると検索と取得だけ有効） |
| Codex | 読み取り専用サンドボックスで起動。**PC 内のファイルを読めます**。`config.toml` の MCP サーバーは無効化していません |

メモリ、スキル、会話履歴は、QGIS の設定フォルダの `qgis_code/` に平文で保存されます。API キーは QGIS の認証データベースに保存します。開発者には何も送信されません。

## 設定

### レイヤ・メモリ・スキル

- **レイヤは消えません。** エージェントが作った新しいメモリ（一時）ベクタレイヤは、保存済みプロジェクトの隣の `<プロジェクト名>_ai_layers.gpkg`（未保存のプロジェクトは QGIS 設定フォルダの `qgis_code/layers/`）に自動で保存され、スタイルも保たれます。プロジェクトを一度保存して、GeoPackage を隣に置いてください。ラスタ出力はエージェントがファイルに書きます。
- **メモリ**（`qgis_code/memory.md`）は、恒久的な指定やプロジェクトの事実を覚えておく場所です。エージェントが `remember(...)` で保存し、手で編集もできます。すべてのプロバイダ・モデルで共有されるので、切り替えても引き継がれます。新しいセッションには、直前のセッションの要約も渡されます。
- **スキル**（`qgis_code/skills/<名前>.md`）は、繰り返す手順です。エージェントが `save_skill(...)` で保存し、`skill(...)` で読みます。どのプロバイダでも使えます。
- **承認**の既定は `Ask`（毎回確認）です。コンポーザで `Plan` / `Ask` / `Auto` / `Full auto` を切り替えます。

ドック上部の **Settings** ボタンから以下を設定できます：
- **General**: 全プロバイダ共通のカスタムシステム指示（例: 常に日本語で回答、GeoPackage で保存など）。パネルの表示は英語で、応答言語はここで指定します。
- **プロバイダ別タブ**:
  - **Executable**: 実行ファイルパスまたはコマンド名（`agy`, `claude`, `codex`）。
  - **Authentication**: **CLI sign-in (default)** または **API key**（`QgsApplication.authManager()` に保存）。
  - **Allow web search**: Web 検索ツールの許可（Claude Code / Codex）。

## 開発・テスト

QGIS GUI なしの Pure Python 環境で単体テストを実行できます：

```bash
python -m unittest discover -s tests -v
```

### ディレクトリ構成
- `plugin.py` — QGIS プラグインエントリポイントおよび Processing プロバイダ登録
- `core/protocol.py` — JSON Schema、システムプロンプト、NDJSON ストリームデコーダ
- `core/providers.py` — CLI 起動引数ビルダーおよび Windows `.cmd` の Node.js 直接解決
- `core/runner.py` — 非同期 `QProcess` ランナー
- `core/safety.py` — AST 事前検査、リスク分類、シークレットマスク、トレースバック補助
- `core/runtime.py` — PyQGIS `exec()` ハーネス、レイヤ／アルゴリズム補助、差分検出、`.qgz` スナップショット
- `core/processing_provider.py` — `qgis_code:project_state` と `qgis_code:download_file`
- `core/remote.py`, `client/qgis_remote.py` — 外部操作の受け口とクライアント
- `core/session.py` — 会話ステートマシンおよび SQLite 永続化（`core/store.py`）
- `ui/dock.py`, `ui/theme.py`, `ui/settings.py` — ドックウィジェット、QSS テーママネージャ、設定ダイアログ
- `icons/icon.svg` — ツールバー・プラグイン管理画面のアイコン
- `tests/test_core.py` — Pure Python 単体テスト
- `tests/test_ui_smoke.py` — ドック・設定ダイアログのオフスクリーン スモークテスト（QGIS 付属 Python で実行）

## ライセンス

MIT License。[LICENSE](LICENSE) を参照してください。
