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


def _iter_pages(browser):
    for context in browser.contexts:
        for tab in context.pages:
            yield context, tab


def _find_sheet_page(browser, sid: str):
    for _context, tab in _iter_pages(browser):
        if _sheet_id_in_url(tab.url, sid):
            return tab
    return None


def _first_page(browser):
    for _context, tab in _iter_pages(browser):
        return tab
    return None


def _context_with_pages(browser):
    for context in browser.contexts:
        if context.pages:
            return context
    return None


def _browser_page_summary(browser) -> str:
    parts = []
    for index, context in enumerate(browser.contexts):
        urls = [tab.url or '' for tab in context.pages]
        parts.append(f'context[{index}]={len(urls)} tab(s)')
        for url in urls[:4]:
            parts.append(f'  - {url[:120]}')
    return '; '.join(parts) if parts else 'no Playwright contexts/pages'


def _wait_until(predicate, timeout: float = 12.0, interval: float = 0.2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def _browser_cdp_session(browser):
    return browser.new_browser_cdp_session()


def _enable_target_auto_attach(session) -> None:
    try:
        session.send(
            'Target.setAutoAttach',
            {
                'autoAttach': True,
                'waitForDebuggerOnStart': False,
                'flatten': True,
            },
        )
    except Exception:
        pass
    try:
        session.send('Target.setDiscoverTargets', {'discover': True})
    except Exception:
        pass


def _adopt_cdp_page_targets(browser) -> int:
    """Attach Playwright to existing Chrome page targets.

    Step 01 often leaves Playwright with ``context[0]=0 tab(s)`` even though
    Chrome shows ISMS/PEACE. Adopting via Target.attachToTarget exposes those
    tabs as controllable Playwright pages.
    """
    session = _browser_cdp_session(browser)
    _enable_target_auto_attach(session)
    try:
        result = session.send('Target.getTargets')
    except Exception:
        return 0

    attached = 0
    for info in result.get('targetInfos') or []:
        if info.get('type') != 'page':
            continue
        target_id = info.get('targetId')
        if not target_id:
            continue
        try:
            session.send(
                'Target.attachToTarget',
                {'targetId': target_id, 'flatten': True},
            )
            attached += 1
        except Exception:
            continue

    _wait_until(lambda: any(ctx.pages for ctx in browser.contexts), timeout=6.0)
    return attached


def _create_target_and_adopt(browser, url: str, sid: str):
    """Create a Chrome page target and wait until Playwright can control it."""
    before_ids = {id(tab) for _ctx, tab in _iter_pages(browser)}
    session = _browser_cdp_session(browser)
    _enable_target_auto_attach(session)

    created = session.send('Target.createTarget', {'url': url})
    target_id = (created or {}).get('targetId')
    if target_id:
        try:
            session.send(
                'Target.attachToTarget',
                {'targetId': target_id, 'flatten': True},
            )
        except Exception:
            pass

    def _found():
        for _ctx, tab in _iter_pages(browser):
            if id(tab) not in before_ids:
                return tab
            if _sheet_id_in_url(tab.url, sid):
                return tab
        return None

    return _wait_until(_found, timeout=15.0)


def _open_peace_page_with_playwright(browser, sid: str, url: str):
    """Open PEACE in a Playwright-controllable tab (same window; keep ISMS)."""
    _adopt_cdp_page_targets(browser)

    existing = _find_sheet_page(browser, sid)
    if existing is not None:
        try:
            existing.bring_to_front()
        except Exception:
            pass
        if not _sheet_id_in_url(existing.url, sid):
            existing.goto(url, wait_until='domcontentloaded', timeout=60000)
        return existing

    context = _context_with_pages(browser)
    new_page_error = None
    if context is not None:
        try:
            page = context.new_page()
            page.goto(url, wait_until='domcontentloaded', timeout=60000)
            return page
        except Exception as exc:
            new_page_error = exc

    page = _create_target_and_adopt(browser, url, sid)
    if page is not None:
        if not _sheet_id_in_url(page.url, sid) and not _is_google_sign_in(page.url):
            page.goto(url, wait_until='domcontentloaded', timeout=60000)
        return page

    # Re-adopt once more after createTarget — some Chromium builds bind late.
    _adopt_cdp_page_targets(browser)
    page = _find_sheet_page(browser, sid) or _first_page(browser)
    if page is not None:
        host = ''
        try:
            host = (urlsplit(page.url).hostname or '').lower()
        except Exception:
            host = ''
        if host != 'isms.gcihs.edu.gh':
            if not _sheet_id_in_url(page.url, sid):
                page.goto(url, wait_until='domcontentloaded', timeout=60000)
            return page

    detail = _browser_page_summary(browser)
    raise RuntimeError(
        'Playwright connected but could not control a PEACE tab. '
        'Close extra about:blank tabs, keep the Step 01 debugging window open with '
        f'ISMS signed in, then click Fetch and analyze again. ({detail})'
    ) from new_page_error


def _attach_sheet_page(playwright, sid: str, url: str):
    """Connect over CDP and return a Playwright page on the PEACE sheet."""
    browser = connect_over_cdp(playwright, timeout=20000)
    _adopt_cdp_page_targets(browser)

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

    # Fetch adopts existing Chrome tabs into Playwright, then opens/controls a
    # PEACE tab beside ISMS. Avoid Chrome /json/new as the primary path.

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
