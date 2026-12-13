# QGIS_code

English | [日本語](README.ja.md)

AI coding assistant plugin for **QGIS 3.44–4.x** (PyQt5 / PyQt6 compatible) supporting **Antigravity (`agy`)**, **Claude Code (`claude`)**, and **Codex CLI (`codex`)**.

## Quick start

1. Install one AI CLI and sign in (`agy`, `claude`, or `codex`; the vendor's terms and charges apply).
2. Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases).
3. In QGIS, open **Plugins → Manage and Install Plugins → Install from ZIP**.
4. Click **QGIS_code** in the toolbar, pick the AI at the top, and type a request.

The plugin starts in `Ask` mode, so you confirm every script. Read [Security and privacy](#security-and-privacy) first. Tested on Windows only.

## Features

- **Multi-provider CLI support**: Switch between Antigravity, Claude Code, and Codex CLI per session, with model & reasoning effort selection and Windows `.cmd`/`.bat` direct Node.js shim resolution.
- **Structured execution protocol**: Enforces a JSON Schema (`run` / `ask` / `finish`) with streaming partial message extraction so generated PyQGIS code is cleanly separated from explanations.
- **Approval & safety modes**:
  - `Plan`: Read-only inspection; mutating code requires confirmation.
  - `Ask`: Confirm every generated script before execution.
  - `Auto`: Executes read-only scripts automatically; prompts when model or AST risk detection flags mutations, file writes, network imports, or dynamic evaluation.
  - `Full auto`: Executes all generated scripts without prompting.
- **Pre-flight & runtime safety**:
  - Hidden/bidi Unicode check, syntax check, and common PyQGIS trap detection (`mapLayersByName` typo hints, `QgsSpatialIndex` list check).
  - Secret scrubbing (`sk-...`, `AIza...`, `Bearer` tokens, URI passwords) on captured stdout/errors.
  - Automatic `.qgz` project snapshots (retaining the latest 5) before mutating runs, with one-click **Undo** in the chat card.
- **Live QGIS helpers & Processing provider**:
  - Execution namespace pre-binds `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`, `layer(name_or_id)`, `alg_info(alg_id)`, `summary()`, `preview_canvas()`, `preview_layout(name=None)`, and `run_async(alg_id, params)` (background `QgsTask` for slow Processing jobs; the result is reported back once all jobs finish).
  - Registers `qgis_code:project_state` (CRS, ellipsoid, units, active layer, canvas extent, layouts, and provider-guarded layer metadata) and `qgis_code:download_file`.
- **External control**: Drive the open QGIS window from Claude Code or another terminal tool ([Usage](#usage)).
- **Modern dock UI**:
  - Automatic light/dark theme adaptation from the active QGIS palette.
  - Role-styled message cards (`You`, AI provider, collapsible `QGIS output` / `QGIS error`), monospace code viewer with **Copy** / **Undo**, integrated composer with drag-and-drop & removable attachment chips, empty-state starter prompts, and SQLite session history.

## Requirements

- **QGIS**: 3.44 or later (QGIS 3.x / 4.x).
- **CLI provider**: At least one of `agy`, `claude`, or `codex` installed and authenticated (or configured with an API key in Settings).

## Installation

Download `qgis_code.zip` from [Releases](https://github.com/petrologyF/qgis_code/releases), then in QGIS open **Plugins → Manage and Install Plugins… → Install from ZIP** and pick the file. Open **QGIS_code** from the Plugins menu or toolbar.

## Usage

There are two ways to use the plugin.

| Way | Where the AI runs | Good for |
|---|---|---|
| A. Chat panel | Inside QGIS | Asking while you look at the map |
| B. External control | Claude Code or another tool in a terminal | Combining QGIS with other file work |

### A. Chat panel

1. Open the panel with the **QGIS_code** toolbar button.
2. Pick an AI (Antigravity / Claude Code / Codex) at the top.
3. Type a request and press Enter, for example "Summarize the attributes of the outcrop layer".
4. Use `@layer name` to point at a layer, and `@point` / `@area` to point at a place on the map.
5. Press **Undo** on the code card to restore the project.

### B. External control (Windows only)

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

> [!warning]
> While this is on, any program running as your user can execute code inside QGIS without asking. Turn it off when you are not using it. Approval modes do not apply to this path.

## Security and privacy

> [!warning]
> This plugin runs AI-written Python inside QGIS, with your own permissions. Copy important data first.

**Sent to the AI provider**

- Your messages and attachments
- OS and QGIS versions, names of active plugins, the layer folder path
- Execution results (layer names, file paths, printed attribute values, and so on)
- Memory, the skill list, and a digest of the previous session

Check your organization's rules and the provider's terms before using restricted data. Strings that look like passwords or API keys are masked, but not all of them are detected.

**Limits of the protections**

- The risk check behind `Auto` and `Plan` only inspects the shape of the code. It is not a sandbox and can be bypassed. Reading the code in `Ask` mode is the reliable option.
- **Undo** restores the project (`.qgz`). It does not restore edited data files or created and deleted files.
- The AI may follow instructions hidden in attribute values or web pages. Use `Ask` with data you did not make, not `Full auto`.

**Differences between CLIs**

| CLI | The CLI's own tools |
|---|---|
| Antigravity | Started with file, command, URL, and MCP tools all denied |
| Claude Code | All disabled (web search and fetch only, if you enable web search) |
| Codex | Started in a read-only sandbox. **It can read files on your PC.** MCP servers in `config.toml` are not disabled |

Memory, skills, and chat history are stored as plain files under `qgis_code/` in the QGIS settings folder. API keys are stored in the QGIS authentication database. Nothing is sent to the developer.

## Configuration

### Layers, memory and skills

- **Layers persist.** New in-memory vector layers created by the agent are saved automatically to `<project name>_ai_layers.gpkg` next to the saved project (for an unsaved project, to `qgis_code/layers/` in the QGIS settings folder) and keep their style. Save the project once so the GeoPackage sits beside it. Raster outputs are written to files by the agent.
- **Memory** (`qgis_code/memory.md`) holds lasting preferences and project facts. The agent saves them with `remember(...)`; you can also edit the file. It is shared by every provider and model, so switching provider keeps it. A new session also receives a short digest of the previous one.
- **Skills** (`qgis_code/skills/<name>.md`) are reusable procedures the agent can save with `save_skill(...)` and load with `skill(...)`. They work with any provider.
- **Approval** defaults to `Ask` (confirm every script). Switch between `Plan`, `Ask`, `Auto`, and `Full auto` in the composer.

Click the **Settings** button in the dock header to configure:
- **General**: Custom system instructions appended to all providers (for example, "Always reply in Japanese." sets the reply language; the panel itself is in English).
- **Per-provider tabs**:
  - **Executable**: Path or binary name (`agy`, `claude`, `codex`).
  - **Authentication**: **CLI sign-in (default)** or **API key** (stored via `QgsApplication.authManager()`).
  - **Allow web search**: Enable web search tools (Claude Code / Codex).

## Development & Testing

Pure-Python unit tests run without a live QGIS GUI:

```bash
python -m unittest discover -s tests -v
```

### Project structure
- `plugin.py` — QGIS plugin entry point and Processing provider registration
- `core/protocol.py` — JSON schema, system prompt, and NDJSON stream decoders
- `core/providers.py` — CLI invocation builders and Windows `.cmd` Node.js resolution
- `core/runner.py` — Async `QProcess` runner
- `core/safety.py` — AST pre-flight checks, risk classifier, secret scrubber, traceback hints
- `core/runtime.py` — PyQGIS `exec()` harness, layer/algorithm helpers, diffing, `.qgz` snapshots
- `core/processing_provider.py` — `qgis_code:project_state` and `qgis_code:download_file`
- `core/remote.py`, `client/qgis_remote.py` — External control server and client
- `core/session.py` — Conversation state machine and SQLite persistence (`core/store.py`)
- `ui/dock.py`, `ui/theme.py`, `ui/settings.py` — Dock widget, QSS theme manager, settings dialog
- `icons/icon.svg` — Toolbar and plugin-manager icon
- `tests/test_core.py` — Pure-Python unit tests
- `tests/test_ui_smoke.py` — Offscreen dock/settings smoke tests (run with QGIS Python)

## License

MIT License. See [LICENSE](LICENSE).
