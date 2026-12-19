# QGIS_code

English | [日本語](README.ja.md)

Lets a terminal tool such as **Claude Code** run PyQGIS inside your open QGIS window, over a local named pipe. QGIS 3.44–4.x (PyQt5 / PyQt6). Tested on Windows only.

> [!warning]
> While **Allow external control** is on, any program running as your user can execute Python in QGIS without asking. It is off by default; turn it off when unused. Copy important data first.

## Install

1. Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases).
2. QGIS: **Plugins → Manage and Install Plugins → Install from ZIP**.
3. **Plugins → QGIS_code → Allow external control**.

Optional command-line client and agent skill (standard library only):

```bash
pipx install git+https://github.com/petrologyF/qgis_code
qgis-remote --install-skill
```

After updating the plugin files, restart QGIS; the client warns if the running code is older than the files.

## Use

```bash
python client/qgis_remote.py script.py            # run a file
echo "summary()" | python client/qgis_remote.py -  # run code from stdin
python client/qgis_remote.py --preview             # save a map image, print path and size
python client/qgis_remote.py --list                # list running QGIS windows
```

Main options: `--preview-layer NAME`, `--preview-extent X0,Y0,X1,Y1`, `--preview-layout NAME`, `--preview-out PATH`, `--wait TASK_ID`, `--json`, `--auto-restore`, `--pid`, `--project`, `--timeout`. See `qgis-remote --help`.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | The code raised an error |
| 2 | QGIS unreachable (running? menu item on?) |
| 3 | Timed out |
| 4 | Several QGIS windows; choose with `--project`, `--pid` or `QGIS_REMOTE_PID` |

Each QGIS window listens on its own pipe, `qgis_code_remote_<pid>`.

Names available in the code you run: `iface`, `project`, `canvas`, `active_layer`, `processing`, `layer()`, `summary()`, `layout_info()`, `preview_canvas()`, `preview_layout()`, `run_async()` / `task_status()`, `save_project_safe()`, `repoint_layer()`, `reload_layers()`, `style_categorized()`, `style_graduated()`, `export_layout()`. The helpers also work without a QGIS window: see `core/standalone.py`.

Processing algorithms: `qgis_code:project_state`, `validate_layer`, `prepare_metric_layer`, `download_file`.

## Safety

- The pipe is restricted to the current user; no network port is opened.
- Before risky runs the project is saved as a `.qgz` snapshot in the temporary folder. **Restore last snapshot** restores the project only, not edited or deleted data files.
- Code is checked before it runs (syntax, hidden Unicode, common PyQGIS mistakes). Passwords and API keys are masked in output, but not every one is detected.
- **Safe mode** (off by default) refuses code that uses the OS, subprocesses, the network or files.
- Runs stop after 120 s by default (**Execution timeout…**); use `run_async` for long jobs.
- New in-memory vector layers are saved to `<project>_ai_layers.gpkg`. Temporary rasters are not saved.
- Memory and skill notes are plain files under `qgis_code/` in the QGIS settings folder. Nothing is sent to the developer.

## Develop

Tests run with QGIS's own Python:

```bash
python -m unittest discover -s tests -v
```

`plugin.py` (menu, status bar), `core/` (server, runtime, safety, tasks, helpers), `client/qgis_remote.py` (client), `skills/qgis-live/` (agent skill), `scripts/build_zip.py` (release zip).

MIT License. See [LICENSE](LICENSE).

## Changes from 0.2.0 (0.3.0)

- **Breaking:** the in-QGIS chat dock and the built-in agent runners were removed. QGIS_code is now external control only; its menu has Allow external control, Safe mode, Restore last snapshot and Execution timeout.
- **Breaking:** each window uses the pipe `qgis_code_remote_<pid>`. With several windows and no choice, the client runs nothing and exits with code 4. Older plugins used the shared name `qgis_code_remote`.
- Client: `--list`, `--pid`, `--project`, `--wait`, `--json`, `--auto-restore`, `--preview-layer`, `--preview-extent`, `--preview-layout`, `--preview-out`, `--install-skill`; stale-code warning.
- New helpers: `layout_info`, `reload_layers`, `repoint_layer`, `save_project_safe`, `style_categorized`, `style_graduated`, `export_layout`, `task_status`, `restore_snapshot`, `utm_epsg`; `summary()` lists layouts and warns about layers they lose.
- Safety: Safe mode, execution timeout setting, separate security and project-change checks, snapshots kept in the temporary folder.
- Fixes: duplicate tables when saving, `projectSaved` not disconnected, temporary-raster warning for `run_async`, geometry preparation not stopping on cancel, file-access checks bypassed by aliases.
- Packaging: bundled agent skill, `pyproject.toml` (`qgis-remote` command), reproducible release zip, release workflow.
