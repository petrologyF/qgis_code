"""Pre-flight AST safety checks, risk classification, secret scrubbing, and traceback enrichment."""
import ast
import difflib
import re
import unicodedata

_BIDI_CATEGORIES = {"Cc", "Cf", "Cs", "Zl", "Zp"}
_ALLOWED_CONTROL = {"\n", "\r", "\t"}

_MUTATING_ATTRS = {
    "removeMapLayer",
    "removeMapLayers",
    "removeAllMapLayers",
    "deleteFeatures",
    "deleteFeature",
    "truncate",
    "startEditing",
    "commitChanges",
    "changeAttributeValue",
    "changeAttributeValues",
    "changeGeometry",
    "addFeature",
    "addFeatures",
    "write",
    "clear",
    "removeLayer",
    "removeLayout",
}

_FILE_MUTATING_FUNCS = {"remove", "unlink", "rmdir", "rmtree", "rename", "replace", "makedirs", "write_text", "write_bytes"}
_EXEC_OR_SYS_CALLS = {"system", "startfile", "popen", "Popen", "run", "call", "check_output", "check_call"}
_DANGEROUS_BUILTINS = {"eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr"}
_NETWORK_MODULES = {"urllib", "requests", "http", "socket", "ftplib", "smtplib", "webbrowser", "xmlrpc"}
# Modules whose mere import warrants confirmation (process control, native code, deserialisation).
_RISKY_MODULES = {"subprocess", "shutil", "ctypes", "importlib", "multiprocessing", "pickle", "marshal"} | _NETWORK_MODULES
# Qt and QGIS classes that start processes or use the network.
_RISKY_NAMES = ("QProcess", "QtNetwork", "QgsNetwork", "QgsBlockingNetworkRequest", "QgsFileDownloader", "QDesktopServices")
# Helpers that change what later sessions are told, or run Processing in the background.
_SIDE_EFFECT_HELPERS = {"remember", "forget", "save_skill", "run_async"}
# Processing algorithms that only read. Any other one may write files or download.
_READ_ONLY_ALGORITHMS = {"qgis_code:project_state", "qgis_code:validate_layer"}

_SECRET_PATTERNS = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"), r"\1[REDACTED]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"(://[^:/@\s]+:)[^@/\s]+(@)"), r"\1[REDACTED]\2"),
    (re.compile(r"(?i)(password|passwd|api_key|apikey|token|secret)\s*=\s*(['\"])((?:\\.|(?!\2)[^\\\n])+)\2"), r"\1=\2[REDACTED]\2"),
    (re.compile(r"(?i)(['\"]?(?:password|passwd|api_?key|access_token|token|secret)['\"]?\s*:\s*)(['\"])((?:\\.|(?!\2)[^\\\n])+)\2"), r"\1\2[REDACTED]\2"),
    (re.compile(r"(?i)\b((?:password|passwd|api_?key|access_token|token|secret)=)[^\s&'\";,\[]+"), r"\1[REDACTED]"),
)


def check_hidden_chars(code):
    """Return an error string if code contains hidden or bidirectional control characters."""
    for idx, ch in enumerate(code):
        if ch in _ALLOWED_CONTROL:
            continue
        if unicodedata.category(ch) in _BIDI_CATEGORIES:
            return f"Hidden or control Unicode character U+{ord(ch):04X} at offset {idx}"
    return ""


def preflight_check(code, known_layers=()):
    """Run static compile + AST checks for common PyQGIS traps before execution."""
    hidden_err = check_hidden_chars(code)
    if hidden_err:
        return hidden_err
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError as exc:
        return f"SyntaxError at line {exc.lineno}: {exc.msg}"

    layer_names = [name for name in known_layers if name]
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "mapLayersByName"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and layer_names
        ):
            target = node.args[0].value
            if target not in layer_names:
                matches = difflib.get_close_matches(target, layer_names, n=3, cutoff=0.5)
                hint = f" Closest layers: {', '.join(matches)}" if matches else ""
                return f"Layer '{target}' not found in current project.{hint}"

        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "QgsSpatialIndex"
            and node.args
            and isinstance(node.args[0], ast.List)
        ):
            return "QgsSpatialIndex([...]) does not accept a Python list; pass a feature iterator or call addFeature()."
    return ""


def _is_risky_name(name):
    return any(part.startswith(_RISKY_NAMES) for part in name.split("."))


