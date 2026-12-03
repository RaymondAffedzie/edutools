"""Shared PEACE Google Sheet link registry for the Classroom / PEACE / ISMS suite.

Both Module A (EduTools) and Module B (GCIHS Results Automation) should read and
write the same registry file so a sheet saved in one module appears in the other.

Resolution order:
1. PEACE_SHEETS_REGISTRY env var (explicit path)
2. Shared staff folder (~/.gcihs_staff or %LOCALAPPDATA%/GCIHS_Staff)
3. Migrate a legacy per-app my_peace_sheets.json into the shared folder on first use
"""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path


def shared_dir() -> Path:
    if platform.system().lower() == 'windows':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        return Path(base) / 'GCIHS_Staff'
    return Path.home() / '.gcihs_staff'


def shared_registry_path() -> Path:
    override = (os.environ.get('PEACE_SHEETS_REGISTRY') or '').strip()
    if override:
        return Path(override).expanduser()
    return shared_dir() / 'my_peace_sheets.json'


def legacy_registry_path(app_dir: Path) -> Path:
    return Path(app_dir) / 'my_peace_sheets.json'


def resolve_registry_path(app_dir: Path | None = None) -> Path:
    """Return the registry path to use for load/save (creates parent dirs as needed)."""
    target = shared_registry_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return target
    # One-time migrate from the app-local file if present
    if app_dir is not None:
        legacy = legacy_registry_path(app_dir)
        if legacy.exists() and legacy.is_file():
            try:
                data = json.loads(legacy.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    tmp = target.with_suffix('.tmp')
                    tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
                    tmp.replace(target)
            except Exception:
                pass
    return target


def load_registry(app_dir: Path | None = None) -> dict:
    path = resolve_registry_path(app_dir)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Saved PEACE links file is invalid.')
    return data


def save_registry(data: dict, app_dir: Path | None = None) -> Path:
    if not isinstance(data, dict):
        raise ValueError('Saved PEACE links must be a mapping.')
    path = resolve_registry_path(app_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    tmp.replace(path)
    return path


def registry_status(app_dir: Path | None = None) -> dict:
    path = resolve_registry_path(app_dir)
    links = {}
    try:
        links = load_registry(app_dir)
    except Exception as exc:
        return {
            'path': str(path),
            'exists': path.exists(),
            'count': 0,
            'error': str(exc),
            'shared': True,
        }
    return {
        'path': str(path),
        'exists': path.exists(),
        'count': len(links),
        'error': None,
        'shared': True,
    }
