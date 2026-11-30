"""Fetch an existing PEACE Google Sheet as Excel via CDP (optional).

Requires Playwright and a Chromium browser with remote debugging on :9222,
or launches one. Falls back to raising a clear error if unavailable — staff
can still upload a manual Excel export.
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


def ensure_debug_browser(open_url: str | None = None) -> dict:
    """Connect to CDP or launch a Chromium browser with remote debugging.

    When launching, optionally navigate to open_url so a visible window appears.
    """
    if cdp_available():
        return {'connected': True, 'launched': False, 'port': DEBUG_PORT}
    exe = _find_chrome()
    if not exe:
        raise RuntimeError(
            'No Chromium browser found for PEACE automation. '
            'Upload a PEACE Excel (.xlsx) export instead, or install Chrome/Edge.'
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    start_url = open_url or 'about:blank'
    args = [
        exe,
        f'--remote-debugging-port={DEBUG_PORT}',
        f'--user-data-dir={str(PROFILE_DIR)}',
        '--no-first-run',
        '--no-default-browser-check',
        '--new-window',
        start_url,
    ]
    # Keep stderr so launch failures are diagnosable
    log_f = open(_LAUNCH_LOG, 'ab', buffering=0)
    try:
        subprocess.Popen(
            args,
            stdout=log_f,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log_f.close()
        raise RuntimeError(f'Could not launch browser ({exe}): {exc}') from exc

    for _ in range(60):
        time.sleep(0.25)
        if cdp_available():
            return {'connected': True, 'launched': True, 'port': DEBUG_PORT}
    raise RuntimeError(
        'Started browser but CDP port did not become ready. '
        f'Check {_LAUNCH_LOG} or upload the PEACE Excel file manually.'
    )


def _connect_page(sid: str):
    """Return (playwright, browser, page) with the PEACE sheet tab focused."""
    from playwright.sync_api import sync_playwright

    url = link_for(sid)
    ensure_debug_browser(open_url=url)
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(CDP_URL, timeout=15000)
        if not browser.contexts:
            raise RuntimeError('No browser session found on the debugging port.')
        context = browser.contexts[0]
        page = next((t for t in context.pages if sid in (t.url or '')), None)
        if page is None:
            page = context.new_page()
        page.bring_to_front()
        page.goto(url, wait_until='domcontentloaded', timeout=45000)
        try:
            page.bring_to_front()
        except Exception:
            pass
        return pw, browser, page, url
    except Exception:
        pw.stop()
        raise


def open_peace_sheet(sid: str) -> dict:
    """Launch/focus the debugging browser and open the registered PEACE sheet."""
    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    try:
        from playwright.sync_api import Error, TimeoutError as PWTimeout
    except ImportError as exc:
        # Still launch Chrome even without Playwright so staff can sign in
        ensure_debug_browser(open_url=link_for(sid))
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser launched. Sign into Google, open the PEACE Sheet, '
                'then use Fetch. (Install Playwright for automatic Excel download.)'
            ),
        }

    pw = browser = None
    try:
        pw, browser, page, url = _connect_page(sid)
        host = urlsplit(page.url).hostname or ''
        path = urlsplit(page.url).path or ''
        on_sheet = host == 'docs.google.com' and path.startswith(f'/spreadsheets/d/{sid}/')
        if on_sheet:
            return {
                'opened': True,
                'signed_in': True,
                'message': 'PEACE Sheet is open in the debugging browser. Click Fetch via browser & preview.',
            }
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser opened. Sign into Google with your school account, '
                'confirm the PEACE Sheet loads, then click Fetch via browser & preview.'
            ),
        }
    except Exception as exc:
        # Launch-only fallback
        ensure_debug_browser(open_url=link_for(sid))
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                f'Debugging browser launched ({exc}). Sign into Google, open the sheet, '
                'then try Fetch again — or upload the Excel export.'
            ),
        }
    finally:
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass


def fetch_peace_xlsx(sid: str) -> bytes:
    """Download Microsoft Excel export of a registered PEACE sheet via the debugging browser."""
    try:
        from playwright.sync_api import Error, TimeoutError as PWTimeout
    except ImportError as exc:
        raise RuntimeError(
            'Playwright is not installed. Run: pip install playwright && playwright install chromium. '
            'Or upload a PEACE Excel (.xlsx) file manually.'
        ) from exc

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')

    pw = None
    try:
        pw, browser, page, url = _connect_page(sid)
        host = urlsplit(page.url).hostname or ''
        path = urlsplit(page.url).path or ''
        if host != 'docs.google.com' or not path.startswith(f'/spreadsheets/d/{sid}/'):
            try:
                page.bring_to_front()
            except Exception:
                pass
            raise RuntimeError(
                'Debugging browser is open — sign into Google and open the PEACE Sheet, '
                'then click Fetch again. Or upload a Microsoft Excel export instead.'
            )
        try:
            page.get_by_role('menuitem', name='File', exact=True).click(timeout=15000)
            page.get_by_role('menuitem', name=re.compile(r'^Download')).hover(timeout=10000)
            with page.expect_download(timeout=45000) as pending:
                page.get_by_role('menuitem', name=re.compile(r'Microsoft Excel', re.I)).click(timeout=10000)
            download = pending.value
            with tempfile.TemporaryDirectory(prefix='peace_') as tmp:
                target = Path(tmp) / 'sheet.xlsx'
                download.save_as(str(target))
                if target.stat().st_size > MAX_BYTES:
                    raise ValueError('Download exceeds 20 MB.')
                return target.read_bytes()
        except (Error, PWTimeout) as exc:
            raise RuntimeError(
                'Normal Google Sheets Excel download did not complete. '
                'Check sign-in and File > Download, or upload the Excel file manually.'
            ) from exc
    finally:
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass
