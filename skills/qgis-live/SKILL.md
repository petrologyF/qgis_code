---
name: qgis-live
description: Runs PyQGIS in the user's open QGIS window through the QGIS_code plugin (named pipe client). Use when asked to inspect or change layers, run Processing, style a map, save the project, or export a layout in the running QGIS. Not for standalone analysis without a running QGIS.
---

# QGIS Live

## When to Use
- Inspect or change layers, run Processing, style a map, or export a layout in the open QGIS window.
- Do not use for analysis without a running QGIS.

## Workflow
1. **Connect**: QGIS must run with **Plugins > QGIS_code > Allow external control** checked. Done: `--list` prints a `qgis_code_remote_<pid>` pipe, or the first run exits `0` (exit `2` = unreachable; ask the user to check the setting).
2. **Run code on stdin**: one call per task. Done: exit `0` and the printed output answers the question.
3. **Inspect and change in one run** when the targets are known (names from an earlier `summary()` or the user). Print counts, extent, and `isValid()` at the end. Run `summary()` first only when targets are unknown.
4. **Check the picture** only when appearance matters: add `--preview`, then open the printed PNG. Done: image checked.
5. **On failure** (exit `1`): read the traceback, fix, rerun. After a risky run that went wrong, restore the snapshot (see Rules).

### Invocation
The client is `client/qgis_remote.py` inside the plugin directory. Set `QGIS_PLUGIN_DIR` to it:
- Windows: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\qgis_code`
- Linux: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/qgis_code`
- macOS: `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/qgis_code`

If `qgis-remote` is installed (`pipx install git+https://github.com/petrologyF/qgis_code`), use `qgis-remote` directly instead of `python "<plugin_dir>/client/qgis_remote.py"`, and run `qgis-remote --install-skill` to install or update this skill. The client uses only the standard library and connects over a per-process named pipe (`\\.\pipe\qgis_code_remote_<pid>`) on Windows or a Unix domain socket (`$TMPDIR/qgis_code_remote_<pid>`, `/tmp` if `TMPDIR` is unset) on macOS and Linux, where `<pid>` is the QGIS process ID.

PowerShell: define the client once per session, then every call is `& $qr @qa ...`:

```powershell
if (Get-Command qgis-remote -ErrorAction SilentlyContinue) { $qr = 'qgis-remote'; $qa = @() }
else { $qr = 'python'; $qa = @("$env:APPDATA\QGIS\QGIS3\profiles\default\python\plugins\qgis_code\client\qgis_remote.py") }
```

```powershell
@'
summary()
'@ | & $qr @qa -
```

- Run several calls as separate plain statements. Do not wrap them in a helper function: a function defined before the pipeline can change the evaluation order and any timing.
- To time a run, put one call inside `Measure-Command { ... }`.
- The closing `'@` of a here-string stays at column 0.

Git Bash heredoc (needs `/c/...` style paths):

```bash
python "/c/Users/<you>/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/qgis_code/client/qgis_remote.py" - <<'EOF'
summary()
EOF
```

### CLI flags
| Flag | Effect |
|---|---|
| `-` / `script.py` | Read code from stdin / a UTF-8 file |
| `--preview` | After the run, save the canvas PNG and print its path and size `(WxH)` (alone: no code, preview only) |
| `--preview-width N` | Max preview width in px (default 500) |
| `--preview-out PATH` | Copy the preview PNG to PATH and print PATH |
| `--preview-extent XMIN,YMIN,XMAX,YMAX` | Implies `--preview`. Render this extent (project CRS) instead of the canvas view; the canvas itself is not changed |
| `--preview-layer NAME` | Implies `--preview`. Render zoomed to the layer's extent (name or id); cannot be combined with `--preview-extent` |
| `--preview-layout NAME` | Implies `--preview`. Render the print layout NAME to `layout_<name>.png`; cannot be combined with the two options above |
| `--wait TID` | Poll background task TID until done (`--wait-interval` s, default 1) |
| `--json` | Print the raw reply JSON `{ok, output, snapshot}` |
| `--auto-restore` | Restore the pre-run snapshot if the script fails |
| `--timeout S` | Reply timeout in seconds (default 130) |
| `--list` | List active QGIS_code instances and exit (combine with `--json` for JSON) |
| `--pid PID` | Target a specific QGIS process PID |
| `--project TEXT` | Target the QGIS window whose project path or title matches TEXT |

Exit codes: `0` ok, `1` script failed (or unreadable script, oversized request), `2` QGIS unreachable, `3` timeout, `4` ambiguous (multiple QGIS windows running). Requests over 1,000,000 bytes are rejected.

