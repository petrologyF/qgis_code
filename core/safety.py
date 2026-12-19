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
    "addMapLayer",
    "addMapLayers",
    "deleteFeatures",
    "deleteFeature",
    "truncate",
    "startEditing",
    "commitChanges",
    "rollBack",
    "changeAttributeValue",
    "changeAttributeValues",
    "changeGeometry",
    "addFeature",
    "addFeatures",
    "addAttribute",
    "addAttributes",
    "deleteAttribute",
    "deleteAttributes",
    "setRenderer",
    "setLabeling",
    "setLabelsEnabled",
    "setSubsetString",
    "setFileName",
    "setCrs",
    "setDataSource",
    "setName",
    "write",
    "clear",
    "removeLayer",
    "removeLayout",
    "removeLayoutItem",
}

_FILE_MUTATING_FUNCS = {"remove", "unlink", "rmdir", "rmtree", "rename", "replace", "makedirs", "write_text", "write_bytes"}
_EXEC_OR_SYS_CALLS = {"system", "startfile", "popen", "Popen", "run", "call", "check_output", "check_call"}
_OS_DANGEROUS_PREFIXES = ("exec", "spawn", "posix_spawn")
_OS_DANGEROUS_NAMES = _EXEC_OR_SYS_CALLS | _FILE_MUTATING_FUNCS | {
    "fork",
    "forkpty",
    "kill",
    "killpg",
    "fdopen",
    "truncate",
    "chmod",
    "chown",
    "symlink",
    "link",
}
_DANGEROUS_BUILTINS = {"eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr"}
_NETWORK_MODULES = {"urllib", "requests", "http", "socket", "ftplib", "smtplib", "webbrowser", "xmlrpc"}
# Modules whose mere import warrants confirmation (process control, native code, deserialisation).
_RISKY_MODULES = {
    "subprocess",
    "shutil",
    "ctypes",
    "importlib",
    "multiprocessing",
    "pickle",
    "marshal",
    "runpy",
    "builtins",
} | _NETWORK_MODULES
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


def _collect_aliases(tree):
    """Collect module and function import aliases across all scopes without overwriting."""
    module_aliases = {}  # local name -> set of module/symbol names
    imported_funcs = {}  # local name -> set of (top_module, original_name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                target = alias.name if alias.asname else alias.name.split(".")[0]
                module_aliases.setdefault(local, set()).add(target)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            top = node.module.split(".")[0]
            for alias in node.names:
                local = alias.asname or alias.name
                if alias.name != "*":
                    module_aliases.setdefault(local, set()).add(f"{node.module}.{alias.name}")
                if top in ("os", "subprocess", "builtins", "runpy"):
                    imported_funcs.setdefault(local, set()).add((top, alias.name))
    # Propagate simple variable aliases (e.g. f = open, op = io.open, b = builtins).
    assigns = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Name, ast.Attribute))
    ]
    for _ in range(4):
        changed = False
        for node in assigns:
            targets = _resolve_dotted_names(node.value, module_aliases)
            if not targets:
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bucket = module_aliases.setdefault(target.id, set())
                    before = len(bucket)
                    bucket.update(targets)
                    if len(bucket) != before:
                        changed = True
        if not changed:
            break
    return module_aliases, imported_funcs


def _resolve_dotted_names(node, module_aliases):
    """Return a set of possible dotted names for a Name or Attribute expression."""
    if isinstance(node, ast.Name):
        return module_aliases.get(node.id, {node.id})
    if isinstance(node, ast.Attribute):
        bases = _resolve_dotted_names(node.value, module_aliases)
        return {f"{base}.{node.attr}" for base in bases} if bases else set()
    return set()


