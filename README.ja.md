# QGIS_code

[English](README.md) | 日本語

**Claude Code** などのターミナルツールから、起動中の QGIS で PyQGIS を実行するためのプラグインです。ローカルの名前付きパイプを使います。QGIS 3.44–4.x（PyQt5 / PyQt6）対応。動作確認は Windows のみ。

> [!warning]
> **Allow external control** がオンの間は、あなたの権限で動く任意のプログラムが、確認なしに QGIS で Python を実行できます。既定はオフです。使わないときはオフにし、大事なデータは先にコピーしてください。

## インストール

必要なもの: QGIS 3.44 以降、クライアント用の Python 3.9 以降。構成は、プラグイン（必須）、コマンドラインクライアント、エージェント用スキルの3つです。

### 1. プラグイン

1. [Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードします。
2. QGIS の **プラグイン → プラグインの管理とインストール → ZIP からインストール** で zip を選び、**プラグインをインストール** を押します。
3. **インストール済み** タブで **QGIS_code** を有効にします。
4. **プラグイン → QGIS_code → Allow external control** をオンにします（警告が出ます。オンになると、ステータスバーに `QGIS_code: ON (pid N)` と出ます）。

更新するときは、新しい zip を上書きインストールし、**QGIS を再起動**します。

### 2. コマンドラインクライアント

クライアントは標準ライブラリだけの1ファイルです。次のどちらかで使います。

- **インストールしない:** プラグインのフォルダにある `client/qgis_remote.py` を直接実行します。
  - Windows: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\qgis_code\client\qgis_remote.py`
  - Linux: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/qgis_code/client/qgis_remote.py`
  - macOS: `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/qgis_code/client/qgis_remote.py`
- **コマンドとして使う:** `pipx install git+https://github.com/petrologyF/qgis_code` の後、`python client/qgis_remote.py` の代わりに `qgis-remote` を使います。

QGIS を起動した状態で、接続を確認します。

```bash
qgis-remote --list        # 起動中の QGIS を1行ずつ表示（pid、プロジェクト、パイプ）
echo "print(1)" | qgis-remote -
```

### 3. エージェント用スキル（Claude Code など）

スキル `qgis-live` は、AI エージェントにクライアントの安全な使い方を教えます。コマンド、終了コード、補助関数の名前、「保存や削除の前に確認する」などの規則です。

```bash
qgis-remote --install-skill                       # ~/.claude/skills/qgis-live にコピー
qgis-remote --install-skill /path/to/skills       # 別のエージェントのスキルフォルダへ
qgis-remote --install-skill --force               # 導入済みのものを上書き（更新時）
```

`pipx` を使わない場合は、同じオプションを `python client/qgis_remote.py` に付けます。導入後はエージェントを再起動してください。あとは「開いている QGIS のレイヤを一覧して、プレビュー画像を作って」のように普通の言葉で頼めば、エージェントがスキルを自分で見つけます。スキルの元ファイルは `skills/qgis-live/` にあります。

## 使い方

1. QGIS でプロジェクトを開き、**Allow external control** をオンにします。
2. クライアントでコードを送ります。

```bash
qgis-remote script.py              # ファイルを実行
echo "summary()" | qgis-remote -   # 標準入力のコードを実行
qgis-remote --preview              # 地図画像を保存し、パスとサイズを表示
qgis-remote --list                 # 起動中の QGIS を一覧
```

Windows PowerShell では、ヒアストリングをパイプで渡します。`@'` の改行、コード、改行、`'@ | qgis-remote -` の形です（閉じの `'@` は行頭に置きます）。長いコードは、ファイルに書いて `script.py` として渡してください。

実行のたびに名前空間は新しくなり、`print` したものだけが返ります。典型的な流れ:

```python
summary(compact=True)                       # レイヤ、レイアウト、警告
layer("rivers").featureCount()              # 名前かIDでレイヤを取得
style_categorized(layer("geology"), "unit") # フィールドで色分け
save_project_safe()                         # 保存（iface.actionSaveProject は使わない）
```

プレビューと長い処理:

| 目的 | コマンド |
|---|---|
| 地図キャンバスの画像 | `qgis-remote --preview --preview-width 800 --preview-out map.png` |
| レイヤや範囲にズーム | `--preview-layer NAME`、`--preview-extent X0,Y0,X1,Y1` |
| 印刷レイアウトの画像 | `--preview-layout NAME` |
| 長い Processing | コード内で `run_async("native:buffer", {...})`、その後 `qgis-remote --wait TASK_ID` |
| 失敗した実行を戻す | `--auto-restore`、または **プラグイン → QGIS_code → Restore last snapshot** |
| 生の応答を JSON で | `--json` |

その他: `--timeout S`、`--pid`、`--project TEXT`。詳細は `qgis-remote --help`。

| 終了コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | コードがエラー |
| 2 | QGIS に接続できない（起動中か、**Allow external control** がオンか） |
| 3 | タイムアウト |
| 4 | QGIS が複数あり、選択が必要（`--project`、`--pid`、`QGIS_REMOTE_PID`） |

QGIS のウィンドウごとに、専用のパイプ `qgis_code_remote_<pid>` で待ち受けます。

実行コードで使える名前: `iface`、`project`、`canvas`、`active_layer`、`processing`、`layer()`、`summary()`、`layout_info()`、`preview_canvas()`、`preview_layout()`、`run_async()` / `task_status()`、`save_project_safe()`、`repoint_layer()`、`reload_layers()`、`style_categorized()`、`style_graduated()`、`export_layout()`。補助関数は QGIS の画面なしでも使えます（`core/standalone.py`）。

Processing アルゴリズム: `qgis_code:project_state`、`validate_layer`、`prepare_metric_layer`、`download_file`。

### トラブルシューティング

| 症状 | 対処 |
|---|---|
| 終了コード 2 | QGIS を起動し、**Allow external control** をオンにして、`--list` で確認 |
| 終了コード 4 | 複数のウィンドウが開いている。`--project NAME` か `--pid N` を付ける |
| 「古いコードで動いている」警告 | プラグイン更新後に QGIS を再起動 |
| コードが拒否される | **Safe mode** がオン（メニュー）。ユーザーにオフにしてもらう |
| 120 秒で止まる | `run_async` を使うか、**Execution timeout…** を変更 |

## 連携できるプラグイン

[GeolRouteMapper](https://github.com/petrologyF/geol_route_mapper) は、DEM から調査用ベースマップと地質境界を作ります。スクリプト用 API があり、QGIS_code 経由でエージェントから操作できます。

1. 2つのプラグインを入れ、**Allow external control** を ON にします。
2. `qgis-remote --list` で接続を確認します。
3. GeolRouteMapper のスキル（リポジトリの `skills/geol-route-mapper/`）を、エージェントのスキルフォルダへ置きます。

## 安全性

- パイプは現在のユーザーだけに限定され、ネットワークポートは開きません。
- 危険な実行の前に、プロジェクトを `.qgz` のスナップショットとして一時フォルダに保存します。**Restore last snapshot** で戻るのはプロジェクトだけで、編集・削除したデータファイルは戻りません。
- 実行前にコードを検査します（構文、不可視 Unicode、よくある PyQGIS の誤り）。パスワードや API キーは出力でマスクしますが、すべては検出できません。
- **Safe mode**（既定はオフ）は、OS・サブプロセス・ネットワーク・ファイルを使うコードを拒否します。
- 実行は既定で 120 秒で止まります（**Execution timeout…**）。長い処理は `run_async` を使います。
- 新しいメモリ上のベクターレイヤは `<プロジェクト名>_ai_layers.gpkg` に保存します。一時ラスターは保存しません。
- メモリとスキルのメモは、QGIS 設定フォルダの `qgis_code/` にある平文ファイルです。開発者へ送信されるものはありません。

## 開発

QGIS 付属の Python でテストを実行します。

```bash
python -m unittest discover -s tests -v
```

`plugin.py`（メニュー、ステータスバー）、`core/`（サーバー、実行、安全性、タスク、補助関数）、`client/qgis_remote.py`（クライアント）、`skills/qgis-live/`（エージェント用スキル）、`scripts/build_zip.py`（リリース zip）。

MIT License。[LICENSE](LICENSE) を参照。

## 0.2.0 からの変更（0.3.0）

- **破壊的変更:** QGIS 内のチャットドックと内蔵エージェントの実行機能を削除しました。外部制御専用です。メニューは Allow external control、Safe mode、Restore last snapshot、Execution timeout です。
- **破壊的変更:** ウィンドウごとにパイプ `qgis_code_remote_<pid>` を使います。複数起動で指定がないと、クライアントは何も実行せず終了コード 4 を返します。旧版は共有名 `qgis_code_remote` でした。
- クライアント: `--list`、`--pid`、`--project`、`--wait`、`--json`、`--auto-restore`、`--preview-layer`、`--preview-extent`、`--preview-layout`、`--preview-out`、`--install-skill`、古いコードの警告。
- 新しい補助関数: `layout_info`、`reload_layers`、`repoint_layer`、`save_project_safe`、`style_categorized`、`style_graduated`、`export_layout`、`task_status`、`restore_snapshot`、`utm_epsg`。`summary()` はレイアウトを一覧し、失われたレイヤ参照を警告します。
- 安全性: Safe mode、実行タイムアウトの設定、セキュリティ検査とプロジェクト変更の検査の分離、スナップショットを一時フォルダに保存。
- 修正: 保存時のテーブル重複、`projectSaved` の接続解除漏れ、`run_async` の一時ラスター警告、ジオメトリ準備がキャンセルで止まらない問題、別名によるファイルアクセス検査の回避。
- 配布: エージェント用スキルの同梱、`pyproject.toml`（`qgis-remote` コマンド）、再現可能なリリース zip、リリースのワークフロー。
