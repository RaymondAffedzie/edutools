"""Launch and manage a dedicated local browser CDP session for GCIHS.

Supports Microsoft Edge, Google Chrome, Brave, and Firefox where installed.
Safari is detected on macOS but cannot expose a CDP remote-debugging endpoint
compatible with this Playwright workflow; staff should choose a Chromium browser
or Firefox instead.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
PREFERENCE_FILE = BASE_DIR / "browser_preference.json"
DEBUG_HOST = "127.0.0.1"
DEBUG_PORT = 9222
CDP_URL = f"http://{DEBUG_HOST}:{DEBUG_PORT}"

# Keep the original Edge profile path so existing Windows installs keep cookies.
PROFILE_DIRS = {
    "edge": BASE_DIR / "gcihs_edge_debug_profile",
    "chrome": BASE_DIR / "gcihs_chrome_debug_profile",
    "brave": BASE_DIR / "gcihs_brave_debug_profile",
    "firefox": BASE_DIR / "gcihs_firefox_debug_profile",
}

_playwright = None
_browser = None
_context = None
_browser_process = None
_active_browser_id = None

# Backward-compatible alias used by older docs/tests.
PROFILE_DIR = PROFILE_DIRS["edge"]


def _system() -> str:
    return platform.system().lower()


def _browser_catalog() -> dict:
    """Describe supported browsers and OS-specific executable search paths."""
    system = _system()
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    home = Path.home()

    edge_paths = []
    chrome_paths = []
    brave_paths = []
    firefox_paths = []
    safari_paths = []

    if system == "windows":
        edge_paths = [
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            str(local / "Microsoft/Edge/Application/msedge.exe"),
        ]
        chrome_paths = [
            shutil.which("chrome"),
            shutil.which("google-chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(local / "Google/Chrome/Application/chrome.exe"),
        ]
        brave_paths = [
            shutil.which("brave"),
            shutil.which("brave-browser"),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            str(local / "BraveSoftware/Brave-Browser/Application/brave.exe"),
        ]
        firefox_paths = [
            shutil.which("firefox"),
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        ]
    elif system == "darwin":
        edge_paths = [
            os.environ.get("EDGE_PATH"),
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            shutil.which("microsoft-edge"),
            shutil.which("msedge"),
        ]
        chrome_paths = [
            os.environ.get("CHROME_PATH"),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            shutil.which("google-chrome"),
            shutil.which("chrome"),
        ]
        brave_paths = [
            os.environ.get("BRAVE_PATH"),
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            shutil.which("brave"),
            shutil.which("brave-browser"),
        ]
        firefox_paths = [
            os.environ.get("FIREFOX_PATH"),
            "/Applications/Firefox.app/Contents/MacOS/firefox",
            shutil.which("firefox"),
        ]
        safari_paths = ["/Applications/Safari.app/Contents/MacOS/Safari"]
    else:  # linux and other Unix-like
        edge_paths = [
            os.environ.get("EDGE_PATH"),
            shutil.which("microsoft-edge"),
            shutil.which("microsoft-edge-stable"),
            shutil.which("msedge"),
            "/usr/bin/microsoft-edge",
            "/usr/bin/microsoft-edge-stable",
            "/opt/microsoft/msedge/microsoft-edge",
        ]
        chrome_paths = [
            os.environ.get("CHROME_PATH"),
            shutil.which("google-chrome-stable"),
            shutil.which("google-chrome"),
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
            "/usr/bin/google-chrome-stable",
            "/usr/bin/google-chrome",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/snap/bin/chromium",
        ]
        brave_paths = [
            os.environ.get("BRAVE_PATH"),
            shutil.which("brave-browser"),
            shutil.which("brave"),
            "/usr/bin/brave-browser",
            "/usr/bin/brave",
            "/opt/brave.com/brave/brave",
            "/snap/bin/brave",
        ]
        firefox_paths = [
            os.environ.get("FIREFOX_PATH"),
            shutil.which("firefox"),
            "/usr/bin/firefox",
            "/usr/lib/firefox/firefox",
            "/snap/bin/firefox",
            str(home / "firefox/firefox"),
        ]

    return {
        "edge": {
            "id": "edge",
            "label": "Microsoft Edge",
            "family": "chromium",
            "env_var": "EDGE_PATH",
            "paths": edge_paths,
            "automation": "cdp",
            "notes": "Full CDP remote-debugging support (recommended on Windows).",
        },
        "chrome": {
            "id": "chrome",
            "label": "Google Chrome",
            "family": "chromium",
            "env_var": "CHROME_PATH",
            "paths": chrome_paths,
            "automation": "cdp",
            "notes": "Full CDP remote-debugging support.",
        },
        "brave": {
            "id": "brave",
            "label": "Brave",
            "family": "chromium",
            "env_var": "BRAVE_PATH",
            "paths": brave_paths,
            "automation": "cdp",
            "notes": "Full CDP remote-debugging support (Chromium-based).",
        },
        "firefox": {
            "id": "firefox",
            "label": "Firefox",
            "family": "firefox",
            "env_var": "FIREFOX_PATH",
            "paths": firefox_paths,
            "automation": "cdp",
            "notes": (
                "Uses Firefox remote debugging (CDP). Requires a recent Firefox "
                "build. If connection fails, install/update Firefox or choose a "
                "Chromium browser."
            ),
        },
        "safari": {
            "id": "safari",
            "label": "Safari",
            "family": "safari",
            "env_var": "SAFARI_PATH",
            "paths": safari_paths,
            "automation": "unsupported",
            "notes": (
                "Safari does not expose a CDP remote-debugging endpoint that this "
                "app can attach to. Choose Edge, Chrome, Brave, or Firefox for "
                "ISMS/PEACE automation."
            ),
        },
    }


def _first_existing(paths) -> str | None:
    for candidate in paths:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file():
            return str(path)
    return None


def _resolve_executable(browser_id: str) -> str | None:
    catalog = _browser_catalog()
    info = catalog.get(browser_id)
    if not info:
        return None
    override = os.environ.get(info["env_var"])
    candidates = [override] if override else []
    candidates.extend(info["paths"])
    return _first_existing(candidates)


def list_available_browsers() -> list[dict]:
    """Return browser options with install/support status for the current OS."""
    preferred = get_preferred_browser()
    browsers = []
    for browser_id, info in _browser_catalog().items():
        executable = _resolve_executable(browser_id)
        installed = executable is not None
        supported = info["automation"] == "cdp"
        # Safari only appears as an option on macOS (or when SAFARI_PATH is set).
        if browser_id == "safari" and _system() != "darwin" and not os.environ.get("SAFARI_PATH"):
            continue
        browsers.append({
            "id": browser_id,
            "label": info["label"],
            "family": info["family"],
            "installed": installed,
            "supported": supported,
            "selectable": installed and supported,
            "executable": executable,
            "notes": info["notes"],
            "preferred": browser_id == preferred,
        })
    return browsers


def get_preferred_browser() -> str:
    """Return the saved browser id, defaulting to Edge when available."""
    try:
        if PREFERENCE_FILE.exists():
            data = json.loads(PREFERENCE_FILE.read_text(encoding="utf-8"))
            browser_id = str(data.get("browser", "")).strip().lower()
            if browser_id in _browser_catalog():
                return browser_id
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    # Prefer Edge for Windows regression; otherwise first installed Chromium/Firefox.
    if _resolve_executable("edge"):
        return "edge"
    for browser_id in ("chrome", "brave", "firefox"):
        if _resolve_executable(browser_id):
            return browser_id
    return "edge"


def set_preferred_browser(browser_id: str) -> str:
    browser_id = (browser_id or "").strip().lower()
    catalog = _browser_catalog()
    if browser_id not in catalog:
        raise ValueError("Choose Microsoft Edge, Google Chrome, Brave, Firefox, or Safari.")
    info = catalog[browser_id]
    if info["automation"] != "cdp":
        raise ValueError(info["notes"])
    if not _resolve_executable(browser_id):
        raise FileNotFoundError(
            f"{info['label']} was not found. Install it or set the "
            f"{info['env_var']} environment variable to its executable path."
        )
    PREFERENCE_FILE.write_text(
        json.dumps({"browser": browser_id}, indent=2) + "\n",
        encoding="utf-8",
    )
    return browser_id


def _find_browser_executable(browser_id: str) -> str:
    executable = _resolve_executable(browser_id)
    if executable:
        return executable
    info = _browser_catalog()[browser_id]
    raise FileNotFoundError(
        f"{info['label']} was not found. Install it or set the "
        f"{info['env_var']} environment variable to its executable path."
    )


def _browser_identity_matches(browser_id: str, browser_header: str) -> bool:
    lower = (browser_header or "").lower()
    if browser_id == "edge":
        return "edg/" in lower or "microsoft edge" in lower
    if browser_id == "brave":
        return "brave" in lower
    if browser_id == "chrome":
        # Chrome reports "Chrome/..." ; Edge also contains Chrome but uses Edg/.
        # Brave often reports the same Chrome token, so a Chrome match is only
        # trusted when the header does not name Edge or Brave.
        return "chrome/" in lower and "edg/" not in lower and "brave" not in lower
    if browser_id == "firefox":
        return "firefox" in lower
    return False


def _socket_port(address: str) -> int | None:
    if address.startswith("["):
        marker = address.rfind("]:")
        number = address[marker + 2:] if marker != -1 else ""
    else:
        number = address.rsplit(":", 1)[-1]
    return int(number) if number.isdigit() else None


def _pids_from_netstat(text: str, port: int) -> list[int]:
    """Return PIDs listening on port. Remote port 0 marks a listen socket in any locale."""
    pids = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        local, remote, pid = parts[1], parts[2], parts[-1]
        if _socket_port(local) != port or _socket_port(remote) != 0 or not pid.isdigit():
            continue
        pids.append(int(pid))
    return pids


def _listening_pids(port: int) -> list[int]:
    system = _system()
    try:
        if system == "windows":
            output = subprocess.check_output(
                ["netstat", "-ano", "-p", "tcp"],
                text=True,
                errors="replace",
            )
            return _pids_from_netstat(output, port)
        output = subprocess.check_output(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            text=True,
            errors="replace",
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [int(item) for item in output.split() if item.strip().isdigit()]


def _process_executable(pid: int) -> str | None:
    if pid <= 0:
        return None
    system = _system()
    if system == "windows":
        return _windows_process_executable(pid)
    if system == "linux":
        try:
            return os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return None
    try:
        output = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "comm="],
            text=True,
            errors="replace",
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return output.strip() or None


def _windows_process_executable(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value or None
    finally:
        kernel32.CloseHandle(handle)


def _browser_id_from_executable(path: str | None) -> str | None:
    """Map a browser executable path to edge, chrome, brave, or firefox."""
    if not path:
        return None
    try:
        resolved = str(Path(path).resolve()).lower()
    except OSError:
        resolved = str(path).lower()
    for browser_id in ("edge", "brave", "firefox", "chrome"):
        executable = _resolve_executable(browser_id)
        if not executable:
            continue
        try:
            candidate = str(Path(executable).resolve()).lower()
        except OSError:
            candidate = executable.lower()
        if candidate == resolved:
            return browser_id
    name = Path(path).name.lower()
    if "msedge" in name:
        return "edge"
    if "brave" in name:
        return "brave"
    if "firefox" in name:
        return "firefox"
    if "chrome" in name or "chromium" in name:
        return "chrome"
    return None


def _listener_browser_id() -> str | None:
    """Return which supported browser is listening on the debugging port."""
    for pid in _listening_pids(DEBUG_PORT):
        browser_id = _browser_id_from_executable(_process_executable(pid))
        if browser_id:
            return browser_id
    return None


def _version_blob(details: dict | None) -> str:
    if not details:
        return ""
    return f"{details.get('Browser', '')} {details.get('User-Agent', '')}"


def _debug_endpoint_payload() -> dict | None:
    try:
        request = urllib.request.Request(f"{CDP_URL}/json/version")
        with urllib.request.urlopen(request, timeout=1.5) as response:
            if response.status != 200:
                return None
            return json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None


def _endpoint_browser_id() -> str | None:
    """Identify the browser serving the debugging port.

    Brave's /json/version payload uses a Chrome product token, so the process
    that owns the port is checked before the version string.
    """
    details = _debug_endpoint_payload()
    if not details:
        return None
    owner = _listener_browser_id()
    if owner:
        return owner
    blob = _version_blob(details)
    # A Brave process we just started still reports itself as Chrome.
    if (
        _active_browser_id == "brave"
        and _browser_process is not None
        and _browser_process.poll() is None
        and _browser_identity_matches("chrome", blob)
        and not _browser_identity_matches("edge", blob)
    ):
        return "brave"
    for browser_id in ("edge", "brave", "firefox", "chrome"):
        if _browser_identity_matches(browser_id, blob):
            return browser_id
    return None


def _debug_endpoint_ready(browser_id: str | None = None) -> bool:
    detected = _endpoint_browser_id()
    if detected is None:
        return False
    if browser_id is None:
        return True
    return detected == browser_id


def _wait_for_debug_endpoint(browser_id: str, timeout: float = 25.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _debug_endpoint_ready(browser_id):
            return True
        if _browser_process is not None and _browser_process.poll() is not None:
            return False
        time.sleep(0.25)
    return _debug_endpoint_ready(browser_id)


def _launch_command(browser_id: str, executable: str, profile_dir: Path, login_url: str) -> list[str]:
    family = _browser_catalog()[browser_id]["family"]
    if family == "chromium":
        # Start WITH a real first page/window. `--no-startup-window` plus later
        # `/json/new` tabs leaves Playwright with an empty context
        # (`context[0]=0 tab(s)`), so Fetch cannot call new_page()/drive Sheets.
        # open_school_browser() only reaches this path when CDP is down, so a
        # command-line URL will not spawn a second window on an already-open
        # debugging profile.
        return [
            executable,
            f"--remote-debugging-address={DEBUG_HOST}",
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--start-maximized",
            login_url or "about:blank",
        ]
    if family == "firefox":
        # Modern Firefox exposes a CDP endpoint on --remote-debugging-port.
        return [
            executable,
            "--no-remote",
            f"--remote-debugging-port={DEBUG_PORT}",
            "-profile",
            str(profile_dir),
            login_url,
        ]
    raise RuntimeError(_browser_catalog()[browser_id]["notes"])


def _popen_kwargs() -> dict:
    kwargs = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if _system() == "windows":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return kwargs


_TAB_REQUEST_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    OSError,
    json.JSONDecodeError,
    UnicodeDecodeError,
)


def _read_debug_json(request, timeout: float) -> dict:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("The debugging browser returned an unexpected tab response.")
    return payload


def _tab_open_failed(error: Exception) -> RuntimeError:
    return RuntimeError(
        "The debugging browser did not open a new tab. "
        f"Check that its window is still open, then try again. ({error})"
    )


def list_debug_targets() -> list[dict]:
    """Return Chrome/Edge CDP target descriptors from /json/list."""
    try:
        request = urllib.request.Request(f"{CDP_URL}/json/list")
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        pass
    return []


def activate_debug_target(target_id: str) -> None:
    if not target_id:
        return
    try:
        urllib.request.urlopen(
            f"{CDP_URL}/json/activate/{target_id}",
            timeout=5,
        ).close()
    except (OSError, urllib.error.URLError, TimeoutError):
        pass


def open_debug_tab(url: str) -> str:
    """Open a URL as a tab in the debugging browser window already running."""
    endpoint = f"{CDP_URL}/json/new?{quote(url, safe='')}"
    request = urllib.request.Request(endpoint, data=b"", method="PUT")
    try:
        payload = _read_debug_json(request, 15)
    except urllib.error.HTTPError:
        # Older debugging endpoints create a tab with GET. HTTPError is a
        # URLError, so it has to be handled before the general network errors.
        request = urllib.request.Request(endpoint, method="GET")
        try:
            payload = _read_debug_json(request, 15)
        except _TAB_REQUEST_ERRORS as error:
            raise _tab_open_failed(error) from error
    except _TAB_REQUEST_ERRORS as error:
        raise _tab_open_failed(error) from error
    target_id = payload.get("id")
    activate_debug_target(target_id)
    return str(payload.get("url") or url)


def connect_over_cdp(playwright, timeout: int = 15000):
    """Attach Playwright to the active debugging browser (Chromium or Firefox)."""
    browser_id = _endpoint_browser_id() or _active_browser_id or get_preferred_browser()
    family = _browser_catalog().get(browser_id, {}).get("family", "chromium")
    if family == "firefox":
        return playwright.firefox.connect_over_cdp(CDP_URL, timeout=timeout)
    return playwright.chromium.connect_over_cdp(CDP_URL, timeout=timeout)


def _connect_cdp():
    global _playwright, _browser, _context
    if _playwright is None:
        _playwright = sync_playwright().start()
    if _browser is None or not _browser.is_connected():
        _browser = connect_over_cdp(_playwright, timeout=15000)
    contexts = _browser.contexts
    if not contexts:
        raise RuntimeError(
            "The debugging browser is running, but its remote-debugging session "
            "has no browser context."
        )
    _context = contexts[0]
    return _context


def open_school_browser(login_url: str, browser_id: str | None = None):
    """Start the selected browser with CDP on localhost:9222 and open ISMS login.

    When that debugging browser is already open, the login page is added as a
    tab in its existing window.
    """
    global _browser_process, _active_browser_id

    browser_id = set_preferred_browser(browser_id or get_preferred_browser())
    _active_browser_id = browser_id
    label = _browser_catalog()[browser_id]["label"]

    if _debug_endpoint_ready(browser_id):
        return open_debug_tab(login_url)

    # A different browser may already own port 9222.
    if _debug_endpoint_payload() is not None:
        raise RuntimeError(
            f"Port {DEBUG_PORT} is already serving a different debugging browser. "
            "Close that dedicated automation browser window, then try again."
        )
    executable = _find_browser_executable(browser_id)
    profile_dir = PROFILE_DIRS[browser_id]
    profile_dir.mkdir(parents=True, exist_ok=True)
    command = _launch_command(browser_id, executable, profile_dir, login_url)
    _browser_process = subprocess.Popen(command, **_popen_kwargs())
    if not _wait_for_debug_endpoint(browser_id):
        raise RuntimeError(
            f"{label} did not start its remote-debugging endpoint on "
            f"{DEBUG_HOST}:{DEBUG_PORT}. Check whether the port is already in use, "
            "whether the browser is blocked by system policy, or (for Firefox) "
            "whether your Firefox build supports remote debugging."
        )

    # Chromium was launched with login_url as the first real page so Playwright
    # can see a non-empty context. Extra tabs (when CDP was already up) still use
    # open_debug_tab() above.
    return login_url


def get_school_page():
    """Return a page from the debugging browser session, or None if not connected."""
    global _browser, _context
    try:
        if _browser is None or not _browser.is_connected():
            if not _debug_endpoint_ready(_active_browser_id):
                return None
            _context = _connect_cdp()
        if _context is None:
            _context = _connect_cdp()
        pages = _context.pages
        if pages:
            return pages[0]
        # Empty context: open a Playwright-owned tab (not /json/new).
        page = _context.new_page()
        return page
    except Exception:
        return None


def browser_connection_status() -> dict:
    """Report whether any supported debugging browser owns the local port.

    PEACE and automation attach to whichever supported browser is already
    serving the port. The saved preference is reported separately. Starting a
    different browser is still refused while that port is taken.
    """
    preferred = get_preferred_browser()
    detected = _endpoint_browser_id()
    ready = detected is not None
    browser_id = detected or _active_browser_id or preferred
    info = _browser_catalog().get(browser_id, _browser_catalog()["edge"])
    profile = PROFILE_DIRS.get(browser_id, PROFILE_DIRS["edge"])
    return {
        "connected": ready,
        "host": DEBUG_HOST,
        "port": DEBUG_PORT,
        "endpoint": CDP_URL if ready else None,
        "profile": str(profile),
        "browser": browser_id,
        "browser_label": info["label"],
        "family": info["family"],
        "preferred": preferred,
    }


def edge_connection_status() -> dict:
    """Backward-compatible alias for browser_connection_status()."""
    return browser_connection_status()


def close_school_browser():
    """Disconnect Playwright only; do not forcibly terminate the teacher's browser."""
    global _playwright, _browser, _context, _browser_process, _active_browser_id
    try:
        if _browser is not None and _browser.is_connected():
            _browser.close()
    finally:
        _browser = None
        _context = None
        if _playwright is not None:
            _playwright.stop()
            _playwright = None
        _browser_process = None
        _active_browser_id = None


def inspect_page_structure():
    page = get_school_page()
    if page is None:
        return {"success": False, "message": "Debugging browser is not connected."}
    try:
        controls = page.locator("input, select, textarea, button").evaluate_all("""
            elements => elements.map(el => ({
                tag: el.tagName,
                name: el.getAttribute('name'),
                type: el.getAttribute('type'),
                id: el.id,
                readonly: el.readOnly || false
            }))
        """)
        return {
            "success": True,
            "page_title": page.title(),
            "page_url": page.url,
            "control_count": len(controls),
            "controls": controls,
        }
    except Exception as error:
        return {"success": False, "message": str(error)}
