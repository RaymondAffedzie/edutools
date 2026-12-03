"""Local saved links and normal browser-based download, never bypass access restrictions."""
from __future__ import annotations

import re
import tempfile
import time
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
# Suite-shared registry (Module A + Module B). Legacy path still migrated once.
REGISTRY = peace_registry.resolve_registry_path(BASE)
MAX_BYTES = 20 * 1024 * 1024

_SHEET_PATH_RE = re.compile(
    r'/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/|$)',
)


def _sheet_id_in_url(page_url: str, sid: str) -> bool:
    """True when URL points at this Google Sheet (including /u/0/d/… forms)."""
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
    # Fallback: id appears in the docs.google.com URL
    return sid in page_url


def _is_google_sign_in(page_url: str) -> bool:
    try:
        host = (urlsplit(page_url).hostname or '').lower()
    except Exception:
        return False
    return host in {'accounts.google.com', 'account.google.com'}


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


def _find_sheet_page(browser, sid: str):
    for context in browser.contexts:
        for tab in context.pages:
            if _sheet_id_in_url(tab.url, sid):
                return tab
    return None


def _browser_page_summary(browser) -> str:
    parts = []
    for index, context in enumerate(browser.contexts):
        urls = [tab.url or '' for tab in context.pages]
        parts.append(f'context[{index}]={len(urls)} tab(s)')
        for url in urls[:4]:
            parts.append(f'  - {url[:120]}')
    return '; '.join(parts) if parts else 'no Playwright contexts/pages'


def _wait_for_new_page(browser, before_ids: set[int], timeout: float = 12.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for context in browser.contexts:
            for tab in context.pages:
                if id(tab) not in before_ids:
                    return tab
        time.sleep(0.2)
    return None


def _ensure_default_context(browser):
    """Return a BrowserContext Playwright can open pages in."""
    if browser.contexts:
        return browser.contexts[0]
    # Rare: debugging browser has Chrome targets but no Playwright context yet.
    session = browser.new_browser_cdp_session()
    session.send('Target.createTarget', {'url': 'about:blank'})
    for _ in range(40):
        if browser.contexts and browser.contexts[0].pages:
            return browser.contexts[0]
        time.sleep(0.25)
    raise RuntimeError(
        'Playwright connected to the debugging browser but could not obtain a browser '
        'context. Close extra about:blank tabs, keep the Step 01 window window open, '
        'then click Fetch and analyze again.'
    )


def _open_peace_page_with_playwright(browser, sid: str, url: str):
    """Open PEACE in a Playwright-owned tab (same window; ISMS tab stays put).

    Chrome tabs created with /json/new are visible in the window but often never
    appear in Playwright's context.pages — that caused the about:blank loop.
    Creating the tab through Playwright (or CDP Target.createTarget while
    attached) keeps the page controllable for File → Download.
    """
    context = _ensure_default_context(browser)
    before_ids = {id(tab) for ctx in browser.contexts for tab in ctx.pages}
    new_page_error = None

    # 1) Preferred: BrowserContext.new_page() on the existing default context.
    try:
        page = context.new_page()
        page.goto(url, wait_until='domcontentloaded', timeout=60000)
        return page
    except Exception as exc:
        new_page_error = exc

    # 2) Fallback: CDP Target.createTarget while Playwright is attached.
    try:
        session = browser.new_browser_cdp_session()
        session.send('Target.createTarget', {'url': url})
    except Exception as exc:
        detail = _browser_page_summary(browser)
        raise RuntimeError(
            'Could not open a PEACE tab through Playwright. '
            f'Keep the Step 01 debugging window open and retry Fetch. ({detail})'
        ) from (new_page_error or exc)

    page = _wait_for_new_page(browser, before_ids, timeout=15.0)
    if page is None:
        # Target may have attached into an existing page list without a new id race;
        # re-scan by sheet URL.
        page = _find_sheet_page(browser, sid)
    if page is None:
        detail = _browser_page_summary(browser)
        raise RuntimeError(
            'Opened a PEACE target in the debugging browser, but Playwright did not '
            f'receive a controllable page. Retry Fetch once. ({detail})'
        ) from new_page_error

    if not _sheet_id_in_url(page.url, sid):
        page.goto(url, wait_until='domcontentloaded', timeout=60000)
    return page


def _attach_sheet_page(playwright, sid: str, url: str):
    """Connect over CDP and return a Playwright page on the PEACE sheet."""
    browser = connect_over_cdp(playwright, timeout=20000)
    page = _find_sheet_page(browser, sid)
    if page is not None:
        return browser, page

    page = _open_peace_page_with_playwright(browser, sid, url)
    if _is_google_sign_in(page.url):
        raise RuntimeError(
            'Google sign-in is required in the debugging browser. Finish signing in '
            'on the PEACE tab Playwright just opened, confirm the sheet loads, then '
            'click Fetch and analyze again.'
        )
    if not _sheet_id_in_url(page.url, sid):
        raise RuntimeError(
            'Could not open the PEACE Sheet URL in the debugging browser. '
            'Confirm the saved link still opens in Google Sheets, then retry Fetch.'
        )
    return browser, page


def open_sheet(sid):
    if not browser_connection_status()['connected']:
        raise RuntimeError('Launch the debugging browser in Step 01 first.')
    # Open a separate tab in the existing debugging window; never replace ISMS
    # and never start a second browser window.
    open_debug_tab(link_for(sid))


def fetch(sid):
    """Use standard Sheets Excel export through the dedicated browser account.
    A sign-in, permission error or blocked download stops the attempt; no fallback access route.
    """
    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    if not browser_connection_status()['connected']:
        raise RuntimeError('Launch the debugging browser in Step 01 first.')

    url = link_for(sid)

    # Do not open tabs via Chrome /json/new here — those tabs show in the window
    # but Playwright usually cannot control them (that caused the about:blank loop).
    # Fetch creates a Playwright-owned PEACE tab beside the existing ISMS tab.

    with sync_playwright() as playwright:
        _browser, page = _attach_sheet_page(playwright, sid, url)
        try:
            page.bring_to_front()
        except Exception:
            pass

        if not _sheet_id_in_url(page.url, sid):
            page.goto(url, wait_until='domcontentloaded', timeout=60000)

        if _is_google_sign_in(page.url):
            raise RuntimeError(
                'Google sign-in is required in the debugging browser. Finish signing in '
                'on the PEACE tab, confirm the sheet loads, then click Fetch and analyze again.'
            )
        if (
            urlsplit(page.url).hostname != 'docs.google.com'
            or not _sheet_id_in_url(page.url, sid)
        ):
            raise RuntimeError(
                'The PEACE Sheet did not finish loading in the debugging browser. '
                'Confirm you can see the sheet grid there, then click Fetch and analyze again.'
            )

        # Use the ordinary visible File > Download menu. If unavailable, stop;
        # never try an alternate export route around an administrator restriction.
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
                'Normal Google Sheets Excel download did not complete through the debugging '
                'browser. Confirm File → Download → Microsoft Excel works in that PEACE tab, '
                'keep the debugging window open, then click Fetch and analyze again.'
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
