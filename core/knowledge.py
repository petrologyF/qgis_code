"""Provider-independent long-term memory and skills (plain files, no Qt dependency).

Everything lives under one folder, so it survives session resets, provider switches
and model changes::

    <base>/memory.md          durable facts and user preferences (one "- " bullet each)
    <base>/skills/<name>.md   reusable procedures: "description: ..." line, blank line, body
"""
import hashlib
import os
import re
import tempfile
from pathlib import Path

from .constants import MAX_MEMORY_CHARS, MAX_SKILL_CHARS
from .logging_util import log_warning
_NAME_RE = re.compile(r"[^a-z0-9_\-]+")


def default_knowledge_dir():
    from qgis.core import QgsApplication

    return Path(QgsApplication.qgisSettingsDirPath()) / "qgis_code"


def _slug(name):
    raw = str(name).strip()
    slug = _NAME_RE.sub("-", raw.lower()).strip("-")
    if not slug:
        if not raw:
            raise ValueError("Skill name must not be empty.")
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
        return f"skill-{digest}"
    if len(slug) > 60:
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
        return f"{slug[:51]}-{digest}"
    return slug


def _atomic_write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _one_line(text):
    return " ".join(str(text).split())


class Knowledge:
    def __init__(self, base_dir):
        self.base = Path(base_dir)
        self.memory_path = self.base / "memory.md"
        self.skills_dir = self.base / "skills"

    # ---- memory -------------------------------------------------------
    def read_memory(self):
        try:
            return self.memory_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _facts(self):
        return [ln[2:].strip() for ln in self.read_memory().splitlines() if ln.startswith("- ")]

    def remember(self, fact):
        """Append one fact (deduplicated). Returns the stored text, or "" if it was already known."""
        fact = _one_line(fact)
        if not fact:
            raise ValueError("Nothing to remember.")
        if len(f"- {fact}") > MAX_MEMORY_CHARS:
            raise ValueError(f"Fact exceeds {MAX_MEMORY_CHARS} characters.")
        facts = self._facts()
        if fact in facts:
            return ""
        facts.append(fact)
        self._write_facts(facts)
        return fact

    def forget(self, text):
        """Remove every fact containing ``text`` (case-insensitive). Returns the number removed."""
        needle = _one_line(text).casefold()
        if not needle:
            return 0
        facts = self._facts()
        kept = [f for f in facts if needle not in f.casefold()]
        if len(kept) != len(facts):
            self._write_facts(kept)
        return len(facts) - len(kept)

    def _write_facts(self, facts):
        # Keep the newest facts when the file outgrows the budget sent with every prompt.
        while facts and len("\n".join(f"- {f}" for f in facts)) > MAX_MEMORY_CHARS:
            facts.pop(0)
        _atomic_write_text(self.memory_path, "".join(f"- {f}\n" for f in facts))

    # ---- skills -------------------------------------------------------
    def _read_skill_name(self, path):
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        head, _, _ = text.partition("\n\n")
        for line in head.splitlines():
            if line.startswith("name:"):
                return line[len("name:"):].strip()
        return None

    def save_skill(self, name, description, body):
        clean_name = _one_line(name)
        slug = _slug(clean_name)
        body = str(body).replace("\r\n", "\n").strip()
        if not body:
            raise ValueError("Skill body is empty.")
        if len(body) > MAX_SKILL_CHARS:
            raise ValueError(f"Skill body exceeds {MAX_SKILL_CHARS} characters.")
        path = self.skills_dir / f"{slug}.md"
        if path.is_file():
            existing_name = self._read_skill_name(path)
            if existing_name is not None and existing_name != clean_name:
                raise ValueError(
                    f"Skill slug '{slug}' is already used by '{existing_name}'; cannot overwrite with '{clean_name}'."
                )
        text = f"name: {clean_name}\ndescription: {_one_line(description)}\n\n{body}\n"
        _atomic_write_text(path, text)
        return slug

    def _split(self, path):
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        head, _, body = text.partition("\n\n")
        desc = ""
        has_header = False
        for line in head.splitlines():
            if line.startswith("name:"):
                has_header = True
            elif line.startswith("description:"):
                desc = line[len("description:"):].strip()
                has_header = True
        return desc, (body if has_header else text).strip()

    def load_skill(self, name):
        path = self.skills_dir / f"{_slug(name)}.md"
        if not path.is_file():
            raise KeyError(f"Skill '{name}' not found. Available: {', '.join(self.skill_names()) or '(none)'}")
        return self._split(path)[1]

    def delete_skill(self, name):
        path = self.skills_dir / f"{_slug(name)}.md"
        if path.is_file():
            path.unlink()
            return True
        return False

    def skill_names(self):
        if not self.skills_dir.is_dir():
            return []
        return sorted(p.stem for p in self.skills_dir.glob("*.md"))

    def skills_index(self):
        """[{"name", "description"}, ...] sent with the first prompt so any model can pick a skill."""
        index = []
        for name in self.skill_names():
            try:
                index.append({"name": name, "description": self._split(self.skills_dir / f"{name}.md")[0]})
            except OSError as exc:
                log_warning(f"Failed to read skill '{name}': {exc}")
                continue
        return index