def _adds_layers(tree, module_aliases):
    """Return True if the AST contains calls that add layers or run Processing."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in {"QgsVectorLayer", "QgsRasterLayer", "run_async"}:
            return True
        if isinstance(func, ast.Attribute):
            if func.attr in {"addMapLayer", "addMapLayers", "runAndLoadResults", "QgsVectorLayer", "QgsRasterLayer"}:
                return True
            if func.attr == "run":
                owners = _resolve_dotted_names(func.value, module_aliases)
                if any(o == "processing" or o.endswith(".processing") for o in owners):
                    return True
    return False


def _missing_layer_messages(tree, layer_names, module_aliases):
    """Return (errors, warnings) for mapLayersByName() calls referencing unknown layers."""
    if not layer_names:
        return [], []
    adds = _adds_layers(tree, module_aliases)
    errors = []
    warnings = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "mapLayersByName"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            target = node.args[0].value
            if target not in layer_names:
                matches = difflib.get_close_matches(target, layer_names, n=3, cutoff=0.5)
                hint = f" Closest layers: {', '.join(matches)}" if matches else ""
                msg = f"Layer '{target}' not found in current project.{hint}"
                if adds:
                    warnings.append(msg)
                else:
                    errors.append(msg)
    return errors, warnings


def preflight_warnings(code, known_layers=()):
    """Return non-fatal preflight warnings (e.g. mapLayersByName for layers added in the same script)."""
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError:
        return []
    module_aliases, _ = _collect_aliases(tree)
    layer_names = [name for name in known_layers if name]
    _, warnings = _missing_layer_messages(tree, layer_names, module_aliases)
    return warnings


def preflight_check(code, known_layers=()):
    """Run static compile + AST checks for common PyQGIS traps before execution."""
    hidden_err = check_hidden_chars(code)
    if hidden_err:
        return hidden_err
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError as exc:
        return f"SyntaxError at line {exc.lineno}: {exc.msg}"

    module_aliases, _ = _collect_aliases(tree)
    layer_names = [name for name in known_layers if name]
    errors, _ = _missing_layer_messages(tree, layer_names, module_aliases)
    if errors:
        return errors[0]

    for node in ast.walk(tree):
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


def _is_os_dangerous_attr(attr):
    return attr in _OS_DANGEROUS_NAMES or attr.startswith(_OS_DANGEROUS_PREFIXES)


_OPEN_TARGETS = {"open", "io.open", "builtins.open", "os.open"}


def _open_mode_is_risky(node, is_bound_path=False):
    """Return a reason string if an open() call writes or uses a dynamic mode, else ''."""
    mode_idx = 0 if is_bound_path else 1
    mode_node = node.args[mode_idx] if len(node.args) > mode_idx else None
    if mode_node is None:
        for kw in node.keywords:
            if kw.arg in ("mode", "flags"):
                mode_node = kw.value
                break
    if mode_node is None:
        return ""
    if isinstance(mode_node, ast.Constant):
        val = mode_node.value
        if isinstance(val, int) and not isinstance(val, bool):
            return "Writes file via open()" if val != 0 else ""
        mode = str(val)
        if any(m in mode for m in ("w", "a", "x", "+")):
            return "Writes file via open()"
        return ""
    return "Opens file with dynamic mode via open()"


def _import_security_reasons(node):
    reasons = []
    for alias in node.names:
        if alias.name.split(".")[0] in _RISKY_MODULES:
            reasons.append(f"Imports {alias.name}")
        if _is_risky_name(alias.name):
            reasons.append(f"Imports {alias.name}")
    return reasons


def _import_from_security_reasons(node):
    if not node.module:
        return []
    reasons = []
    top = node.module.split(".")[0]
    if top in _RISKY_MODULES:
        reasons.append(f"Imports from {node.module}")
    if _is_risky_name(node.module):
        reasons.append(f"Imports {node.module}")
    for alias in node.names:
        if _is_risky_name(alias.name):
            reasons.append(f"Imports {alias.name}")
        if alias.name == "*" and top in ({"os"} | _RISKY_MODULES):
            reasons.append(f"Wildcard import from {node.module}")
        if top == "os" and node.module == "os" and _is_os_dangerous_attr(alias.name):
            reasons.append(f"Imports {alias.name} from os")
    return reasons


def _attribute_security_reasons(node, module_aliases):
    reasons = []
    for owner in _resolve_dotted_names(node.value, module_aliases):
        top = owner.split(".")[0]
        if top == "os" and owner == "os" and _is_os_dangerous_attr(node.attr):
            reasons.append(f"Executes external command via os.{node.attr}()")
        elif top == "subprocess" and node.attr in _EXEC_OR_SYS_CALLS:
            reasons.append(f"Executes external command via subprocess.{node.attr}()")
        elif top == "builtins" and node.attr in _DANGEROUS_BUILTINS:
            reasons.append(f"Calls builtins.{node.attr}()")
    return reasons


def _call_security_reasons(node, module_aliases, imported_funcs):
    reasons = []
    func = node.func
    attr = func.attr if isinstance(func, ast.Attribute) else None
    name = func.id if isinstance(func, ast.Name) else None
    if name and name in imported_funcs:
        for top, orig in imported_funcs[name]:
            if orig == "*" or _is_os_dangerous_attr(orig):
                reasons.append(f"Calls {orig}() imported from {top}")
    if name and (name in _DANGEROUS_BUILTINS or _is_risky_name(name)):
        reasons.append(f"Calls {name}()")
    if attr and _is_risky_name(attr):
        reasons.append(f"Calls {attr}()")
    if attr in _FILE_MUTATING_FUNCS or name in _FILE_MUTATING_FUNCS:
        reasons.append(f"File mutation via {attr or name}()")
    call_names = _resolve_dotted_names(func, module_aliases)
    if call_names & _OPEN_TARGETS:
        open_reason = _open_mode_is_risky(node, is_bound_path=False)
        if open_reason:
            reasons.append(open_reason)
    elif attr == "open" or any(n == "Path.open" or n.endswith(".Path.open") for n in call_names):
        open_reason = _open_mode_is_risky(node, is_bound_path=isinstance(func, ast.Attribute))
        if open_reason:
            reasons.append(open_reason)
    return reasons


def _classify_security_risk_tree(tree, module_aliases=None, imported_funcs=None):
    """Return list of security risk reasons (OS, subprocess, network, file deletion/write, dynamic exec)."""
    if module_aliases is None or imported_funcs is None:
        module_aliases, imported_funcs = _collect_aliases(tree)
    reasons = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            reasons.extend(_import_security_reasons(node))
        elif isinstance(node, ast.ImportFrom):
            reasons.extend(_import_from_security_reasons(node))
        elif isinstance(node, ast.Attribute):
            reasons.extend(_attribute_security_reasons(node, module_aliases))
        elif isinstance(node, ast.Call):
            reasons.extend(_call_security_reasons(node, module_aliases, imported_funcs))
    return reasons


def _is_processing_owner(owners):
    return any(o == "processing" or o.endswith(".processing") for o in owners)


def _call_mutation_reasons(node, module_aliases):
    func = node.func
    if isinstance(func, ast.Name):
        return [f"Calls {func.id}()"] if func.id in _SIDE_EFFECT_HELPERS else []
    if not isinstance(func, ast.Attribute):
        return []
    if func.attr in _MUTATING_ATTRS or func.attr == "trigger":
        return [f"Calls {func.attr}()"]
    reasons = []
    owners = _resolve_dotted_names(func.value, module_aliases)
    is_instance = isinstance(func.value, ast.Call) and getattr(func.value.func, "attr", "") == "instance"
    if func.attr == "read" and ("project" in owners or is_instance):
        reasons.append("Opens another project")
    if func.attr in ("run", "runAndLoadResults") and _is_processing_owner(owners):
        first = node.args[0] if node.args else None
        algorithm = first.value if isinstance(first, ast.Constant) else None
        if algorithm not in _READ_ONLY_ALGORITHMS:
            reasons.append(f"Runs Processing: {algorithm or 'unknown algorithm'}")
    return reasons


def _classify_mutation_risk_tree(tree, module_aliases=None):
    """Return list of QGIS project/layer mutation reasons."""
    if module_aliases is None:
        module_aliases, _ = _collect_aliases(tree)
    reasons = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            reasons.extend(_call_mutation_reasons(node, module_aliases))
    return reasons


def classify_security_risk(code):
    """Classify security risks (OS, subprocess, network, file write/delete, dynamic exec)."""
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError:
        return ""
    reasons = _classify_security_risk_tree(tree)
    if not reasons:
        return ""
    return "; ".join(list(dict.fromkeys(reasons))[:3])


def classify_mutation_risk(code):
    """Classify QGIS project/layer/layout mutation risks."""
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError:
        return ""
    reasons = _classify_mutation_risk_tree(tree)
    if not reasons:
        return ""
    return "; ".join(list(dict.fromkeys(reasons))[:3])


def classify_code_risk(code):
    """Classify PyQGIS code into '' (read-only/safe) or a short risk description."""
    try:
        tree = ast.parse(code, "<qgis_code>", "exec")
    except SyntaxError:
        return "Invalid Python syntax"

    module_aliases, imported_funcs = _collect_aliases(tree)
    reasons = _classify_security_risk_tree(tree, module_aliases, imported_funcs)
    reasons.extend(_classify_mutation_risk_tree(tree, module_aliases))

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