def _qt_or_qgis_risk(node, module_aliases):
    """Return why a node has side effects specific to QGIS, or ""."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        names = [alias.name for alias in node.names] + [getattr(node, "module", None) or ""]
        found = next((n for n in names if _is_risky_name(n)), "")
        return f"Imports {found}" if found else ""
    if not isinstance(node, ast.Call):
        return ""
    func = node.func
    if isinstance(func, ast.Name):
        if func.id in _SIDE_EFFECT_HELPERS or _is_risky_name(func.id):
            return f"Calls {func.id}()"
        return ""
    if not isinstance(func, ast.Attribute):
        return ""
    owner = getattr(func.value, "id", "")
    owner = module_aliases.get(owner, owner)
    if _is_risky_name(func.attr) or func.attr == "trigger":
        return f"Calls {func.attr}()"
    # project.read() and QgsProject.instance().read() replace the open project.
    is_instance = isinstance(func.value, ast.Call) and getattr(func.value.func, "attr", "") == "instance"
    if func.attr == "read" and (owner == "project" or is_instance):
        return "Opens another project"
    if owner == "processing" and func.attr in ("run", "runAndLoadResults"):
        first = node.args[0] if node.args else None
        algorithm = first.value if isinstance(first, ast.Constant) else None
        if algorithm not in _READ_ONLY_ALGORITHMS:
            return f"Runs Processing: {algorithm or 'unknown algorithm'}"
    return ""


def classify_code_risk(code):
    """Classify PyQGIS code into '' (read-only/safe) or a short risk description."""
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError:
        return "Invalid Python syntax"

    reasons = []
    module_aliases = {}  # local name -> top-level module ("import os as o" -> {"o": "os"})
    imported_funcs = {}  # local name -> original name ("from os import system as s" -> {"s": "system"})
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module_aliases[alias.asname or alias.name.split(".")[0]] = alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.split(".")[0] in ("os", "subprocess"):
                for alias in node.names:
                    imported_funcs[alias.asname or alias.name] = alias.name

    for node in ast.walk(tree):
        reason = _qt_or_qgis_risk(node, module_aliases)
        if reason:
            reasons.append(reason)
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _RISKY_MODULES:
                    reasons.append(f"Imports {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in _RISKY_MODULES:
                reasons.append(f"Imports from {node.module}")
        elif isinstance(node, ast.Call):
            attr = node.func.attr if isinstance(node.func, ast.Attribute) else None
            name = node.func.id if isinstance(node.func, ast.Name) else None
            if name in imported_funcs and imported_funcs[name] in _EXEC_OR_SYS_CALLS | _FILE_MUTATING_FUNCS:
                reasons.append(f"Calls {imported_funcs[name]}() imported from os/subprocess")
            elif name in _DANGEROUS_BUILTINS:
                reasons.append(f"Calls {name}()")
            elif attr in _MUTATING_ATTRS:
                reasons.append(f"Calls {attr}()")
            elif attr in _FILE_MUTATING_FUNCS or name in _FILE_MUTATING_FUNCS:
                reasons.append(f"File mutation via {attr or name}()")
            elif attr in _EXEC_OR_SYS_CALLS and isinstance(node.func, ast.Attribute):
                val_id = getattr(node.func.value, "id", "")
                val_id = module_aliases.get(val_id, val_id)
                if val_id in ("os", "subprocess"):
                    reasons.append(f"Executes external command via {val_id}.{attr}()")
            elif name == "open" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value)
                if any(m in mode for m in ("w", "a", "x", "+")):
                    reasons.append("Writes file via open()")
            elif name == "open":
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        if any(m in str(kw.value.value) for m in ("w", "a", "x", "+")):
                            reasons.append("Writes file via open()")

    if not reasons:
        return ""
    deduped = list(dict.fromkeys(reasons))
    return "; ".join(deduped[:3])


def scrub_secrets(text):
    """Redact API keys, bearer tokens, and URI passwords from output text."""
    if not text:
        return text
    cleaned = text
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def enrich_traceback(tb_text, exc, extra_modules=()):
    """Filter traceback to <qgis_code> frames when possible and append recovery hints."""
    lines = tb_text.strip().splitlines()
    snippet_lines = []
    keep = False
    for line in lines:
        if 'File "<qgis_code>"' in line:
            keep = True
        if keep:
            snippet_lines.append(line)
    filtered = "\n".join(snippet_lines) if snippet_lines else tb_text.strip()

    hints = []
    if isinstance(exc, AttributeError):
        msg = str(exc)
        m = re.search(r"type object '([^']+)' has no attribute '([^']+)'", msg)
        if m:
            cls_name, attr_name = m.groups()
            for mod in extra_modules:
                cls = getattr(mod, cls_name, None)
                if cls is not None:
                    close = difflib.get_close_matches(attr_name, [a for a in dir(cls) if not a.startswith("_")], n=4, cutoff=0.5)
                    if close:
                        hints.append(f"Did you mean on {cls_name}: {', '.join(close)}?")
                    break
            hints.append("Note: QGIS/Qt6 uses scoped enums (e.g. Qt.ItemDataRole.UserRole, Qgis.MessageLevel.Info).")
    elif isinstance(exc, NameError):
        hints.append("Each run block has a fresh namespace; import required classes at the top of the block.")

    if hints:
        return filtered + "\n\nHint: " + " ".join(hints)
    return filtered
