"""Local saved links and normal browser-based download, never bypass access restrictions.

Fetch uses the same proven path as standalone GCIHS Module B:
connect_over_cdp → existing sheet tab or context.new_page() → File → Download.
"""
from __future__ import annotations

import re
import tempfile
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError, sync_playwright

import peace_connector
import peace_registry
from browser_manager import (
    browser_connection_status,
    connect_over_cdp,
    open_debug_tab,
)

BASE = Path(__file__).resolve().parent
REGISTRY = peace_registry.resolve_registry_path(BASE)
MAX_BYTES = 20 * 1024 * 1024

_SHEET_PATH_RE = re.compile(
    r'/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/|$)',
)


def _sheet_id_in_url(page_url: str, sid: str) -> bool:
    """True for normal and /u/N/d/ Google Sheets URLs."""
    if not page_url or not sid:
        return False
    try:
        parts = urlsplit(page_url)
    except Exception:
        return False
    if parts.hostname != 'docs.google.com':
        return False
    match = _SHEET_PATH_RE.search(parts.path or '')
    if match:
        return match.group(1) == sid
    return sid in page_url


def sheet_id(url):
    u = urlsplit((url or '').strip())
    m = re.fullmatch(
        r'/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/(?:edit|view))?/?',
        u.path,
    )
    if u.scheme != 'https' or u.netloc != 'docs.google.com' or not m:
        raise ValueError(
            'Paste the normal https://docs.google.com/spreadsheets/d/.../edit link.'
        )
    return m.group(1)


def link_for(sid):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', sid or ''):
        raise ValueError('Invalid spreadsheet ID.')
    return f'https://docs.google.com/spreadsheets/d/{sid}/edit'


def load_links():
    return peace_registry.load_registry(BASE)


def save_links(data):
    peace_registry.save_registry(data, BASE)
    global REGISTRY
    REGISTRY = peace_registry.resolve_registry_path(BASE)


def clean_label(name):
    name = ' '.join((name or '').split())
    if len(name) > 100:
        raise ValueError('Use a PEACE Sheet name of 100 characters or fewer.')
    return name


def register(url, name=''):
    sid = sheet_id(url)
    name = clean_label(name)
    data = load_links()
    item = data.setdefault(
        sid, {'url': link_for(sid), 'label': f'New PEACE Sheet · {sid[-8:]}'}
    )
    if name:
        item.update(custom_name=name, label=name)
    save_links(data)
    return sid


def rename(sid, name):
    name = clean_label(name)
    if not name:
        raise ValueError('Enter a name for the selected PEACE Sheet.')
    data = load_links()
    if sid not in data:
        raise ValueError('Select a saved PEACE Sheet first.')
    data[sid].update(custom_name=name, label=name)
    save_links(data)


def remember(sid, result):
    data = load_links()
    if sid not in data:
        raise ValueError('Register the sheet before fetching.')
    data[sid].update(
        {
            k: result[k]
            for k in ('class_name', 'subject_id', 'subject_name', 'academic_year', 'term')
        }
    )
    data[sid]['label'] = data[sid].get('custom_name') or (
        f"{result['class_name']} · {result['subject_id']} · "
        f"{result['academic_year']} T{result['term']}"
    )
    save_links(data)


def remove(sid):
    data = load_links()
    data.pop(sid, None)
    save_links(data)


def _context(browser):
    if not browser.contexts:
        raise RuntimeError(
            'No dedicated debugging browser session found. '
            'Use Step 01 to launch the debugging browser, then Fetch again.'
        )
    # Prefer a context that already has pages (ISMS tab).
    for context in browser.contexts:
        if context.pages:
            return context
    return browser.contexts[0]


def _page_for_sheet(context, sid: str, url: str):
    """Reuse a visible sheet tab if Playwright can see it; else open a new tab.

    This is the original GCIHS Module B behaviour. Do not open tabs with Chrome
    `/json/new` here — those often never appear in context.pages.
    """
    page = next((tab for tab in context.pages if _sheet_id_in_url(tab.url, sid)), None)
    if page is None:
        page = context.new_page()
    try:
        page.bring_to_front()
    except Exception:
        pass
    page.goto(url, wait_until='domcontentloaded', timeout=60000)
    try:
        page.bring_to_front()
    except Exception:
        pass
    return page


def open_sheet(sid):
    if not browser_connection_status()['connected']:
        raise RuntimeError('Launch the debugging browser in Step 01 first.')
    # Human sign-in helper only. Fetch does not depend on this tab.
    open_debug_tab(link_for(sid))


def fetch(sid):
    """Download PEACE as Excel through the dedicated debugging browser account."""
    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    if not browser_connection_status()['connected']:
        raise RuntimeError('Launch the debugging browser in Step 01 first.')

    url = link_for(sid)
    with sync_playwright() as playwright:
        browser = connect_over_cdp(playwright, timeout=20000)
        context = _context(browser)
        if not context.pages:
            raise RuntimeError(
                'The debugging browser has no Playwright-visible tabs. '
                'Close that browser window completely, click Step 01 Launch debugging '
                'browser again (so it starts with a real ISMS tab), sign in, then Fetch.'
            )
        page = _page_for_sheet(context, sid, url)
        if not _sheet_id_in_url(page.url, sid):
            raise RuntimeError(
                'Sign into Google in the dedicated browser window and verify access, '
                'then Fetch again.'
            )
        try:
            page.get_by_role('menuitem', name='File', exact=True).click(timeout=15000)
            page.get_by_role('menuitem', name=re.compile(r'^Download')).hover(timeout=10000)
            with page.expect_download(timeout=45000) as pending:
                page.get_by_role(
                    'menuitem', name=re.compile(r'Microsoft Excel', re.I)
                ).click(timeout=10000)
            download = pending.value
            with tempfile.TemporaryDirectory(prefix='peace_') as tmp:
                target = Path(tmp) / 'sheet.xlsx'
                download.save_as(str(target))
                if target.stat().st_size > MAX_BYTES:
                    raise ValueError('Download exceeds 20 MB.')
                data = target.read_bytes()
        except (Error, TimeoutError) as exc:
            raise RuntimeError(
                'Normal Google Sheets Excel download did not complete. '
                'Check sign-in, permissions, and File → Download → Microsoft Excel '
                'in the debugging browser, then Fetch again.'
            ) from exc

    result = peace_connector.analyze_download(None, BytesIO(data))
    for field in ('class_name', 'subject_id', 'academic_year', 'term'):
        if field in registered and registered[field] != result[field]:
            raise ValueError(
                'Saved sheet metadata has changed. Verify the new class/subject/term, '
                'remove this saved link and register it again if appropriate.'
            )
    result['download_method'] = 'browser'
    remember(sid, result)
    return result
