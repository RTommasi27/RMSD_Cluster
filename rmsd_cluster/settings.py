"""Persistent user settings for RMSD_Cluster (recent paths, etc.)."""

import json
from pathlib import Path
from typing import Optional

_SETTINGS_DIR = Path.home() / ".rmsd_cluster"
_SETTINGS_FILE = _SETTINGS_DIR / "settings.json"
_MAX_RECENT = 5


def _load() -> dict:
    try:
        return json.loads(_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        _SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        _SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass  # never crash the GUI over settings I/O


def _add_to_recent(key: str, path: str) -> None:
    path = str(Path(path))  # normalize separators
    data = _load()
    recent: list = data.get(key, [])
    if path in recent:
        recent.remove(path)
    recent.insert(0, path)
    data[key] = recent[:_MAX_RECENT]
    _save(data)


def add_recent(key: str, path: str) -> None:
    """Store a recently used path (or ';'-joined path set) under *key*."""
    _add_to_recent(key, path)


def get_recent(key: str) -> list:
    """Return recent entries for *key*, filtering out entries whose first path
    no longer exists (handles both single paths and '; '-joined DCD sets)."""
    result = []
    for p in _load().get(key, []):
        first = p.split(";")[0].strip()
        if Path(first).exists():
            result.append(p)
    return result


def get_recent_dir(key: str) -> str:
    """Return the most recently used directory for *key*, or ''.

    For file keys (psf, dcd, matrix): returns the parent directory of the
    most recent file.  For directory keys (outdir): returns the path itself.
    """
    recent = get_recent(key)
    if not recent:
        return ""
    first = recent[0].split(";")[0].strip()
    p = Path(first)
    candidate = p if p.is_dir() else p.parent
    return str(candidate) if candidate.exists() else ""


# --- Public API ---

def add_recent_input_dir(path: str) -> None:
    """Record a directory used when browsing for input files."""
    _add_to_recent("input_dirs", path)


def add_recent_output_dir(path: str) -> None:
    """Record a directory used as the output location."""
    _add_to_recent("output_dirs", path)


def get_recent_input_dirs() -> list:
    """Return up to 5 recent input directories, most-recent first."""
    return get_recent("input_dirs")


def get_recent_output_dirs() -> list:
    """Return up to 5 recent output directories, most-recent first."""
    return get_recent("output_dirs")


def save_window_geometry(geometry: str) -> None:
    """Persist the window geometry string (e.g. '1200x860+120+40')."""
    data = _load()
    data["window_geometry"] = geometry
    _save(data)


def get_window_geometry() -> Optional[str]:
    """Return the last saved window geometry string, or None."""
    return _load().get("window_geometry")
