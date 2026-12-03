"""Saved PEACE Google Sheet links for Classroom→PEACE automate mode."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
REGISTRY = BASE / 'my_peace_sheets.json'


def sheet_id(url: str) -> str:
    u = urlsplit((url or '').strip())
    m = re.fullmatch(r'/spreadsheets/d/([A-Za-z0-9_-]+)(?:/(?:edit|view))?/?', u.path)
    if u.scheme != 'https' or u.netloc != 'docs.google.com' or not m:
        raise ValueError(
            'Paste the normal https://docs.google.com/spreadsheets/d/.../edit link.'
        )
    return m.group(1)


def link_for(sid: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-]+', sid or ''):
        raise ValueError('Invalid spreadsheet ID.')
    return f'https://docs.google.com/spreadsheets/d/{sid}/edit'


def load_links() -> dict:
    if not REGISTRY.exists():
        return {}
    data = json.loads(REGISTRY.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Saved links file is invalid.')
    return data


def save_links(data: dict) -> None:
    tmp = REGISTRY.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    tmp.replace(REGISTRY)


def clean_label(name: str) -> str:
    name = ' '.join((name or '').split())
    if len(name) > 100:
        raise ValueError('Use a PEACE Sheet name of 100 characters or fewer.')
    return name


def register(url: str, name: str = '') -> str:
    sid = sheet_id(url)
    name = clean_label(name)
    data = load_links()
    item = data.setdefault(
        sid, {'url': link_for(sid), 'label': f'PEACE Sheet · {sid[-8:]}'}
    )
    if name:
        item.update(custom_name=name, label=name)
    save_links(data)
    return sid


def remove(sid: str) -> None:
    data = load_links()
    data.pop(sid, None)
    save_links(data)


def rename(sid: str, name: str) -> None:
    name = clean_label(name)
    if not name:
        raise ValueError('Enter a name for the selected PEACE Sheet.')
    data = load_links()
    if sid not in data:
        raise ValueError('Select a saved PEACE Sheet first.')
    data[sid].update(custom_name=name, label=name)
    save_links(data)
