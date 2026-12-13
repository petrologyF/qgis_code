"""`@layer`, `@point`, `@area` mentions in the composer (pure Python, no QGIS import)."""
import re

SPECIAL_MENTIONS = ("point", "area")

_MENTION = re.compile(r'(?<![\w@])@(?:"([^"]+)"|([^\s@"、。，．,;:!?)）」』]+))')
_OPEN_TOKEN = re.compile(r'(?<![\w@])@("?)([^\s@"]*)$')


def quote_if_needed(name):
    return f'@"{name}"' if re.search(r"\s", name) else f"@{name}"


def current_mention_prefix(text_before_cursor):
    """Return (start_index, prefix) of the unfinished `@token` ending at the cursor, else None."""
    m = _OPEN_TOKEN.search(text_before_cursor)
    if m is None:
        return None
    return m.start(), m.group(2)


def find_mentions(text):
    """Names mentioned with `@`, in order and without duplicates (specials excluded)."""
    seen, out = set(), []
    for m in _MENTION.finditer(text):
        name = m.group(1) or m.group(2)
        if name.split("(")[0] in SPECIAL_MENTIONS or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def format_point(x, y, authid):
    return f"@point({x:.6f}, {y:.6f} {authid})"


def format_area(xmin, ymin, xmax, ymax, authid):
    return f"@area({xmin:.6f}, {ymin:.6f}, {xmax:.6f}, {ymax:.6f} {authid})"


def _lookup(name, infos):
    if name in infos:
        return infos[name]
    lowered = [v for k, v in infos.items() if k.casefold() == name.casefold()]
    return lowered[0] if len(lowered) == 1 else None


def build_context(text, infos):
    """Describe layers referenced via `@name`. `infos` maps layer name -> info dict.

    Info keys: id, kind, geometry, crs, count, fields (list). Unknown names are reported so the
    assistant does not guess.
    """
    lines = []
    for name in find_mentions(text):
        info = _lookup(name, infos)
        if info is None:
            lines.append(f"- @{name}: no layer with this name in the project")
            continue
        parts = [f'id={info["id"]}', info.get("kind", "")]
        if info.get("geometry"):
            parts.append(info["geometry"])
        if info.get("crs"):
            parts.append(info["crs"])
        if info.get("count") is not None:
            parts.append(f'{info["count"]} features')
        line = f'- @{name} = layer "{info.get("name", name)}" (' + ", ".join(p for p in parts if p) + ")"
        if info.get("fields"):
            line += " fields: " + ", ".join(info["fields"])
        lines.append(line)
    if not lines:
        return ""
    return "[Referenced layers]\n" + "\n".join(lines)
