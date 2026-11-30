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
import tempfile
import time
import urllib.request
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from peace_links import link_for, load_links

DEBUG_PORT = int(os.environ.get('PEACE_CDP_PORT', '9222'))
CDP_URL = f'http://127.0.0.1:{DEBUG_PORT}'
MAX_BYTES = 20 * 1024 * 1024
PROFILE_DIR = Path(__file__).resolve().parent / 'edutools_peace_debug_profile'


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
        ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def ensure_debug_browser() -> dict:
    """Connect to CDP or launch a Chromium browser with remote debugging."""
    if cdp_available():
        return {'connected': True, 'launched': False, 'port': DEBUG_PORT}
    exe = _find_chrome()
    if not exe:
        raise RuntimeError(
            'No Chromium browser found for PEACE automation. '
            'Upload a PEACE Excel (.xlsx) export instead, or install Chrome/Edge.'
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    import subprocess
    args = [
        exe,
        f'--remote-debugging-port={DEBUG_PORT}',
        f'--user-data-dir={PROFILE_DIR}',
        '--no-first-run',
        '--no-default-browser-check',
        'about:blank',
    ]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(0.25)
        if cdp_available():
            return {'connected': True, 'launched': True, 'port': DEBUG_PORT}
    raise RuntimeError('Started browser but CDP port did not become ready.')


def fetch_peace_xlsx(sid: str) -> bytes:
    """Download Microsoft Excel export of a registered PEACE sheet via the debugging browser."""
    try:
        from playwright.sync_api import sync_playwright, Error, TimeoutError as PWTimeout
    except ImportError as exc:
        raise RuntimeError(
            'Playwright is not installed. Run: pip install playwright && playwright install chromium. '
            'Or upload a PEACE Excel (.xlsx) file manually.'
        ) from exc

    registered = load_links().get(sid)
    if registered is None:
        raise ValueError('Register a PEACE Sheet first.')
    ensure_debug_browser()
    url = link_for(sid)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP_URL, timeout=15000)
        if not browser.contexts:
            raise RuntimeError('No browser session found on the debugging port.')
        context = browser.contexts[0]
        page = next((t for t in context.pages if t.url.startswith(url)), None) or context.new_page()
        page.goto(url, wait_until='domcontentloaded', timeout=45000)
        if urlsplit(page.url).hostname != 'docs.google.com' or not urlsplit(page.url).path.startswith(f'/spreadsheets/d/{sid}/'):
            page.bring_to_front()
            raise RuntimeError(
                'Sign into Google in the debugging browser and open the PEACE Sheet, then try again.'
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
