# QGIS_code

English | [日本語](README.ja.md)

External PyQGIS control bridge for **QGIS 3.44–4.x** (PyQt5 / PyQt6 compatible), allowing **Claude Code** or other terminal tools to inspect and drive a live QGIS session over a local named pipe.

## Quick start

1. Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases).
2. In QGIS, open **Plugins → Manage and Install Plugins → Install from ZIP**.
3. Turn on **Plugins → QGIS_code → Allow external control** (off by default).
4. Send Python code from a terminal using `client/qgis_remote.py`.

Read [Security and privacy](#security-and-privacy) first. Tested on Windows only.

## Features

- **External control (`client/qgis_remote.py` → `core/remote.py`)**: Drive the open QGIS window from Claude Code or another terminal tool over a user-restricted local socket / named pipe.
- **Status indicator & snapshot undo**: Status bar indicator (`QGIS_code: ON` / `OFF`) and **Plugins → QGIS_code → Restore last snapshot** to restore the most recent automatic `.qgz` snapshot.
- **Pre-flight & runtime safety**:
  - Hidden/bidi Unicode check, syntax check, and common PyQGIS trap detection (`mapLayersByName` typo hints, `QgsSpatialIndex` list check).
  - Secret scrubbing (`sk-...`, `AIza...`, `Bearer` tokens, URI passwords) on captured stdout/errors.
  - Automatic `.qgz` project snapshots before risky runs.
  - Auto-persistence of new in-memory vector layers to `<project name>_ai_layers.gpkg` (or `qgis_code/layers/` for unsaved projects).
- **Live QGIS helpers & Processing provider**:
  - Execution namespace pre-binds `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`, `layer(name_or_id)`, `plugin(name)`, `alg_info(alg_id)`, `summary()`, `preview_canvas()`, `preview_layout(name=None)`, and `run_async(alg_id, params)`.
  - Registers `qgis_code:project_state`, `qgis_code:download_file`, `qgis_code:validate_layer`, and `qgis_code:prepare_metric_layer`.

## Requirements

- **QGIS**: 3.44 or later (QGIS 3.x / 4.x).
- **OS**: Tested on Windows only.

## Installation

Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases), then in QGIS open **Plugins → Manage and Install Plugins… → Install from ZIP** and pick the file.

### Command-line client

Install the standalone `qgis-remote` CLI and bundled skill:

```bash
pipx install git+https://github.com/petrologyF/qgis_code
qgis-remote --help
qgis-remote --install-skill
```

Transport uses a named pipe (`\\.\pipe\qgis_code_remote`) on Windows and a Unix domain socket (`$TMPDIR/qgis_code_remote` or `/tmp/qgis_code_remote`) on macOS/Linux.

## Usage (Windows only)

1. Turn on **Plugins → QGIS_code → Allow external control** (off by default).
2. Pass Python code to the client.

```bash
python client/qgis_remote.py script.py            # run a file
echo "summary()" | python client/qgis_remote.py   # pass code directly
python client/qgis_remote.py --preview            # save a 500 px map image and print its path
```

`summary()` prints one line per layer with its type, feature count, fields, CRS and extent, and flags `unsaved-changes`.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | The code raised an error |
| 2 | QGIS could not be reached (check that it is running and the menu item is on) |
| 3 | Timed out waiting for a reply |
| 4 | Multiple QGIS windows are running (use `--list`, `--project`, `--pid`, or `QGIS_REMOTE_PID`) |

> [!warning]
> While this is on, any program running as your user can execute code inside QGIS without asking. Turn it off when you are not using it.

## Security and privacy

> [!warning]
> This plugin runs Python sent by local processes inside QGIS, with your own permissions. Copy important data first.

- The named pipe / local socket is restricted to the current user (`UserAccessOption`); no network port is opened.
- **Restore last snapshot** restores the project (`.qgz`). It does not restore edited data files or created and deleted files.
- Strings that look like passwords or API keys are masked in captured output, but not all of them are detected.
- Memory (`qgis_code/memory.md`) and skills (`qgis_code/skills/<name>.md`) are stored as plain files under `qgis_code/` in the QGIS settings folder. Nothing is sent to the developer.

## Development & Testing

Pure-Python unit tests run without a live QGIS GUI:

```bash
python -m unittest discover -s tests -v
```

### Project structure
- `plugin.py` — QGIS plugin entry point, menu actions, status indicator, and Processing provider registration
- `core/safety.py` — AST pre-flight checks, risk classifier, secret scrubber, traceback hints
- `core/runtime.py` — PyQGIS `exec()` harness, layer/algorithm helpers, diffing, `.qgz` snapshots
- `core/processing_provider.py` — `qgis_code:project_state`, `qgis_code:download_file`, `qgis_code:validate_layer`, `qgis_code:prepare_metric_layer`
- `core/remote.py`, `client/qgis_remote.py` — External control server and client
- `core/knowledge.py`, `core/geoutil.py`, `core/tasks.py`, `core/timeout.py` — Shared memory/skills, geometry/CRS helpers, async task tracking, execution timeout
- `icons/icon.svg` — Plugin-manager icon
- `tests/` — Unit and offscreen QGIS tests

## License

MIT License. See [LICENSE](LICENSE).
