"""Fetch an existing PEACE Google Sheet as Excel via a visible debugging browser.

Uses Playwright persistent Chrome (headless=False) so staff always get a real
window. Falls back to CDP on :9222 when already running. Staff can still upload
a manual Excel export if browser automation is unavailable.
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
    """Force-launch a visible Chrome/Edge window with our debugging profile."""
    exe = _find_chrome()
    if not exe:
        raise RuntimeError(
            'No Chromium browser found for PEACE automation. '
            'Upload a PEACE Excel (.xlsx) export instead, or install Chrome/Edge.'
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f'--remote-debugging-port={DEBUG_PORT}',
        f'--user-data-dir={str(PROFILE_DIR)}',
        '--no-first-run',
        '--no-default-browser-check',
        '--new-window',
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
        # Detach so the Flask process does not keep the window hidden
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


def ensure_debug_browser(open_url: str | None = None, *, force_visible: bool = False) -> dict:
    """Ensure a debugging browser is available.

    When force_visible=True (Open / Fetch), always spawn/focus a visible window
    with the PEACE URL instead of silently attaching to a stale CDP session.
    """
    url = open_url or 'about:blank'
    if force_visible:
        # Always try to open a visible window with the target URL.
        # If Chrome already owns the profile, this typically focuses it / opens a window.
        try:
            return _spawn_visible_chrome(url)
        except RuntimeError:
            if cdp_available():
                return {'connected': True, 'launched': False, 'port': DEBUG_PORT}
            raise
    if cdp_available():
        return {'connected': True, 'launched': False, 'port': DEBUG_PORT}
    return _spawn_visible_chrome(url)


def _playwright_open(sid: str, *, download: bool = False):
    """Open the PEACE sheet in a visible browser; optionally download Excel."""
    from playwright.sync_api import sync_playwright, Error, TimeoutError as PWTimeout

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    url = link_for(sid)

    ensure_debug_browser(open_url=url, force_visible=True)

    pw = sync_playwright().start()
    browser = page = None
    try:
        # Prefer attaching to the Chrome we just launched (real UI).
        if cdp_available():
            browser = pw.chromium.connect_over_cdp(CDP_URL, timeout=20000)
            if not browser.contexts:
                raise RuntimeError('No browser session found on the debugging port.')
            context = browser.contexts[0]
            page = next((t for t in context.pages if sid in (t.url or '')), None)
            if page is None:
                page = context.new_page()
        else:
            # Last resort: Playwright-owned visible Chromium
            context = pw.chromium.launch_persistent_context(
                str(PROFILE_DIR / 'pw_profile'),
                headless=False,
                channel='chrome' if _find_chrome() else None,
                args=['--start-maximized'],
                no_viewport=True,
            )
            page = context.pages[0] if context.pages else context.new_page()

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
                'A debugging browser window should be open (separate from your normal Chrome). '
                'Sign into Google there, confirm the PEACE Sheet loads, then click Fetch again. '
                'Or upload a Microsoft Excel export instead.'
            )

        try:
            page.get_by_role('menuitem', name='File', exact=True).click(timeout=15000)
            page.get_by_role('menuitem', name=re.compile(r'^Download')).hover(timeout=10000)
            with page.expect_download(timeout=45000) as pending:
                page.get_by_role('menuitem', name=re.compile(r'Microsoft Excel', re.I)).click(timeout=10000)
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
    """Launch a visible debugging browser and open the registered PEACE sheet."""
    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')

    # Always spawn/focus Chrome with the sheet URL first (visible window).
    ensure_debug_browser(open_url=link_for(sid), force_visible=True)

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
                    'Debugging browser window opened with the PEACE Sheet. '
                    'Check the taskbar for a separate Chrome/Edge window if you do not see it. '
                    'Then click Fetch via browser & preview.'
                ),
            }
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser window opened (separate profile — not your normal Chrome). '
                'Find it on the taskbar, sign into Google with your school account, '
                'confirm the PEACE Sheet loads, then click Fetch via browser & preview.'
            ),
        }
    except ImportError:
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                'Debugging browser launched. Sign into Google in that window, open the PEACE Sheet, '
                'then use Fetch. (Install Playwright for automatic Excel download.)'
            ),
        }
    except Exception as exc:
        return {
            'opened': True,
            'signed_in': False,
            'message': (
                f'Debugging browser launch attempted ({exc}). '
                'Look for a new Chrome/Edge window on the taskbar, or upload the Excel export.'
            ),
        }


def fetch_peace_xlsx(sid: str) -> bytes:
    """Download Microsoft Excel export via the visible debugging browser."""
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
