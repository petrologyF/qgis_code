"""Build deterministic QGIS plugin release ZIPs in dist/.

Standard library only. Writes:
- dist/qgis_code-<version>.zip
- dist/qgis_code.zip (identical copy)
"""
import configparser
import os
import shutil
import sys
import zipfile
from pathlib import Path

PLUGIN_NAME = "qgis_code"
INCLUDE_FILES = ("__init__.py", "plugin.py", "metadata.txt", "LICENSE", "README.md", "README.ja.md")
INCLUDE_DIRS = ("icons", "core", "client", "skills")
EXCLUDE_DIR_NAMES = {"__pycache__", ".git", ".github", "tests", "docs", "dist"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".zip"}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".svg", ".json", ".yml", ".yaml", ".ini", ".cfg"}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def read_version(repo_root: Path) -> str:
    """Read plugin version from metadata.txt."""
    cfg = configparser.ConfigParser()
    cfg.read(repo_root / "metadata.txt", encoding="utf-8")
    return cfg["general"]["version"].strip()


def collect_entries(repo_root: Path) -> list[tuple[str, Path]]:
    """Return sorted (archive_name, source_path) pairs for the plugin ZIP."""
    entries: list[tuple[str, Path]] = []
    for rel in INCLUDE_FILES:
        src = repo_root / rel
        if src.is_file():
            entries.append((f"{PLUGIN_NAME}/{rel}", src))

    for dir_name in INCLUDE_DIRS:
        base = repo_root / dir_name
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIR_NAMES and not d.startswith(".git"))
            for fname in sorted(files):
                if fname.startswith(".git") or fname == "pyproject.toml":
                    continue
                src = Path(root) / fname
                if src.suffix.lower() in EXCLUDE_SUFFIXES:
                    continue
                rel_posix = src.relative_to(repo_root).as_posix()
                entries.append((f"{PLUGIN_NAME}/{rel_posix}", src))

    entries.sort(key=lambda item: item[0])
    return entries


def _read_normalized_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return data


def build_zip(repo_root: Path | None = None, out_dir: Path | None = None) -> tuple[Path, Path]:
    """Build deterministic versioned and unversioned plugin ZIPs. Return both paths."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[1]
    dest_dir = Path(out_dir) if out_dir is not None else root / "dist"
    dest_dir.mkdir(parents=True, exist_ok=True)

    version = read_version(root)
    versioned_zip = dest_dir / f"{PLUGIN_NAME}-{version}.zip"
    unversioned_zip = dest_dir / f"{PLUGIN_NAME}.zip"

    entries = collect_entries(root)
    with zipfile.ZipFile(versioned_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, src in entries:
            info = zipfile.ZipInfo(arcname, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, _read_normalized_bytes(src))

    shutil.copyfile(versioned_zip, unversioned_zip)
    return versioned_zip, unversioned_zip


def main() -> int:
    versioned, unversioned = build_zip()
    print(f"Built {versioned}")
    print(f"Built {unversioned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
