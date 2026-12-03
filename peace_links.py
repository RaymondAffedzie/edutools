"""Saved PEACE Google Sheet links for Classroom→PEACE automate mode.

Uses the suite-wide shared registry (see peace_registry.py) so Module B sees
the same saved links.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import peace_registry

BASE = Path(__file__).resolve().parent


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


def registry_path() -> Path:
    return peace_registry.resolve_registry_path(BASE)


def load_links() -> dict:
    return peace_registry.load_registry(BASE)


def save_links(data: dict) -> None:
    peace_registry.save_registry(data, BASE)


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
