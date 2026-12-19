# QGIS_code

[English](README.md) | 日本語

**QGIS 3.44–4.x**（PyQt5 / PyQt6 両対応）向けの外部 PyQGIS 操作ブリッジプラグインです。ターミナルの **Claude Code** などから、ローカルの名前付きパイプ経由で起動中の QGIS セッションを操作できます。

## はじめに

1. [Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードします。
2. QGIS の **プラグイン → プラグインの管理とインストール → ZIP からインストール** で読み込みます。
3. **プラグイン → QGIS_code → Allow external control** をオンにします（既定はオフ）。
4. ターミナルから `client/qgis_remote.py` で Python コードを送ります。

使う前に[安全とプライバシー](#安全とプライバシー)を読んでください。動作確認は Windows のみです。

## 主な機能

- **外部からの操作（`client/qgis_remote.py` → `core/remote.py`）**: 現在のユーザーに制限されたローカルソケット／名前付きパイプ経由で、開いている QGIS をターミナルの Claude Code などから操作できます。
- **ステータス表示 & スナップショット復元**: ステータスバーに `QGIS_code: ON` / `OFF` を表示し、**プラグイン → QGIS_code → Restore last snapshot** で直近の自動 `.qgz` スナップショットから復元できます。
- **事前検査・ランタイム保護**:
  - 隠れ文字（双方向制御文字等）の検出、構文チェック、PyQGIS 特有の罠（`mapLayersByName` のレイヤ名候補提示、`QgsSpatialIndex` 引数チェック）を事前検出。
  - 標準出力・エラーからのシークレット自動マスク（`sk-...`, `AIza...`, `Bearer` トークン, URI パスワード）。
  - 危険なコード実行前の `.qgz` プロジェクト自動スナップショット。
  - 新規メモリ（一時）ベクタレイヤを `<プロジェクト名>_ai_layers.gpkg`（未保存プロジェクトは `qgis_code/layers/`）へ自動保存。
- **ライブ QGIS ヘルパー & Processing プロバイダ**:
  - 実行名前空間に `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`, `layer(name_or_id)`, `plugin(name)`, `alg_info(alg_id)`, `summary()`, `preview_canvas()`, `preview_layout(name=None)`, `run_async(alg_id, params)` を事前バインド。
  - `qgis_code:project_state`、`qgis_code:download_file`、`qgis_code:validate_layer`、`qgis_code:prepare_metric_layer` を登録。

## 動作要件

- **QGIS**: 3.44 以降（QGIS 3.x / 4.x）。
- **OS**: 動作確認は Windows のみ。

## インストール

[Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードし、QGIS の **プラグイン → プラグインの管理とインストール… → ZIP からインストール** で読み込みます。

### コマンドラインクライアント

スタンドアロンの `qgis-remote` CLI と同梱スキルをインストールできます：

```bash
pipx install git+https://github.com/petrologyF/qgis_code
qgis-remote --help
qgis-remote --install-skill
```

通信には Windows では名前付きパイプ（`\\.\pipe\qgis_code_remote`）、macOS / Linux では Unix ドメインソケット（`$TMPDIR/qgis_code_remote` または `/tmp/qgis_code_remote`）を使用します。

## 使い方（Windows のみ）

1. **プラグイン → QGIS_code → Allow external control** をオンにします（既定はオフ）。
2. Python のコードをクライアントに渡します。

```bash
python client/qgis_remote.py script.py            # ファイルを実行
echo "summary()" | python client/qgis_remote.py   # コードを直接渡す
python client/qgis_remote.py --preview            # 地図の画像（幅 500px）を保存してパスを表示
```

`summary()` はレイヤごとに 1 行で、種類・件数・属性・CRS・範囲を表示します。未保存の変更があると `unsaved-changes` と出ます。

| 終了コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | コードがエラーになった |
| 2 | QGIS に接続できない（起動とメニューの設定を確認） |
| 3 | 応答待ちでタイムアウト |
| 4 | 複数の QGIS ウィンドウが起動中（`--list`、`--project`、`--pid`、または `QGIS_REMOTE_PID` で指定） |

> [!warning]
> オンの間は、同じユーザーで動くどのプログラムも、確認なしで QGIS 内のコードを実行できます。使わないときはオフにしてください。

## 安全とプライバシー

> [!warning]
> このプラグインは、ローカルプロセスから送られた Python を QGIS の中で実行します。コードはあなたと同じ権限を持ちます。大事なデータは、先にコピーしてください。

- ローカルソケット／名前付きパイプは現在のユーザーに制限されており（`UserAccessOption`）、ネットワークポートは開きません。
- **Restore last snapshot** はプロジェクト（`.qgz`）を戻します。書き換えたデータファイルや、作成・削除したファイルは戻りません。
- パスワードや API キーの形をした文字列は出力時に伏せ字にしますが、すべては検出できません。
- メモリ（`qgis_code/memory.md`）やスキル（`qgis_code/skills/<名前>.md`）は、QGIS 設定フォルダの `qgis_code/` に平文で保存されます。開発者には何も送信されません。

## 開発・テスト

QGIS GUI なしの Pure Python 環境で単体テストを実行できます：

```bash
python -m unittest discover -s tests -v
```

### ディレクトリ構成
- `plugin.py` — QGIS プラグインエントリポイント、メニュー操作、ステータス表示、Processing プロバイダ登録
- `core/safety.py` — AST 事前検査、リスク分類、シークレットマスク、トレースバック補助
- `core/runtime.py` — PyQGIS `exec()` ハーネス、レイヤ／アルゴリズム補助、差分検出、`.qgz` スナップショット
- `core/processing_provider.py` — `qgis_code:project_state`, `qgis_code:download_file`, `qgis_code:validate_layer`, `qgis_code:prepare_metric_layer`
- `core/remote.py`, `client/qgis_remote.py` — 外部操作の受け口とクライアント
- `core/knowledge.py`, `core/geoutil.py`, `core/tasks.py`, `core/timeout.py` — 共有メモリ・スキル、ジオメトリ／CRS 補助、非同期タスク管理、実行タイムアウト
- `icons/icon.svg` — プラグイン管理画面のアイコン
- `tests/` — 単体テストおよびオフスクリーン QGIS テスト

## ライセンス

MIT License。[LICENSE](LICENSE) を参照してください。
