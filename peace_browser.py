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
    activate_debug_target,
    browser_connection_status,
    connect_over_cdp,
    list_debug_targets,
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


def _is_isms_url(page_url: str) -> bool:
    try:
        return (urlsplit(page_url).hostname or '').lower() == 'isms.gcihs.edu.gh'
    except Exception:
        return False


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


def _cdp_targets_for_sheet(sid: str) -> list[dict]:
    return [
        target
        for target in list_debug_targets()
        if target.get('type') == 'page'
        and _sheet_id_in_url(target.get('url') or '', sid)
    ]


def _cdp_sign_in_targets() -> list[dict]:
    return [
        target
        for target in list_debug_targets()
        if target.get('type') == 'page'
        and _is_google_sign_in(target.get('url') or '')
    ]


def _wait_for_cdp_sheet_or_signin(sid: str, timeout: float = 20.0) -> str:
    """Wait until Chrome lists the sheet tab (or a Google sign-in tab)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _cdp_targets_for_sheet(sid):
            return 'sheet'
        if _cdp_sign_in_targets():
            return 'signin'
        time.sleep(0.25)
    return 'missing'


def _find_sheet_page(browser, sid: str):
    for context in browser.contexts:
        for tab in context.pages:
            if _sheet_id_in_url(tab.url, sid):
                return tab
    return None


def _find_navigable_page(browser):
    """Pick a tab we can navigate to PEACE without wiping the ISMS session tab."""
    blanks = []
    others = []
    for context in browser.contexts:
        for tab in context.pages:
            url = tab.url or ''
            if _is_isms_url(url):
                continue
            if url in ('', 'about:blank', 'chrome://newtab/') or url.startswith('chrome://new-tab'):
                blanks.append(tab)
            else:
                others.append(tab)
    if blanks:
        return blanks[0]
    if others:
        return others[0]
    return None


def _attach_sheet_page(playwright, sid: str, url: str):
    """Connect over CDP and obtain a Playwright page for this PEACE sheet.

    Tabs opened through Chrome's /json/new endpoint often do not appear on an
    already-attached Playwright BrowserContext. We therefore:
    1) ensure the tab exists in /json/list,
    2) connect (or reconnect) over CDP,
    3) search every context for the sheet URL,
    4) if needed, navigate a non-ISMS tab to the sheet.
    """
    browser = connect_over_cdp(playwright, timeout=20000)
    page = _find_sheet_page(browser, sid)
    if page is not None:
        return browser, page

    # Reconnect so Playwright rediscovers targets created via /json/new.
    try:
        browser.close()
    except Exception:
        pass
    browser = connect_over_cdp(playwright, timeout=20000)
    page = _find_sheet_page(browser, sid)
    if page is not None:
        return browser, page

    # Automation fallback: open a blank tab, reconnect, navigate it to PEACE.
    open_debug_tab('about:blank')
    time.sleep(0.4)
    try:
        browser.close()
    except Exception:
        pass
    browser = connect_over_cdp(playwright, timeout=20000)
    page = _find_navigable_page(browser)
    if page is None:
        raise RuntimeError(
            'Playwright attached to the debugging browser but found no usable tab. '
            'Keep the Step 01 debugging window open (with ISMS signed in), then click '
            'Fetch and analyze again.'
        )
    page.goto(url, wait_until='domcontentloaded', timeout=60000)
    if not _sheet_id_in_url(page.url, sid):
        if _is_google_sign_in(page.url):
            raise RuntimeError(
                'Google sign-in is required in the debugging browser. Finish signing in '
                'on that PEACE tab, confirm the sheet loads, then click Fetch and analyze again.'
            )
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

    # Ensure Chrome itself has a PEACE (or sign-in) target before Playwright attaches.
    existing = _cdp_targets_for_sheet(sid)
    if existing:
        activate_debug_target(existing[0].get('id') or '')
    else:
        open_debug_tab(url)
        state = _wait_for_cdp_sheet_or_signin(sid, timeout=20.0)
        if state == 'signin':
            raise RuntimeError(
                'Google sign-in is required in the debugging browser. Finish signing in '
                'on the PEACE tab, confirm the sheet loads, then click Fetch and analyze again.'
            )
        if state == 'missing':
            # Tab may exist under an unexpected URL; still try Playwright attach/navigate.
            pass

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
