"""Async QProcess runner for Antigravity, Claude Code, and Codex CLI."""
import json
import os
from pathlib import Path

from qgis.PyQt.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from .protocol import InvalidResponse, build_system_prompt, make_stream, parse_response
from .providers import PROVIDERS, build_cli_invocation, missing_cli_message, resolve_command

ENV_CLEANUP = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "CLAUDECODE", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
    "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY",
    "PYTHONHOME", "PYTHONPATH",
)


def cli_environment(provider, api_key=""):
    env = QProcessEnvironment.systemEnvironment()
    for key in ENV_CLEANUP:
        env.remove(key)
    if api_key:
        env.insert(PROVIDERS[provider].api_key_env, api_key)
    return env


class AgentRunner(QObject):
    session_opened = pyqtSignal(str)
    progress = pyqtSignal(dict)
    completed = pyqtSignal(dict)
    usage_updated = pyqtSignal(dict)
    invalid_response = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, parent, workdir):
        super().__init__(parent)
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.process = None
        self.stream = None
        self.provider = "antigravity"
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.reported_session = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.cancel("Response timed out after 5 minutes"))

    def start(self, provider, executable, prompt, model="", session_id=None, resume=False,
              effort="", custom_prompt="", images=(), api_key="", web_search=False):
        if self.process is not None:
            raise RuntimeError("Agent process is already running")
        self.provider = provider
        self.stream = make_stream(provider)
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.reported_session = False

        args, stdin = build_cli_invocation(
            provider=provider,
            prompt=prompt,
            model=model,
            session_id=session_id,
            resume=resume,
            effort=effort,
            system_prompt=build_system_prompt(custom_prompt),
            workdir=self.workdir,
            images=images,
            api_key=api_key,
            web_search=web_search,
        )

        proc = QProcess(self)
        self.process = proc
        proc.setWorkingDirectory(str(self.workdir))
        proc.setProcessEnvironment(cli_environment(provider, api_key))
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.errorOccurred.connect(self._on_error)
        proc.finished.connect(self._on_finished)
        proc.started.connect(lambda: (proc.write(stdin), proc.closeWriteChannel()))
        cmd, prefix_args = resolve_command(provider, executable)
        proc.start(cmd, prefix_args + args)
        self.timer.start(300_000)

    def _on_stdout(self):
        chunk = bytes(self.process.readAllStandardOutput())
        self.stdout.extend(chunk)
        if len(self.stdout) > 2_000_000:
            self.cancel("Response exceeded 2 MB limit")
            return
        try:
            preview = self.stream.feed(chunk)
        except (ValueError, UnicodeError) as exc:
            self.cancel(f"Stream parse error: {exc}")
            return
        if self.stream.session_id and not self.reported_session:
            self.reported_session = True
            self.session_opened.emit(self.stream.session_id)
        self.progress.emit(preview)

    def _on_stderr(self):
        self.stderr.extend(bytes(self.process.readAllStandardError()))
        self.stderr = self.stderr[-16_000:]

    def _on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.process is not None:
            detail = self.process.errorString()
            self._release()
            self.failed.emit(missing_cli_message(self.provider, detail))

    def _on_finished(self, exit_code, exit_status):
        if self.process is None:
            return
        self._on_stdout()
        if self.process is None:
            return
        self._on_stderr()
        self._release()

        if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            detail = (self.stderr or self.stdout).decode("utf-8", errors="replace").strip()[-4000:]
            self.failed.emit(detail or f"{PROVIDERS[self.provider].label} exited with code {exit_code}")
            return

        try:
            self.stream.feed(b"", final=True)
            if self.stream.result is None:
                raise ValueError("Response ended before completion")
            if self.stream.session_id and not self.reported_session:
                self.reported_session = True
                self.session_opened.emit(self.stream.session_id)
            parsed = parse_response(json.dumps(self.stream.result))
        except InvalidResponse as exc:
            self.invalid_response.emit(str(exc))
            return
        except (ValueError, UnicodeError) as exc:
            self.failed.emit(str(exc))
            return

        if self.stream.context_usage:
            self.usage_updated.emit(self.stream.context_usage)
        self.completed.emit(parsed)

    def _release(self):
        self.timer.stop()
        proc, self.process = self.process, None
        proc.deleteLater()

    def cancel(self, reason="Stopped"):
        if self.process is None:
            return
        proc = self.process
        proc.blockSignals(True)
        proc.kill()
        proc.waitForFinished(1000)
        self._release()
        self.failed.emit(reason)
