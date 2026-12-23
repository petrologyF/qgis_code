# QGIS_code

English | [日本語](README.ja.md)

Lets a terminal tool such as **Claude Code** run PyQGIS inside your open QGIS window, over a local named pipe. QGIS 3.44–4.x (PyQt5 / PyQt6). Tested on Windows only.

> [!warning]
> While **Allow external control** is on, any program running as your user can execute Python in QGIS without asking. It is off by default; turn it off when unused. Copy important data first.

## Install

You need QGIS 3.44 or later and Python 3.9 or later (for the client). Three parts: the plugin (required), the command-line client, and the agent skill.

### 1. Plugin

1. Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases).
2. In QGIS: **Plugins → Manage and Install Plugins → Install from ZIP**, pick the file, **Install Plugin**.
3. Enable **QGIS_code** in the **Installed** tab.
4. Turn on **Plugins → QGIS_code → Allow external control** (a warning appears; the status bar then shows `QGIS_code: ON (pid N)`).

To update, install the new zip over the old one and **restart QGIS**.

### 2. Command-line client

The client is a single standard-library file. Use either way:

- **Without installing:** run `client/qgis_remote.py` from the plugin folder.
  - Windows: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\qgis_code\client\qgis_remote.py`
  - Linux: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/qgis_code/client/qgis_remote.py`
  - macOS: `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/qgis_code/client/qgis_remote.py`
- **As a command:** `pipx install git+https://github.com/petrologyF/qgis_code`, then use `qgis-remote` in place of `python client/qgis_remote.py`.

Check the connection with QGIS running:

```bash
qgis-remote --list        # one line per running QGIS window (pid, project, pipe)
echo "print(1)" | qgis-remote -
```

### 3. Agent skill (Claude Code and similar)

The skill `qgis-live` tells an AI agent how to use the client safely: the commands, exit codes, helper names, and rules such as asking before saving or deleting.

```bash
qgis-remote --install-skill                       # copies it to ~/.claude/skills/qgis-live
qgis-remote --install-skill /path/to/skills       # another agent's skills folder
qgis-remote --install-skill --force               # overwrite an installed copy (after updating)
```

Without `pipx`, run the same options with `python client/qgis_remote.py`. Restart the agent afterwards. Then ask in plain words, for example "list the layers in my open QGIS and make a preview image"; the agent finds the skill by itself. The skill source is in `skills/qgis-live/`.

## Use

1. Open your project in QGIS and turn on **Allow external control**.
2. Send code with the client:

```bash
qgis-remote script.py              # run a file
echo "summary()" | qgis-remote -   # run code from standard input
qgis-remote --preview              # save a map image, print its path and size
qgis-remote --list                 # list running QGIS windows
```

On Windows PowerShell, pipe a here-string: `@'` newline code newline `'@ | qgis-remote -` (the closing `'@` at the start of its line). For long code, write a file and pass it as `script.py`.

Each run starts with a fresh namespace; only what you `print` comes back. Typical session:

```python
summary(compact=True)                       # layers, layouts, warnings
layer("rivers").featureCount()              # find a layer by name or id
style_categorized(layer("geology"), "unit") # style by a field
save_project_safe()                         # save (never iface.actionSaveProject)
```

Previews and long jobs:

| Goal | Command |
|---|---|
| Image of the map canvas | `qgis-remote --preview --preview-width 800 --preview-out map.png` |
| Zoom to a layer or extent | `--preview-layer NAME`, `--preview-extent X0,Y0,X1,Y1` |
| Image of a print layout | `--preview-layout NAME` |
| Long Processing job | in code: `run_async("native:buffer", {...})`, then `qgis-remote --wait TASK_ID` |
| Undo a failed run | `--auto-restore`, or **Plugins → QGIS_code → Restore last snapshot** |
| Raw reply as JSON | `--json` |

More options: `--timeout S`, `--pid`, `--project TEXT`. See `qgis-remote --help`.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | The code raised an error |
| 2 | QGIS unreachable: is it running, and is **Allow external control** on? |
| 3 | Timed out |
| 4 | Several QGIS windows: pick one with `--project`, `--pid` or `QGIS_REMOTE_PID` |

Each QGIS window listens on its own pipe, `qgis_code_remote_<pid>`.

Names available in the code you run: `iface`, `project`, `canvas`, `active_layer`, `processing`, `layer()`, `summary()`, `layout_info()`, `preview_canvas()`, `preview_layout()`, `run_async()` / `task_status()`, `save_project_safe()`, `repoint_layer()`, `reload_layers()`, `style_categorized()`, `style_graduated()`, `export_layout()`. The helpers also work without a QGIS window: see `core/standalone.py`.

Processing algorithms: `qgis_code:project_state`, `validate_layer`, `prepare_metric_layer`, `download_file`.

### Troubleshooting

| Symptom | Fix |
|---|---|
| Exit code 2 | Start QGIS, turn on **Allow external control**, check `--list` |
| Exit code 4 | Several windows are open: add `--project NAME` or `--pid N` |
| "running older code" warning | Restart QGIS after updating the plugin |
| Code is refused | **Safe mode** is on (menu); ask the user to turn it off |
| A run stops after 120 s | Use `run_async`, or change **Execution timeout…** |

## Plugins that work with it

[GeolRouteMapper](https://github.com/petrologyF/geol_route_mapper) builds survey basemaps and geological boundaries from a DEM, and has a scripting API an agent can drive through QGIS_code.

1. Install both plugins and turn on **Allow external control**.
2. Check the connection with `qgis-remote --list`.
3. Copy the GeolRouteMapper skill (`skills/geol-route-mapper/` in its repository) into your agent's skills folder.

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
