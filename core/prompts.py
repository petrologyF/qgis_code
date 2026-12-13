"""Prompt history and favorites (plain JSON file, no Qt dependency)."""
import json
from pathlib import Path

MAX_RECENT = 50
MAX_FAVORITES = 50
MAX_PROMPT_CHARS = 4_000


class PromptLibrary:
    """Stores {"text", "favorite"} entries, newest first. Favorites are never pruned."""

    def __init__(self, path):
        self.path = Path(path)
        self.items = self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [
            {"text": str(d["text"]), "favorite": bool(d.get("favorite", False))}
            for d in data
            if isinstance(d, dict) and str(d.get("text", "")).strip()
        ]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")

    def _find(self, text):
        return next((i for i, d in enumerate(self.items) if d["text"] == text), None)

    def record(self, text):
        """Add a sent prompt to the history (moves it to the top if it exists)."""
        text = text.strip()[:MAX_PROMPT_CHARS]
        if not text:
            return
        idx = self._find(text)
        entry = self.items.pop(idx) if idx is not None else {"text": text, "favorite": False}
        self.items.insert(0, entry)
        recent = [d for d in self.items if not d["favorite"]]
        for extra in recent[MAX_RECENT:]:
            self.items.remove(extra)
        self._save()

    def set_favorite(self, text, favorite=True):
        text = text.strip()[:MAX_PROMPT_CHARS]
        if not text:
            return False
        if favorite and len(self.favorites()) >= MAX_FAVORITES and not self._is_favorite(text):
            raise ValueError(f"At most {MAX_FAVORITES} favorites.")
        idx = self._find(text)
        if idx is None:
            self.items.insert(0, {"text": text, "favorite": favorite})
        else:
            self.items[idx]["favorite"] = favorite
        self._save()
        return True

    def _is_favorite(self, text):
        idx = self._find(text)
        return idx is not None and self.items[idx]["favorite"]

    def remove(self, text):
        idx = self._find(text)
        if idx is not None:
            del self.items[idx]
            self._save()

    def favorites(self):
        return [d["text"] for d in self.items if d["favorite"]]

    def recent(self, limit=10):
        return [d["text"] for d in self.items if not d["favorite"]][:limit]
