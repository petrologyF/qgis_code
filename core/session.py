"""Conversation state machine bridging UI, CLI runner, and QGIS runtime."""
import json
import os
import platform
from pathlib import Path

from qgis.core import QgsApplication, QgsProcessingUtils
from qgis.PyQt.QtCore import QObject, QSettings, QTimer, pyqtSignal

from .knowledge import Knowledge
from .protocol import build_prompt
from .prompts import PromptLibrary
from .providers import PROVIDERS, resolve_executable
from .runner import AgentRunner
from .runtime import QgisRuntime
from .timeout import DEFAULT_TIMEOUT_SEC
from .safety import classify_code_risk
from .store import SessionStore


def default_session_path():
    return Path(QgsApplication.qgisSettingsDirPath()) / "qgis_code" / "sessions.sqlite3"


def default_knowledge_dir():
    return Path(QgsApplication.qgisSettingsDirPath()) / "qgis_code"


def session_digest(payload, max_chars=3000):
    """Compact text of a stored session so a new session (or provider) can continue its work."""
    lines = []
    for m in payload.get("messages", []):
        role = m.get("role", "")
        if role in ("QGIS output", "QGIS error", "Error"):
            continue
        text = " ".join(str(m.get("text", "")).split())
        if text:
            lines.append(f"{'User' if role == 'You' else 'Assistant'}: {text[:400]}")
    digest = "\n".join(lines)
    return digest[-max_chars:] if len(digest) > max_chars else digest


def _auth_key(provider):
    return f"qgis_code/{provider}_api_key"


def has_api_key(provider):
    return bool(QgsApplication.authManager().existsAuthSetting(_auth_key(provider)))


def get_api_key(provider):
    mgr = QgsApplication.authManager()
    if not mgr.existsAuthSetting(_auth_key(provider)):
        return ""
    val = mgr.authSetting(_auth_key(provider), "", True)
    return val.strip() if isinstance(val, str) else ""


def save_api_key(provider, value):
    return bool(QgsApplication.authManager().storeAuthSetting(_auth_key(provider), value.strip(), True))


def delete_api_key(provider):
    mgr = QgsApplication.authManager()
    return not mgr.existsAuthSetting(_auth_key(provider)) or bool(mgr.removeAuthSetting(_auth_key(provider)))


def environment_snapshot():
    import qgis.utils
    from qgis.core import Qgis
    from qgis.PyQt.QtCore import QT_VERSION_STR
    providers = {}
    reg = QgsApplication.processingRegistry()
    if reg is not None:
        for prov in reg.providers():
            providers[prov.id()] = len(prov.algorithms())
    plugins = getattr(qgis.utils, "plugins", None) or {}
    return {
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "qgis": Qgis.QGIS_VERSION,
            "qt": QT_VERSION_STR,
            "processing_providers": providers,
            "active_plugins": sorted(plugins.keys()),
        }
    }


