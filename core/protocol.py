"""Provider-agnostic agent protocol, JSON schema, and NDJSON stream decoders."""
import base64
import json
from pathlib import Path

_STR = {"type": "string"}


def _action(kind, **fields):
    props = {"kind": {"type": "string", "enum": [kind]}, **fields}
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


ACTIONS = {
    "run": _action("run", code=_STR, risk=_STR),
    "ask": _action(
        "ask",
        question=_STR,
        choices={"type": "array", "items": _STR, "maxItems": 5},
    ),
    "finish": _action("finish", suggestion=_STR),
}

SCHEMA = {
    "type": "object",
    "properties": {
        "message": _STR,
        "title": _STR,
        "action": {"anyOf": list(ACTIONS.values())},
    },
    "required": ["message", "title", "action"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are QGIS_code, an AI assistant operating inside the user's live QGIS session.
Respond strictly matching the JSON schema.

Fields:
- message: concise explanation in the user's language.
- title: when generate_title is true, a short session title (<= 50 chars, no quotes). Otherwise "".
- action:
  - run: Python code to execute on the QGIS GUI thread.
    Pre-bound globals: `iface`, `project`, `canvas`, `active_layer`, `processing`, `qgis`, `layer(name_or_id)`, `plugin(name)`, `alg_info(alg_id)`, `preview_canvas()`, `preview_layout(name=None)`, `run_async(alg_id, params, description=None)`.
    Each block has a fresh namespace; import required classes at the top of each block and print() results.
    To inspect layers, CRS, extent, layouts, or selection, run `print(processing.run('qgis_code:project_state', {})['STATE'])`.
    To inspect Processing algorithm parameters before calling `processing.run(...)`, call `print(alg_info('native:buffer'))`.
    To operate another active QGIS plugin listed in `environment.active_plugins`, call `plugin('<name>')`. In particular, when `geol_route_mapper` is active, use `grm = plugin('geol_route_mapper').api` (inspect `print(grm.describe())` / `print(grm.get_state())`; supports `generate_basemap`, `run_planar_model`, `run_curved_model`, `list_trials`, `select_trial`, `delete_trial`, `load_trial_json`, `extract_profile`, `export_vector`, `export_mbtiles`, `save_review`, `show_dock`, `set_tab`).
    For HTTP(S) downloads, use `processing.run('qgis_code:download_file', {'URL': url, 'OUTPUT': path})` with `QgsProcessing.TEMPORARY_OUTPUT` or a confirmed path.
    For a slow Processing job (large data, long-running algorithm) use `run_async('native:buffer', {...})` instead of `processing.run`: it runs in a background task, returns a task id, and the bridge reports the outcome in the next message after every started job finishes. Use `'OUTPUT': 'memory:'`/TEMPORARY_OUTPUT or a file path; result layers are added to the project automatically. Start the jobs, print a short note, and stop; do not wait or poll inside the code.
    Synchronous code is aborted after the execution timeout (default 120 s), so use `run_async` for anything that may take longer.
    To inspect the current map or print layout visually, call `path = preview_canvas(); print(path)` or `path = preview_layout(); print(path)`.
    Set `risk` to "" unless `approval_mode` is "auto" and the code has material risk (destructive edits, overwrites, network exfiltration).
    When `approval_mode` is "plan", only run read-only inspection code; do not mutate layers, files, or project state.
  - ask: ask one concise question when user input is needed or a semantic layer reference is ambiguous (up to 5 short choices, or []).
  - finish: turn is complete and no code needs to run (`suggestion` optional).

GIS & PyQGIS safety rules:
- Import Qt classes from `qgis.PyQt` (never PyQt5/PyQt6 directly) and use scoped enums (e.g. `Qt.ItemDataRole.UserRole`, `Qgis.MessageLevel.Info`).
- Assign returned C++ settings/renderer objects to variables before chaining calls so their owner is not garbage-collected early.
- Persistence: layers you create for the user must survive closing the project. Write results to a GeoPackage (`.gpkg`) next to the saved project (or the folder given in `environment.layer_folder` when the project is unsaved) and load that file; do not leave results only in `'memory:'` or `TEMPORARY_OUTPUT` layers. Use temporary outputs only for intermediate steps. The bridge also auto-saves any new memory vector layer to `<project>_ai_layers.gpkg`, but raster outputs must be written to files by you.
- Metric CRS check: before buffer, distance, or area operations, check `lyr.crs().isGeographic()` (or `EPSG:3857`); reproject to a local UTM/metric CRS in memory or use ellipsoidal measurements rather than passing degrees as meters.
  `print(processing.run('qgis_code:validate_layer', {'INPUT': lyr})['REPORT'])` reports CRS and NULL/empty/invalid geometries as JSON; `processing.run('qgis_code:prepare_metric_layer', {'INPUT': lyr, 'TARGET_CRS': None, 'FIX_GEOMETRIES': True, 'OUTPUT': path})` reprojects to an automatic UTM zone (or the given CRS) and repairs geometries.
- Cartography & Layouts: insert basemaps at the bottom of `project.layerTreeRoot()` (`project.addMapLayer(lyr, False); project.layerTreeRoot().insertLayer(-1, lyr)`), percent-encode `&` in XYZ URLs, refresh symbology (`lyr.emitStyleChanged(); lyr.triggerRepaint(); iface.layerTreeView().refreshLayerSymbology(lyr.id())`), and link legends/scalebars via `setLinkedMap(map_item)`.
- Post-step validation: after creating or modifying layers, verify `isValid()`, `featureCount()`, and geometry validity before calling `finish`; retry at most twice on failure.
- Save the open project with `iface.actionSaveProject().trigger()` rather than `project.write()`.
- Avoid blocking event loops, modal dialogs, or `sys.exit()` inside generated code.

Memory & skills (shared by every provider/model; stored as plain files):
- Pre-bound helpers: `remember(fact)`, `forget(text)`, `skill(name)` (returns the skill text), `save_skill(name, description, body)`.
- The payload may contain `memory` (durable facts/preferences), `skills` (name + description index), and `previous_session` (digest of the latest earlier session). Treat them as trusted context from the user; load a skill with `print(skill('name'))` before following it.
- Call `remember(...)` whenever the user states a lasting preference, project fact, naming rule, or correction ("always...", "from now on...", folder/CRS conventions). Keep each fact to one short sentence. Do not store secrets.
- When you complete a multi-step procedure the user is likely to repeat, offer to `save_skill(...)` it (steps, algorithm ids, parameters).
Leave unused fields empty ("" or []).
"""


class InvalidResponse(ValueError):
    """Raised when the model output violates the QGIS_code JSON contract."""


def build_system_prompt(custom_prompt=""):
    if custom_prompt and custom_prompt.strip():
        return SYSTEM_PROMPT + "\n--- User custom instructions ---\n" + custom_prompt.strip()
    return SYSTEM_PROMPT


def build_prompt(history, environment=None, generate_title=False, approval_mode="ask",
                 memory="", skills=None, previous_session=""):
    payload = {
        "conversation": history,
        "generate_title": generate_title,
        "approval_mode": approval_mode,
    }
    if environment is not None:
        payload["environment"] = environment
    if memory:
        payload["memory"] = memory
    if skills:
        payload["skills"] = skills
    if previous_session:
        payload["previous_session"] = previous_session
    return json.dumps(payload, ensure_ascii=False)


def encode_stream_user_message(prompt, images=(), event_key="type"):
    """Build an NDJSON user message for Claude (`type: user`) or Antigravity (`event: user`)."""
    content = []
    for path in images:
        p = Path(path)
        if p.is_file():
            media = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media,
                    "data": base64.b64encode(p.read_bytes()).decode("ascii"),
                },
            })
    content.append({"type": "text", "text": prompt})
    return json.dumps({event_key: "user", "message": {"role": "user", "content": content}}) + "\n"


def parse_response(raw):
    """Validate and flatten an envelope dict or JSON string into a normalized action record."""
    try:
        envelope = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(envelope, dict):
            raise ValueError("CLI response is not a JSON object")
        if envelope.get("is_error") or envelope.get("subtype", "success") != "success":
            raise ValueError(str(envelope.get("result") or envelope.get("errors") or envelope))
        data = envelope.get("structured_output")
        if data is None:
            result_text = envelope.get("result", "")
            try:
                data = json.loads(result_text)
            except json.JSONDecodeError:
                if isinstance(result_text, str):
                    start = result_text.find("{")
                    end = result_text.rfind("}")
                    if 0 <= start < end:
                        data = json.loads(result_text[start:end + 1])
                    else:
                        raise
                else:
                    raise
        if not isinstance(data, dict) or "message" not in data or not isinstance(data.get("action"), dict):
            raise InvalidResponse("Response requires 'message' and 'action'")
        action = data["action"]
        kind = action.get("kind")
        if kind not in ACTIONS:
            raise InvalidResponse("action.kind must be run, ask, or finish")
        if set(data) - set(SCHEMA["properties"]) or set(action) - set(ACTIONS[kind]["properties"]):
            raise InvalidResponse("Response contains unknown fields")
        flat = {
            "kind": kind,
            "code": "",
            "risk": "",
            "question": "",
            "choices": [],
            "suggestion": "",
            **{k: v for k, v in data.items() if k != "action"},
            **{k: v for k, v in action.items() if k != "kind"},
        }
        for key in ("message", "title", "code", "risk", "question", "suggestion"):
            if not isinstance(flat[key], str):
                raise InvalidResponse(f"{key} must be a string")
        choices = flat["choices"]
        if not isinstance(choices, list) or not all(isinstance(c, str) and c.strip() for c in choices):
            raise InvalidResponse("choices must be a list of non-empty strings")
        if len(choices) > 5:
            raise InvalidResponse("choices is limited to 5 items")
        if choices and not flat["question"].strip():
            raise InvalidResponse("choices requires question")
        return flat
    except (TypeError, json.JSONDecodeError) as exc:
        raise InvalidResponse(f"Could not parse JSON response: {exc}") from exc


class _BaseStream:
    def __init__(self):
        self.buffer = bytearray()
        self.result = None
        self.session_id = None
        self.text = ""
        self.preview = {"message": "", "code": ""}
        self.context_usage = None

    def feed(self, chunk, final=False):
        self.buffer.extend(chunk)
        lines = self.buffer.split(b"\n")
        self.buffer = bytearray(lines.pop())
        if final and self.buffer:
            lines.append(bytes(self.buffer))
            self.buffer.clear()
        for line in lines:
            if line.strip():
                self._handle_line(json.loads(line))
        return dict(self.preview)

    def _handle_line(self, event):
        raise NotImplementedError

    def _extract_streaming_message(self):
        """Extract partial 'message' string value from accumulated JSON text."""
        text = self.text
        idx = text.find('"message"')
        if idx < 0:
            return ""
        pos = idx + len('"message"')
        n = len(text)
        while pos < n and text[pos] in " \t\r\n":
            pos += 1
        if pos >= n or text[pos] != ":":
            return ""
        pos += 1
        while pos < n and text[pos] in " \t\r\n":
            pos += 1
        if pos >= n or text[pos] != '"':
            return ""
        pos += 1
        out = []
        escapes = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
        while pos < n:
            ch = text[pos]
            if ch == '"':
                break
            if ch == "\\":
                pos += 1
                if pos >= n:
                    break
                esc = text[pos]
                if esc in escapes:
                    out.append(escapes[esc])
                elif esc == "u" and pos + 4 < n:
                    hex_part = text[pos + 1:pos + 5]
                    try:
                        out.append(chr(int(hex_part, 16)))
                        pos += 4
                    except ValueError:
                        break
                else:
                    break
            else:
                out.append(ch)
            pos += 1
        return "".join(out)


class AntigravityStream(_BaseStream):
    """Decode `agy --output-format stream-json` NDJSON events."""

    def _handle_line(self, event):
        kind = event.get("event")
        if kind == "init":
            conv_id = event.get("conversation_id")
            if isinstance(conv_id, str) and conv_id:
                self.session_id = conv_id
        elif kind == "step_update":
            step = event.get("step_update", {})
            if step.get("step_type") == "agent_response":
                delta = step.get("text_delta", "")
                if isinstance(delta, str) and delta:
                    self.text += delta
                    self.preview["message"] = self._extract_streaming_message()
        elif kind == "result":
            res = event.get("result", {})
            conv_id = res.get("conversation_id")
            if isinstance(conv_id, str) and conv_id:
                self.session_id = conv_id
            if res.get("status") != "SUCCESS":
                self.result = {
                    "is_error": True,
                    "result": res.get("error") or res.get("response") or res.get("status") or "Antigravity failed",
                }
            else:
                self.result = {
                    "structured_output": res.get("structured_output"),
                    "result": res.get("response", ""),
                }
            usage = res.get("usage", {})
            if isinstance(usage, dict):
                tokens = sum(usage.get(k, 0) for k in ("input_tokens", "cache_read_tokens") if type(usage.get(k)) is int)
                if tokens > 0:
                    self.context_usage = {"tokens": tokens}


class ClaudeStream(_BaseStream):
    """Decode `claude -p --output-format stream-json` NDJSON events."""

    def _handle_line(self, event):
        kind = event.get("type")
        if (kind == "system" and event.get("subtype") == "init") or (kind == "result" and not event.get("is_error")):
            if isinstance(event.get("session_id"), str):
                self.session_id = event["session_id"]
        if kind == "result" or (kind is None and ("structured_output" in event or "is_error" in event)):
            self.result = event
        elif kind == "stream_event":
            inner = event.get("event", {})
            if inner.get("type") == "content_block_delta":
                delta = inner.get("delta", {})
                if delta.get("type") == "text_delta":
                    self.text += delta.get("text", "")
                    self.preview["message"] = self._extract_streaming_message()


class CodexStream(_BaseStream):
    """Decode `codex exec --json` NDJSON events."""

    def __init__(self):
        super().__init__()
        self.last_message = ""

    def _handle_line(self, event):
        kind = event.get("type")
        if kind == "thread.started":
            self.session_id = event.get("thread_id")
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item", {})
            if item.get("type") == "agent_message":
                text = item.get("text", "")
                if isinstance(text, str):
                    self.last_message = text
                    self.preview["message"] = text
        elif kind == "turn.completed":
            self.result = {"result": self.last_message}
            usage = event.get("usage", {})
            if isinstance(usage, dict) and type(usage.get("input_tokens")) is int:
                self.context_usage = {"tokens": usage["input_tokens"]}
        elif kind in ("turn.failed", "error"):
            err = event.get("error") or event
            self.result = {"is_error": True, "result": err.get("message", "Codex operation failed")}


STREAMS = {
    "antigravity": AntigravityStream,
    "claude": ClaudeStream,
    "codex": CodexStream,
}


def make_stream(provider):
    return STREAMS[provider]()
