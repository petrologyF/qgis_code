# QGIS_code

[English](README.md) | 日本語

**Claude Code** などのターミナルツールから、起動中の QGIS で PyQGIS を実行するためのプラグインです。ローカルの名前付きパイプを使います。QGIS 3.44–4.x（PyQt5 / PyQt6）対応。動作確認は Windows のみ。

> [!warning]
> **Allow external control** がオンの間は、あなたの権限で動く任意のプログラムが、確認なしに QGIS で Python を実行できます。既定はオフです。使わないときはオフにし、大事なデータは先にコピーしてください。

## インストール

1. [Releases](https://github.com/petrologyF/qgis_code/releases) から `qgis_code.zip` をダウンロードします。
2. QGIS の **プラグイン → プラグインの管理とインストール → ZIP からインストール** で読み込みます。
3. **プラグイン → QGIS_code → Allow external control** をオンにします。

任意: コマンドラインクライアントとエージェント用スキル（標準ライブラリのみ）。

```bash
pipx install git+https://github.com/petrologyF/qgis_code
qgis-remote --install-skill
```

プラグインのファイルを更新したら QGIS を再起動してください。実行中のコードがファイルより古いと、クライアントが警告します。

## 使い方

```bash
python client/qgis_remote.py script.py            # ファイルを実行
echo "summary()" | python client/qgis_remote.py -  # 標準入力のコードを実行
python client/qgis_remote.py --preview             # 地図画像を保存し、パスとサイズを表示
python client/qgis_remote.py --list                # 起動中の QGIS を一覧
```

主なオプション: `--preview-layer NAME`、`--preview-extent X0,Y0,X1,Y1`、`--preview-layout NAME`、`--preview-out PATH`、`--wait TASK_ID`、`--json`、`--auto-restore`、`--pid`、`--project`、`--timeout`。詳細は `qgis-remote --help`。

| 終了コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | コードがエラー |
| 2 | QGIS に接続できない（起動中か、メニューがオンか） |
| 3 | タイムアウト |
| 4 | QGIS が複数あり、選択が必要（`--project`、`--pid`、`QGIS_REMOTE_PID`） |

QGIS のウィンドウごとに、専用のパイプ `qgis_code_remote_<pid>` で待ち受けます。

実行コードで使える名前: `iface`、`project`、`canvas`、`active_layer`、`processing`、`layer()`、`summary()`、`layout_info()`、`preview_canvas()`、`preview_layout()`、`run_async()` / `task_status()`、`save_project_safe()`、`repoint_layer()`、`reload_layers()`、`style_categorized()`、`style_graduated()`、`export_layout()`。補助関数は QGIS の画面なしでも使えます（`core/standalone.py`）。

Processing アルゴリズム: `qgis_code:project_state`、`validate_layer`、`prepare_metric_layer`、`download_file`。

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