class ChatSession(QObject):
    message_added = pyqtSignal(dict)
    message_updated = pyqtSignal(int, dict)
    approval_requested = pyqtSignal(str, str)
    question_asked = pyqtSignal(str, list)
    status_changed = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    reset = pyqtSignal()
    sessions_changed = pyqtSignal()

    def __init__(self, parent=None, iface=None, session_path=None, knowledge_dir=None):
        super().__init__(parent)
        path = Path(session_path or default_session_path())
        self.store = SessionStore(path)
        self.knowledge = Knowledge(knowledge_dir or path.parent)
        self.prompts = PromptLibrary(Path(knowledge_dir or path.parent) / "prompts.json")
        self.runtime = QgisRuntime(iface, knowledge=self.knowledge, layer_dir=path.parent / "layers")
        self.carryover = ""
        self.sent_memory = None
        self.runner = AgentRunner(self, workdir=path.parent / "workspace")
        self.runner.session_opened.connect(self._on_session_opened)
        self.runner.progress.connect(self._on_progress)
        self.runner.completed.connect(self._on_completed)
        self.runner.invalid_response.connect(self._on_invalid_response)
        self.runner.failed.connect(self._on_failed)

        self.options = self._load_options()
        self.runtime.timeout = self.options["exec_timeout"]
        self.session_id = None
        self.session_title = ""
        self.native_session_id = None
        self.agent_started = False
        self.sent_history = 0
        self.request_history_end = 0
        self.history = []
        self.messages = []
        self.pending_code = None
        self.streaming_index = None
        self.running = False
        self.executing_code = False
        self.repair_attempted = False
        self.continuation = QTimer(self)
        self.continuation.setSingleShot(True)
        self.continuation.timeout.connect(self._request)

    def _load_options(self):
        s = QSettings()
        provider = s.value("qgis_code/provider", "antigravity")
        if provider not in PROVIDERS:
            provider = "antigravity"
        opts = {
            "provider": provider,
            "approval_mode": s.value("qgis_code/approval_mode", "ask"),
            "custom_prompt": s.value("qgis_code/custom_prompt", ""),
            "exec_timeout": s.value("qgis_code/exec_timeout", DEFAULT_TIMEOUT_SEC, type=int),
        }
        for pid in PROVIDERS:
            opts[f"{pid}_executable"] = resolve_executable(pid, s.value(f"qgis_code/{pid}_executable", ""))
            opts[f"{pid}_model"] = s.value(f"qgis_code/{pid}_model", "")
            opts[f"{pid}_effort"] = s.value(f"qgis_code/{pid}_effort", "medium")
            opts[f"{pid}_auth"] = s.value(f"qgis_code/{pid}_auth", "cli")
            opts[f"{pid}_web_search"] = s.value(f"qgis_code/{pid}_web_search", False, type=bool)
        return opts

    def update_options(self, values):
        self.options.update(values)
        if "exec_timeout" in values:
            self.runtime.timeout = int(values["exec_timeout"])
        s = QSettings()
        for k, v in values.items():
            s.setValue(f"qgis_code/{k}", v)
        self.save()
        self.sessions_changed.emit()

    @property
    def provider(self):
        return self.options["provider"]

    @property
    def listed_title(self):
        label = PROVIDERS[self.provider].label
        title = self.session_title or next(
            (m["text"][:40].replace("\n", " ") for m in self.messages if m["role"] == "You"),
            "New session",
        )
        return f"[{label}] {title}"

    def restore(self):
        last = QSettings().value("qgis_code/last_session", "")
        sid = last if last and self.store.exists(last) else self.store.latest_id()
        if sid:
            self.load(sid)
        else:
            self.new_session(self.provider)

    def new_session(self, provider=None):
        if self.running:
            return
        if provider and provider in PROVIDERS:
            self.options["provider"] = provider
            QSettings().setValue("qgis_code/provider", provider)
        previous = self.session_id
        self.carryover = ""
        if previous:
            try:
                self.carryover = session_digest(self.store.load(previous))
            except KeyError:
                pass
        self.sent_memory = None
        self.session_id = None
        self.session_title = ""
        self.native_session_id = None
        self.agent_started = False
        self.sent_history = 0
        self.history = []
        self.messages = []
        self.pending_code = None
        self.streaming_index = None
        self.reset.emit()
        self.save()
        self.sessions_changed.emit()

    def load(self, session_id):
        if self.running:
            return
        payload = self.store.load(session_id)
        self.session_id = session_id
        self.session_title = payload.get("title", "")
        pid = payload.get("provider", "antigravity")
        self.options["provider"] = pid if pid in PROVIDERS else "antigravity"
        self.carryover = ""
        self.sent_memory = None
        self.native_session_id = payload.get("native_session_id")
        self.agent_started = payload.get("agent_started", False)
        self.sent_history = payload.get("sent_history", 0)
        self.history = payload.get("history", [])
        self.messages = payload.get("messages", [])
        self.pending_code = None
        self.streaming_index = None
        self.reset.emit()
        QSettings().setValue("qgis_code/last_session", self.session_id)
        self.sessions_changed.emit()

    def save(self):
        payload = {
            "title": self.session_title,
            "provider": self.provider,
            "native_session_id": self.native_session_id,
            "agent_started": self.agent_started,
            "sent_history": self.sent_history,
            "history": self.history,
            "messages": [m for i, m in enumerate(self.messages) if i != self.streaming_index],
        }
        self.session_id = self.store.save(self.session_id, self.listed_title, payload)
        QSettings().setValue("qgis_code/last_session", self.session_id)
        return self.session_id

    def _append_msg(self, role, text, code="", snapshot_path=""):
        msg = {"role": role, "text": text, "code": code, "snapshot_path": snapshot_path}
        self.messages.append(msg)
        self.message_added.emit(msg)
        return len(self.messages) - 1

    def submit(self, text, attachments=(), context=""):
        text = text.strip()
        if not text and not attachments:
            return
        if self.running:
            return
        display = text + ("\n" + "\n".join(f"Attached: {p}" for p in attachments) if attachments else "")
        sent = text + (chr(10) * 2 + context if context else "")
        self.history.append({"role": "user", "text": sent, "attachments": list(attachments)})
        self._append_msg("You", display.strip())
        self.prompts.record(text)
        self.repair_attempted = False
        self._set_running(True)
        self.save()
        self._request()

    def _set_running(self, busy):
        self.running = busy
        self.busy_changed.emit(busy)
        self.status_changed.emit(f"{PROVIDERS[self.provider].label} is working…" if busy else "")

    def _request(self):
        if not self.running:
            return
        self.streaming_index = None
        pid = self.provider
        exe = self.options[f"{pid}_executable"]
        if not exe:
            self._on_failed(f"{PROVIDERS[pid].label} executable path is not configured.")
            return
        api_key = ""
        if self.options[f"{pid}_auth"] == "api_key":
            api_key = get_api_key(pid)
            if not api_key:
                self._on_failed(f"No API key saved for {PROVIDERS[pid].label}. Check Settings.")
                return
        delta = self.history[self.sent_history:] if self.agent_started else self.history
        self.request_history_end = len(self.history)
        memory = self.knowledge.read_memory()
        first_turn = not self.agent_started
        env = None
        if first_turn:
            env = environment_snapshot()
            env["environment"]["layer_folder"] = str(self.runtime.layer_dir)
        prompt = build_prompt(
            delta,
            environment=env,
            generate_title=not self.session_title,
            approval_mode=self.options["approval_mode"],
            memory=memory if (first_turn or memory != self.sent_memory) else "",
            skills=self.knowledge.skills_index() if first_turn else None,
            previous_session=self.carryover if first_turn else "",
        )
        self.sent_memory = memory
        images = [
            p for entry in delta
            for p in entry.get("attachments", [])
            if Path(p).suffix.lower() in (".png", ".jpg", ".jpeg") and Path(p).is_file()
        ]
        try:
            self.runner.start(
                provider=pid,
                executable=exe,
                prompt=prompt,
                model=self.options[f"{pid}_model"],
                session_id=self.native_session_id,
                resume=self.agent_started,
                effort=self.options[f"{pid}_effort"],
                custom_prompt=self.options["custom_prompt"],
                images=images,
                api_key=api_key,
                web_search=self.options[f"{pid}_web_search"],
            )
        except Exception as exc:
            self._on_failed(str(exc))

    def _on_session_opened(self, sid):
        self.native_session_id = sid
        self.save()

    def _on_progress(self, preview):
        text = preview.get("message", "")
        if not text:
            return
        if self.streaming_index is None:
            self.streaming_index = self._append_msg(PROVIDERS[self.provider].label, text)
        elif text != self.messages[self.streaming_index]["text"]:
            self.messages[self.streaming_index]["text"] = text
            self.message_updated.emit(self.streaming_index, self.messages[self.streaming_index])

    def _on_completed(self, resp):
        self.repair_attempted = False
        self.agent_started = True
        self.sent_history = self.request_history_end
        if resp.get("title") and not self.session_title:
            self.session_title = resp["title"][:50]
        label = PROVIDERS[self.provider].label
        code = resp.get("code", "")
        if self.streaming_index is not None:
            idx, self.streaming_index = self.streaming_index, None
            self.messages[idx]["text"] = resp["message"]
            self.messages[idx]["code"] = code
            self.message_updated.emit(idx, self.messages[idx])
        else:
            self._append_msg(label, resp["message"], code=code)
        self.history.append({"role": "assistant", "message": resp["message"], "code": code})

        kind = resp["kind"]
        if kind == "run" and code.strip():
            mode = self.options["approval_mode"]
            model_risk = resp.get("risk", "").strip()
            ast_risk = classify_code_risk(code)
            combined_risk = "; ".join(r for r in (model_risk, ast_risk) if r)
            if mode == "full_auto" or (mode in ("auto", "plan") and not combined_risk):
                self._execute_code(code)
            else:
                self.pending_code = code
                self.status_changed.emit("Waiting for approval…")
                prefix = "Plan mode (read-only) — " if mode == "plan" else ""
                self.approval_requested.emit(code, prefix + (combined_risk or "Confirm before running Python in QGIS."))
                self.save()
                return
        elif kind == "ask":
            self._set_running(False)
            self.question_asked.emit(resp["question"], resp.get("choices", []))
        else:
            self._set_running(False)
        self.save()
        self.sessions_changed.emit()

    def approve_code(self):
        if self.pending_code is None:
            return
        code, self.pending_code = self.pending_code, None
        self._execute_code(code)

    def _execute_code(self, code):
        self.executing_code = True
        try:
            self.status_changed.emit("Running Python in QGIS…")
            snap_path = ""
            if classify_code_risk(code) and not self.runtime.open_edit_layers():
                snap_path = self.runtime.take_snapshot() or ""
                if snap_path:
                    self._prune_snapshots()
            ok, output = self.runtime.execute(code)
            waiting = ok and bool(self.runtime.tasks.pending)
            if waiting:
                output += chr(10) * 2 + "[Background tasks started] " + ", ".join(
                    f"{tid}: {d}" for tid, d in self.runtime.tasks.pending.items()
                )
            tag = "QGIS output" if ok else "QGIS error"
            self._append_msg(tag, output, snapshot_path=snap_path)
            self.history.append({"role": "bridge", "ok": ok, "output": output})
            self.save()
            if waiting:
                self.runtime.tasks.on_all_done = self._on_tasks_done
                self.status_changed.emit("Waiting for background task(s)…")
            else:
                self.runtime.tasks.cancel_all()  # failed code must not leave jobs running
                self.continuation.start(50)
        finally:
            self.executing_code = False

    def _on_tasks_done(self):
        if not self.running:
            return
        ok, report = self.runtime.tasks.take_report()
        self._append_msg("QGIS output" if ok else "QGIS error", report)
        self.history.append({"role": "bridge", "ok": ok, "output": report})
        self.save()
        self.continuation.start(50)

    def _prune_snapshots(self, keep=5):
        temp_dir = Path(QgsProcessingUtils.tempFolder())
        snaps = sorted(
            temp_dir.glob("qgis_code_snap_*.qgz"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in snaps[keep:]:
            try:
                os.remove(old)
            except OSError:
                pass

    def undo_snapshot(self, path):
        if self.running:
            return False, "Cannot undo while agent is running."
        ok, msg = self.runtime.restore_snapshot(path)
        self._append_msg("QGIS output" if ok else "Error", msg)
        self.save()
        return ok, msg

    def _on_invalid_response(self, err):
        if not self.repair_attempted:
            self.repair_attempted = True
            self.history.append({"role": "bridge", "error": f"Invalid JSON response ({err}). Reply strictly matching the schema."})
            self._request()
            return
        self._on_failed(f"Invalid response: {err}")

    def _on_failed(self, detail):
        if (
            self.repair_attempted
            and self.history
            and self.history[-1].get("role") == "bridge"
            and "error" in self.history[-1]
        ):
            self.history.pop()
        self.repair_attempted = False
        self.streaming_index = None
        self.pending_code = None
        self._append_msg("Error", detail)
        self._set_running(False)
        self.save()

    def cancel(self):
        if self.executing_code:
            return
        self.continuation.stop()
        self.runtime.tasks.cancel_all()
        self.pending_code = None
        if self.runner.process is not None:
            self.runner.cancel()
        else:
            self._set_running(False)

    def shutdown(self):
        self.cancel()
        self.save()
        self.store.close()
