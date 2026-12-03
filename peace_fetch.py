"""Fetch an existing PEACE Google Sheet as Excel via a visible debugging browser.

Reuses one Chromium debugging profile on :9222. Open / Fetch attach to that
session when it is already running instead of launching extra windows.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from peace_links import link_for, load_links

DEBUG_PORT = int(os.environ.get('PEACE_CDP_PORT', '9222'))
CDP_URL = f'http://127.0.0.1:{DEBUG_PORT}'
MAX_BYTES = 20 * 1024 * 1024
PROFILE_DIR = Path(__file__).resolve().parent / 'edutools_peace_debug_profile'
_LAUNCH_LOG = PROFILE_DIR / 'launch.log'


def cdp_available() -> bool:
    try:
        with urllib.request.urlopen(f'{CDP_URL}/json/version', timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_chrome() -> str | None:
    env = os.environ.get('CHROME_PATH') or os.environ.get('EDGE_PATH') or os.environ.get('BRAVE_PATH')
    if env and Path(env).exists():
        return env
    system = platform.system().lower()
    candidates = []
    if system == 'windows':
        candidates = [
            shutil.which('msedge'), shutil.which('chrome'),
            r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        ]
    elif system == 'darwin':
        candidates = [
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
            shutil.which('google-chrome'),
        ]
    else:
        candidates = [
            shutil.which('google-chrome'), shutil.which('chromium'),
            shutil.which('chromium-browser'), shutil.which('microsoft-edge'),
            '/usr/bin/google-chrome', '/usr/bin/chromium-browser',
            '/usr/local/bin/google-chrome',
        ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def _spawn_visible_chrome(open_url: str) -> dict:
    """Launch the dedicated debugging Chrome/Edge once (only when CDP is down)."""
    exe = _find_chrome()
    if not exe:
        raise RuntimeError(
            'No Chromium browser found for PEACE automation. '
            'Upload a PEACE Excel (.xlsx) export instead, or install Chrome/Edge.'
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    # Do NOT pass --new-window every time: a second launch with the same
    # user-data-dir opens another window. First launch opens the URL once.
    args = [
        exe,
        f'--remote-debugging-port={DEBUG_PORT}',
        f'--user-data-dir={str(PROFILE_DIR)}',
        '--no-first-run',
        '--no-default-browser-check',
        '--start-maximized',
        open_url or 'about:blank',
    ]
    log_f = open(_LAUNCH_LOG, 'ab', buffering=0)
    popen_kwargs: dict = {
        'stdout': log_f,
        'stderr': subprocess.STDOUT,
        'start_new_session': True,
    }
    if platform.system().lower() == 'windows':
        popen_kwargs['creationflags'] = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(
            subprocess, 'CREATE_NEW_PROCESS_GROUP', 0
        )
    try:
        subprocess.Popen(args, **popen_kwargs)
    except OSError as exc:
        log_f.close()
        raise RuntimeError(f'Could not launch browser ({exe}): {exc}') from exc

    for _ in range(60):
        time.sleep(0.25)
        if cdp_available():
            return {'connected': True, 'launched': True, 'port': DEBUG_PORT, 'exe': exe}
    raise RuntimeError(
        'Started browser but CDP port did not become ready. '
        f'Check {_LAUNCH_LOG} or upload the PEACE Excel file manually.'
    )


def ensure_debug_browser(open_url: str | None = None) -> dict:
    """Reuse an existing debugging browser; launch only if CDP is not up."""
    if cdp_available():
        return {'connected': True, 'launched': False, 'port': DEBUG_PORT}
    return _spawn_visible_chrome(open_url or 'about:blank')


def _focus_sheet_page(context, sid: str, url: str):
    """Reuse an existing tab for this sheet when possible; else open one tab."""
    page = next((t for t in context.pages if sid in (t.url or '')), None)
    if page is None:
        # Prefer an about:blank / new tab over spawning another OS window
        blank = next(
            (
                t for t in context.pages
                if (t.url or '') in ('', 'about:blank', 'chrome://newtab/')
            ),
            None,
        )
        page = blank or (context.pages[0] if context.pages else context.new_page())
    try:
        page.bring_to_front()
    except Exception:
        pass
    page.goto(url, wait_until='domcontentloaded', timeout=60000)
    try:
        page.bring_to_front()
        page.evaluate('window.focus()')
    except Exception:
        pass
    return page


def _playwright_open(sid: str, *, download: bool = False):
    """Attach to the single debugging browser and open (or download) the sheet."""
    from playwright.sync_api import sync_playwright, Error, TimeoutError as PWTimeout

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    url = link_for(sid)

    # Launch at most once; thereafter reuse CDP.
    ensure_debug_browser(open_url=url)

    pw = sync_playwright().start()
    try:
        if not cdp_available():
            # Rare race: launch reported success earlier but CDP dropped.
            ensure_debug_browser(open_url=url)
        if not cdp_available():
            raise RuntimeError(
                'Debugging browser is not reachable. Click Open in browser once, '
                'or upload a Microsoft Excel export instead.'
            )

        browser = pw.chromium.connect_over_cdp(CDP_URL, timeout=20000)
        if not browser.contexts:
            raise RuntimeError('No browser session found on the debugging port.')
        context = browser.contexts[0]
        page = _focus_sheet_page(context, sid, url)

        host = urlsplit(page.url).hostname or ''
        path = urlsplit(page.url).path or ''
        on_sheet = host == 'docs.google.com' and path.startswith(f'/spreadsheets/d/{sid}/')

        if not download:
            return {
                'pw': pw,
                'page': page,
                'on_sheet': on_sheet,
                'url': page.url,
            }

        if not on_sheet:
            try:
                page.bring_to_front()
            except Exception:
                pass
            raise RuntimeError(
                'Debugging browser is open. Sign into Google in that window, '
                'confirm the PEACE Sheet loads, then click Fetch again. '
                'Or upload a Microsoft Excel export instead.'
            )

        try:
            page.get_by_role('menuitem', name='File', exact=True).click(timeout=15000)
            page.get_by_role('menuitem', name=re.compile(r'^Download')).hover(timeout=10000)
            with page.expect_download(timeout=45000) as pending:
                page.get_by_role('menuitem', name=re.compile(r'Microsoft Excel', re.I)).click(
                    timeout=10000
                )
            download_item = pending.value
            with tempfile.TemporaryDirectory(prefix='peace_') as tmp:
                target = Path(tmp) / 'sheet.xlsx'
                download_item.save_as(str(target))
                if target.stat().st_size > MAX_BYTES:
                    raise ValueError('Download exceeds 20 MB.')
                data = target.read_bytes()
            return {'pw': pw, 'bytes': data}
        except (Error, PWTimeout) as exc:
            raise RuntimeError(
                'Normal Google Sheets Excel download did not complete. '
                'Check sign-in and File > Download, or upload the Excel file manually.'
            ) from exc
    except Exception:
        try:
            pw.stop()
        except Exception:
            pass
        raise


def open_peace_sheet(sid: str) -> dict:
    """Open/focus the PEACE sheet in the single debugging browser window."""
    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')

    try:
        result = _playwright_open(sid, download=False)
        on_sheet = result['on_sheet']
        try:
            result['pw'].stop()
        except Exception:
            pass
        if on_sheet:
            return {
                'opened': True,
                'signed_in': True,
                'message': (
                    'PEACE Sheet is open in the debugging browser. '
                    'Reuse that same window — then click Fetch via browser & preview.'
                ),
            }
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser opened (dedicated profile, not your normal Chrome). '
                'Sign into Google there, confirm the PEACE Sheet loads, '
                'then click Fetch via browser & preview. Do not open extra Chrome windows.'
            ),
        }
    except ImportError:
        ensure_debug_browser(open_url=link_for(sid))
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser launched. Sign into Google in that window, '
                'then use Fetch. (Install Playwright for automatic Excel download.)'
            ),
        }
    except Exception as exc:
        # Still try a single launch so staff can sign in manually
        try:
            ensure_debug_browser(open_url=link_for(sid))
        except Exception:
            pass
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                f'Could not fully automate the browser ({exc}). '
                'Use the existing debugging Chrome window if it opened, '
                'or upload the Excel export.'
            ),
        }


def fetch_peace_xlsx(sid: str) -> bytes:
    """Download Microsoft Excel export via the same debugging browser (no new window)."""
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            'Playwright is not installed. Run: pip install playwright && playwright install chromium. '
            'Or upload a PEACE Excel (.xlsx) file manually.'
        ) from exc

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')

    result = _playwright_open(sid, download=True)
    try:
        return result['bytes']
    finally:
        try:
            result['pw'].stop()
        except Exception:
            pass


def _activate_scoresheet_tab(page, sheet_title: str | None) -> None:
    """Best-effort click on the PEACE scoresheet bottom tab."""
    if not sheet_title:
        return
    try:
        tab = page.get_by_role('button', name=sheet_title)
        if tab.count():
            tab.first.click(timeout=3000)
            page.wait_for_timeout(500)
            return
    except Exception:
        pass
    try:
        # Bottom sheet bar often exposes the title as plain text
        loc = page.get_by_text(sheet_title, exact=True)
        if loc.count():
            loc.last.click(timeout=3000)
            page.wait_for_timeout(500)
    except Exception:
        pass


def _goto_a1(page, a1: str) -> None:
    """Select a Google Sheets cell via the name box (A1 notation)."""
    name_box = page.locator('#t-name-box')
    if not name_box.count():
        # Fallback: formula-bar adjacent name box variants
        name_box = page.locator('input#t-name-box, div#t-name-box')
    if not name_box.count():
        raise RuntimeError(
            'Could not find the Google Sheets name box. '
            'Click inside the grid once in the debugging browser, then try again.'
        )
    box = name_box.first
    box.click(timeout=5000)
    # Select-all then replace (works for input and contenteditable-like boxes)
    modifier = 'Meta' if platform.system().lower() == 'darwin' else 'Control'
    page.keyboard.press(f'{modifier}+a')
    page.keyboard.type(a1, delay=15)
    page.keyboard.press('Enter')
    page.wait_for_timeout(80)


def _type_cell_value(page, value) -> None:
    """Overwrite the active Google Sheets cell with value."""
    text = '' if value is None else str(value)
    # Start typing to replace selection; Escape first clears edit mode if stuck
    page.keyboard.press('Escape')
    page.wait_for_timeout(40)
    page.keyboard.type(text, delay=20)
    page.keyboard.press('Enter')
    page.wait_for_timeout(60)


def push_peace_plan_cells(sid: str, plan: dict) -> dict:
    """Write planned week tags, denominators, and scores into the live PEACE sheet.

    For staff who can edit assessment cells but do not own the workbook (Import/Replace
    is unavailable). Types only the cells from the populate plan via the debugging browser.
    """
    try:
        from playwright.sync_api import Error, TimeoutError as PWTimeout
    except ImportError as exc:
        raise RuntimeError(
            'Playwright is not installed. Download the populated xlsx and enter scores manually, '
            'or run: pip install playwright && playwright install chromium.'
        ) from exc

    from peace_official import iter_plan_cell_writes

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    if not plan or not plan.get('writable'):
        raise ValueError('Build a writable PEACE populate preview first.')

    writes = iter_plan_cell_writes(plan)
    if not writes:
        return {
            'pushed': True,
            'written': 0,
            'message': 'Nothing to write — planned cells already match the sheet.',
        }

    url = link_for(sid)
    ensure_debug_browser(open_url=url)
    sheet_title = (plan.get('meta') or {}).get('sheet_title')

    pw = None
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        if not cdp_available():
            raise RuntimeError('Debugging browser is not reachable. Click Open in browser first.')
        browser = pw.chromium.connect_over_cdp(CDP_URL, timeout=20000)
        if not browser.contexts:
            raise RuntimeError('No browser session found on the debugging port.')
        context = browser.contexts[0]
        page = _focus_sheet_page(context, sid, url)

        host = urlsplit(page.url).hostname or ''
        path = urlsplit(page.url).path or ''
        if host != 'docs.google.com' or not path.startswith(f'/spreadsheets/d/{sid}/'):
            try:
                page.bring_to_front()
            except Exception:
                pass
            raise RuntimeError(
                'Sign into Google in the debugging browser and open the PEACE Sheet, '
                'then try Apply & push online again.'
            )

        _activate_scoresheet_tab(page, sheet_title)
        # Focus the grid so name-box navigation works
        try:
            page.locator('#t-name-box').click(timeout=5000)
            page.keyboard.press('Escape')
        except Exception:
            page.mouse.click(400, 300)

        written = 0
        failures = []
        for item in writes:
            a1 = item['a1']
            try:
                _goto_a1(page, a1)
                _type_cell_value(page, item['value'])
                written += 1
            except (Error, PWTimeout, RuntimeError) as exc:
                failures.append(f'{a1}: {exc}')
                # Try to recover focus for the next cell
                try:
                    page.keyboard.press('Escape')
                except Exception:
                    pass
                if len(failures) >= 5:
                    break

        if failures and written == 0:
            raise RuntimeError(
                'Could not write any assessment cells in the live PEACE sheet. '
                'Confirm you can edit score cells in the debugging browser, '
                'or use Apply & download and enter scores manually. '
                f'First errors: {"; ".join(failures[:3])}'
            )
        if failures:
            return {
                'pushed': True,
                'written': written,
                'failed': len(failures),
                'message': (
                    f'Wrote {written} cell(s) into the live PEACE sheet; '
                    f'{len(failures)} failed (often protected cells). '
                    f'Check {failures[0]}. Review the sheet, then continue in Module B.'
                ),
            }
        return {
            'pushed': True,
            'written': written,
            'message': (
                f'Wrote {written} assessment cell(s) (week tags / denominators / scores) '
                'into the live PEACE sheet. Confirm values in the debugging browser, '
                'then continue in Module B.'
            ),
        }
    finally:
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass


# Back-compat alias — Import/Replace path removed for non-owner editors
def push_peace_xlsx(sid: str, xlsx_bytes: bytes = b'', filename: str = '', plan: dict | None = None) -> dict:
    if plan is None:
        raise RuntimeError(
            'Live push now types assessment cells only (you do not need sheet ownership). '
            'Rebuild the populate preview, then use Apply & push online.'
        )
    return push_peace_plan_cells(sid, plan)
