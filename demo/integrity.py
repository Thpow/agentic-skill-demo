"""Integrity guard for the vendored example project.

example/CommonCare must stay byte-identical across runs: arms always work on
copies under runs/<id>/<arm>. build_manifest() snapshots sha256 of every file;
verify() reports drift. The manifest lives BESIDE the dir it covers:
example/CommonCare.manifest.json.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .paths import EXAMPLE_DIR

MANIFEST_PATH = EXAMPLE_DIR.parent / "CommonCare.manifest.json"
IGNORE = {"node_modules", "__pycache__", ".pytest_cache", ".git", "dist"}


def _iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE]
        for fn in filenames:
            p = Path(dirpath) / fn
            yield p.relative_to(root).as_posix(), p


def _hash(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest() -> dict:
    files = {rel: _hash(p) for rel, p in _iter_files(EXAMPLE_DIR)}
    data = {
        "file_count": len(files),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": dict(sorted(files.items())),
    }
    MANIFEST_PATH.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def verify() -> tuple[bool, list, list, list]:
    """-> (ok, changed, added, missing)"""
    if not MANIFEST_PATH.is_file():
        return False, [], [], ["<manifest missing — run install.py>"]
    want = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["files"]
    have = {rel: _hash(p) for rel, p in _iter_files(EXAMPLE_DIR)}
    changed = sorted(k for k in want if k in have and want[k] != have[k])
    added = sorted(k for k in have if k not in want)
    missing = sorted(k for k in want if k not in have)
    return not (changed or added or missing), changed, added, missing
