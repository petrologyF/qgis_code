"""Unified provider registry for Antigravity, Claude Code, and Codex CLI."""
import json
import os
import shutil
import subprocess  # nosec B404
from dataclasses import dataclass
from pathlib import Path

from .protocol import SCHEMA, encode_stream_user_message


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    binary: str
    extra_dirs: tuple
    api_key_env: str
    login_markers: tuple
    install_hint: str = ""


PROVIDERS = {
    "antigravity": ProviderSpec(
        id="antigravity",
        label="Antigravity",
        binary="agy",
        extra_dirs=(
            os.path.expandvars(r"%LOCALAPPDATA%\agy\bin"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\bin"),
            os.path.expanduser(r"~\.local\bin"),
        ),
        api_key_env="GEMINI_API_KEY",
        login_markers=("not logged in", "unauthenticated", "login required", "invalid api key"),
        install_hint="Install the Antigravity CLI (agy) and sign in.",
    ),
    "claude": ProviderSpec(
        id="claude",
        label="Claude Code",
        binary="claude",
        extra_dirs=(),
        api_key_env="ANTHROPIC_API_KEY",
        login_markers=("not logged in", "please run /login", "oauth token has expired", "authentication_error"),
        install_hint="Install it with: npm install -g @anthropic-ai/claude-code, then run: claude login",
    ),
    "codex": ProviderSpec(
        id="codex",
        label="Codex",
        binary="codex",
        extra_dirs=(
            "/Applications/ChatGPT.app/Contents/Resources",
            "/Applications/Codex.app/Contents/Resources",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\OpenAI\Codex\bin"),
        ),
        api_key_env="CODEX_API_KEY",
        login_markers=("not logged in", "401 unauthorized", "please log in", "codex login"),
        install_hint="Install it with: npm install -g @openai/codex, then run: codex login",
    ),
}

CLAUDE_MODELS = (
    ("Default", ""),
    ("Claude Opus 5.5", "claude-opus-5-5"),
    ("Claude Sonnet 5.5", "claude-sonnet-5-5"),
    ("Claude Haiku 5.5", "claude-haiku-5-5"),
    ("Claude Opus 4.6", "claude-opus-4-6"),
    ("Claude Sonnet 4.6", "claude-sonnet-4-6"),
)


def find_executable(provider):
    spec = PROVIDERS[provider]
    dirs = (*spec.extra_dirs, os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin")
    return shutil.which(spec.binary) or shutil.which(spec.binary, path=os.pathsep.join(dirs)) or spec.binary


def missing_cli_message(provider, detail=""):
    """Actionable error text for a CLI that could not be started."""
    spec = PROVIDERS[provider]
    parts = [f"Could not start {spec.label} ('{spec.binary}' was not found or cannot run)."]
    if detail:
        parts.append(f"Detail: {detail}")
    if spec.install_hint:
        parts.append(spec.install_hint)
    parts.append("If it is already installed, set its full path under Settings > " + spec.label + " > Executable.")
    return " ".join(parts)


def resolve_executable(provider, configured=""):
    """Resolve bare binary names or empty paths using extra_dirs so QProcess finds them in QGIS."""
    spec = PROVIDERS[provider]
    cleaned = (configured or "").strip()
    if not cleaned or cleaned == spec.binary:
        return find_executable(provider)
    return shutil.which(os.path.expanduser(cleaned)) or cleaned


_NPM_ENTRYPOINTS = {
    "claude": Path("@anthropic-ai") / "claude-code" / "cli.js",
    "codex": Path("@openai") / "codex" / "bin" / "codex.js",
}


def resolve_command(provider, configured=""):
    """Return (executable, prefix_args), bypassing Windows .cmd/.bat shims via node when possible."""
    exe = os.path.expanduser(resolve_executable(provider, configured))
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        entry_rel = _NPM_ENTRYPOINTS.get(provider)
        node_exe = shutil.which("node")
        if entry_rel is not None and node_exe:
            for base in dict.fromkeys((Path(exe).resolve().parent, Path(exe).parent)):
                entry = base / "node_modules" / entry_rel
                if entry.is_file():
                    return node_exe, [str(entry)]
    return exe, []


# agy runs its own tools without going through the plugin's approval modes. Deny them all for this
# session, so the only way to act is the Python the plugin shows and runs.
_AGY_SETTINGS = json.dumps({"permissions": {"allow": [], "deny": [
    f"{action}(*)"
    for action in ("write_file", "read_file", "command", "unsandboxed", "read_url", "execute_url", "mcp")
]}})


def _antigravity_invocation(prompt, model, session_id, resume, effort, system_prompt, images):
    # agy has no system prompt flag, so the instructions lead the first message.
    if not resume:
        prompt = f"<system_instructions>\n{system_prompt}\n</system_instructions>\n\n{prompt}"
    stdin = encode_stream_user_message(prompt, images, event_key="event").encode("utf-8")
    args = [
        "--output-format", "stream-json",
        "--input-format", "stream-json",
        "--json-schema", json.dumps(SCHEMA),
        "--disable-slash-commands",
        "--settings", _AGY_SETTINGS,
    ]
    if effort:
        args.extend(["--effort", effort])
    if model:
        args.extend(["--model", model])
    if resume and session_id:
        args.extend(["--resume", session_id])
    return args, stdin


def _codex_invocation(prompt, model, session_id, resume, effort, system_prompt, workdir, images, api_key, web_search):
    schema_path = Path(workdir) / "response-schema.json"
    schema_path.write_text(json.dumps(SCHEMA), encoding="utf-8")
    args = ["exec"] + (["resume"] if resume else [])
    for img in images:
        args.extend(["--image", str(img)])
    args.extend([
        "--json", "--skip-git-repo-check",
        "--output-schema", str(schema_path),
        "-c", 'sandbox_mode="read-only"',
        "-c", 'approval_policy="never"',
        "-c", 'web_search="live"' if web_search else 'web_search="disabled"',
        "-c", "developer_instructions=" + json.dumps(system_prompt),
        "-c", 'forced_login_method="api"' if api_key else 'forced_login_method="chatgpt"',
    ])
    if effort:
        args.extend(["-c", "model_reasoning_effort=" + json.dumps(effort)])
    if model:
        args.extend(["--model", model])
    if resume and session_id:
        args.append(session_id)
    args.append("-")  # read the prompt from stdin
    return args, prompt.encode("utf-8")


def _claude_invocation(prompt, model, session_id, resume, effort, system_prompt, images, web_search):
    args = [
        "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--json-schema", json.dumps(SCHEMA),
        "--setting-sources", "user",
        "--settings", json.dumps({"disableAllHooks": True}),
        "--system-prompt", system_prompt,
        "--tools", "WebSearch,WebFetch" if web_search else "",
        "--disable-slash-commands",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
    ]
    if web_search:
        args.extend(["--permission-mode", "dontAsk", "--allowedTools", "WebSearch", "WebFetch"])
    else:
        args.extend(["--disallowedTools", "WebSearch", "WebFetch"])
    if images:
        # Images can only be sent as a structured message.
        args.extend(["--input-format", "stream-json"])
        stdin = encode_stream_user_message(prompt, images, event_key="type").encode("utf-8")
    else:
        stdin = prompt.encode("utf-8")
    if effort:
        args.extend(["--effort", effort])
    if session_id:
        args.extend(["--resume" if resume else "--session-id", session_id])
    if model:
        args.extend(["--model", model])
    return args, stdin


def build_cli_invocation(
    provider,
    prompt,
    model="",
    session_id=None,
    resume=False,
    effort="",
    system_prompt="",
    workdir=None,
    images=(),
    api_key="",
    web_search=False,
):
    """Return (args, stdin_bytes) for the given provider."""
    model = model.strip()
    if provider == "antigravity":
        return _antigravity_invocation(prompt, model, session_id, resume, effort, system_prompt, images)
    if provider == "codex":
        return _codex_invocation(
            prompt, model, session_id, resume, effort, system_prompt, workdir, images, api_key, web_search
        )
    return _claude_invocation(prompt, model, session_id, resume, effort, system_prompt, images, web_search)


def list_models(provider, executable):
    """Return [(label, model_id), ...] for the provider, starting with Default."""
    if provider == "claude":
        return list(CLAUDE_MODELS)
    exe = resolve_executable(provider, executable)
    try:
        if provider == "antigravity":
            res = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=15, check=True)  # nosec B603
            rows = [("Default", "")]
            for line in res.stdout.splitlines():
                if "\t" in line:
                    mid, _, label = line.partition("\t")
                    if mid.strip():
                        rows.append((label.strip() or mid.strip(), mid.strip()))
            return rows
        if provider == "codex":
            res = subprocess.run([exe, "debug", "models"], capture_output=True, text=True, timeout=10, check=True)  # nosec B603
            catalog = json.loads(res.stdout)
            rows = [("Default", "")]
            for entry in sorted(catalog.get("models", []), key=lambda e: e.get("priority", 0)):
                if entry.get("visibility") == "list":
                    rows.append((entry.get("display_name") or entry["slug"], entry["slug"]))
            return rows
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    return [("Default", "")]
