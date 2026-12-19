"""Provider-independent long-term memory and skills (plain files, no Qt dependency).

Everything lives under one folder, so it survives session resets, provider switches
and model changes::

    <base>/memory.md          durable facts and user preferences (one "- " bullet each)
    <base>/skills/<name>.md   reusable procedures: "description: ..." line, blank line, body
"""
import re
from pathlib import Path

MAX_MEMORY_CHARS = 8_000
MAX_SKILL_CHARS = 20_000
_NAME_RE = re.compile(r"[^a-z0-9_\-]+")


def default_knowledge_dir():
    from qgis.core import QgsApplication

    return Path(QgsApplication.qgisSettingsDirPath()) / "qgis_code"


def _slug(name):
    slug = _NAME_RE.sub("-", str(name).strip().lower()).strip("-")
    if not slug:
        raise ValueError("Skill name must contain letters or digits.")
    return slug[:60]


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
        self.base.mkdir(parents=True, exist_ok=True)
        self.memory_path.write_text("".join(f"- {f}\n" for f in facts), encoding="utf-8", newline="\n")

    # ---- skills -------------------------------------------------------
    def save_skill(self, name, description, body):
        slug = _slug(name)
        body = str(body).strip()
        if not body:
            raise ValueError("Skill body is empty.")
        if len(body) > MAX_SKILL_CHARS:
            raise ValueError(f"Skill body exceeds {MAX_SKILL_CHARS} characters.")
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        text = f"description: {_one_line(description)}\n\n{body}\n"
        (self.skills_dir / f"{slug}.md").write_text(text, encoding="utf-8", newline="\n")
        return slug

    def _split(self, path):
        text = path.read_text(encoding="utf-8")
        head, _, body = text.partition("\n\n")
        desc = head[len("description:"):].strip() if head.startswith("description:") else ""
        return desc, (body if desc or head.startswith("description:") else text).strip()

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
            except OSError:
                continue
        return index