### Names in executed code
No import needed; each run gets a fresh namespace and only `print` output returns.
- Objects: `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`.
- Lookup: `layer(name_or_id)` (ambiguous names raise; pass the id), `plugin(name)`, `alg_info(alg_id)`.
- Inspect: `summary(max_fields=8, compact=False, layer=None)`; `summary(compact=True)` for big projects, `summary(layer="x")` for one layer's detail. It also lists layout names and warns about layers a layout or legend refers to that are no longer in the project.
- Layouts: `layout_info(name=None)` shows map layer sets, `keepLayerSet`, legend auto-update and missing layer ids; `reload_layers(names=None)` reloads layer data and returns the count.
- Preview: `preview_canvas(width=None, height=None, max_width=None)`, `preview_layout(name=None, page=0, dpi=150, max_width=None)`; both return a PNG path.
- Background: `run_async(alg_id, params, description=None)` returns a task id; `task_status(tid, consume=False)` returns `{id, state, text}`.
- Project: `save_project_safe(path=None)` (prints "Saved <path>: N layers, M layouts" plus warnings), `restore_snapshot(path=None)` (returns `(ok, message)`).
- Data source: `repoint_layer(name_or_id, path, provider=None)` swaps a layer's file, checks it is valid, restores the old source on failure, and prints one line with source, validity and visibility.
- Style and layout: `style_categorized(layer, field, palette=None)`, `style_graduated(layer, field, classes=5, mode="quantile", ramp="Spectral")`, `export_layout(name, path, dpi=150)`.
- CRS: `utm_epsg(lon, lat)` returns an EPSG int.
- Memory: `remember(fact)`, `forget(text)`, `skill(name)`, `save_skill(name, description, body)`.
- Algorithms: `qgis_code:project_state` (`['STATE']` JSON), `qgis_code:validate_layer` (`['REPORT']` JSON), `qgis_code:prepare_metric_layer` (`INPUT`, `TARGET_CRS`, `FIX_GEOMETRIES`, `OUTPUT`), `qgis_code:download_file` (`URL`, `OUTPUT`).

### Several QGIS windows
- Each QGIS window listens on its own pipe or socket `qgis_code_remote_<pid>`. When one window is open, the client selects it automatically.
- When several windows are open, automatic selection stops without running anything and exits with code `4`, printing a table of `PID`, `TITLE`, and `PROJECT` to stderr.
- List running windows: `--list` (tab-separated `pid`, `project_title`, `project_path`, `pipe`) or `--list --json`.
- Target one window with `--project TEXT` (exact path or case-insensitive title/filename match), `--pid PID`, or environment pins `QGIS_REMOTE_PID` / `QGIS_REMOTE_PIPE` (priority: `--pid` > `QGIS_REMOTE_PIPE` > `QGIS_REMOTE_PID` > `--project` > auto).

## Rules
- Print counts and a few rows, never whole attribute tables.
- Ask the user before removing layers, overwriting data files, or saving the project.
- Other programs may read a saved `.qgz`; write to the project only through this plugin, not while QGIS has it open.
- After the plugin files are updated, QGIS keeps running the old code: ask the user to restart QGIS. The client prints `WARNING: QGIS is running older QGIS_code code...` (and `"stale": true` in `--list --json`) when the files on disk are newer than the loaded code.
- Pass long code as a file (`script.py` argument) rather than a here-string; write the file with the editor tool.
- Save the project with `save_project_safe()`; never `iface.actionSaveProject()` (opens a modal dialog and hangs the run).
- Do not use modal dialogs, blocking event loops, or `sys.exit()`.
- Metric ops (buffer, distance, area): check `lyr.crs().isGeographic()` first; reproject with `prepare_metric_layer`.
- Vector memory layers created in a run are auto-saved to `<project>_ai_layers.gpkg` (or a fallback folder if unsaved) and repointed. Temporary raster layers are NOT persisted; the output warns `Temporary raster layer(s) not persisted`. Export them to a `.tif` yourself.
- Tell the user the project is unsaved after layer or style changes; changes are lost if QGIS closes.
- A run blocks QGIS and stops after 120 s. Use `run_async` for long jobs, then `--wait TID`. Its results are added to the project, not returned.
- Risky code (file or OS access, layer removal, edits) gets an automatic `.qgz` snapshot; the path prints as `[Project snapshot before this run]`. If an edit buffer is open, the snapshot is skipped with a warning. Restore with `restore_snapshot(path)` or `--auto-restore`; data files are not restored.
- Safe mode (**Plugins > QGIS_code > Safe mode**) rejects code that touches OS, subprocess, network, or files with `Blocked by safe mode`. Ask the user to turn it off; never work around it.
- A second run while one executes returns `QGIS is still running the previous script.`; wait and retry.
- Pre-flight rejects syntax errors, hidden characters, and unknown layer names before running.

## Edge Cases
- Non-ASCII output is UTF-8; the client reconfigures stdout. In PowerShell 5.1, run `chcp 65001` if text garbles.
- `--preview` with no code and no `-` does not read stdin.

## References
- [styling.md](references/styling.md): categorized, graduated, and symbol edits.
- [layout_export.md](references/layout_export.md): layout preview and export.
- [standalone.md](references/standalone.md): run the helpers without a QGIS window.
- [processing.md](references/processing.md): Processing, async jobs, metric CRS.
- [project_save.md](references/project_save.md): save, snapshot, restore, persistence.
- [pyqgis_pitfalls.md](references/pyqgis_pitfalls.md): C++ ownership, symbology refresh, Qt imports.
