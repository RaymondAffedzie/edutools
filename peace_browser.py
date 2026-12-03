"""Local saved links and normal browser-based download, never bypass access restrictions."""
import re, tempfile
from pathlib import Path
from urllib.parse import urlsplit
from io import BytesIO
from playwright.sync_api import sync_playwright, Error, TimeoutError
from browser_manager import browser_connection_status, connect_over_cdp, open_debug_tab
import peace_connector
import peace_registry

BASE = Path(__file__).resolve().parent
# Suite-shared registry (Module A + Module B). Legacy path still migrated once.
REGISTRY = peace_registry.resolve_registry_path(BASE)
MAX_BYTES = 20 * 1024 * 1024


def sheet_id(url):
    u=urlsplit((url or '').strip())
    m=re.fullmatch(r'/spreadsheets/d/([A-Za-z0-9_-]+)(?:/(?:edit|view))?/?',u.path)
    if u.scheme!='https' or u.netloc!='docs.google.com' or not m:
        raise ValueError('Paste the normal https://docs.google.com/spreadsheets/d/.../edit link.')
    return m.group(1)


def link_for(sid):
    if not re.fullmatch(r'[A-Za-z0-9_-]+',sid or ''):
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
    sid=sheet_id(url); name=clean_label(name); data=load_links()
    item=data.setdefault(sid,{'url':link_for(sid),'label':f'New PEACE Sheet · {sid[-8:]}'})
    if name:
        item.update(custom_name=name,label=name)
    save_links(data);return sid


def rename(sid, name):
    name=clean_label(name)
    if not name: raise ValueError('Enter a name for the selected PEACE Sheet.')
    data=load_links()
    if sid not in data: raise ValueError('Select a saved PEACE Sheet first.')
    data[sid].update(custom_name=name,label=name)
    save_links(data)


def remember(sid,result):
    data=load_links()
    if sid not in data: raise ValueError('Register the sheet before fetching.')
    data[sid].update({k:result[k] for k in ('class_name','subject_id','subject_name','academic_year','term')})
    data[sid]['label']=data[sid].get('custom_name') or f"{result['class_name']} · {result['subject_id']} · {result['academic_year']} T{result['term']}"
    save_links(data)


def remove(sid):
    data=load_links();data.pop(sid,None);save_links(data)


def _context(browser):
    if not browser.contexts: raise RuntimeError('No dedicated debugging browser session found.')
    return browser.contexts[0]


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
    registered=load_links().get(sid)
    if registered is None: raise ValueError('Register a PEACE Sheet first.')
    if not browser_connection_status()['connected']:
        raise RuntimeError('Launch the debugging browser in Step 01 first.')
    url=link_for(sid)
    with sync_playwright() as p:
        browser=connect_over_cdp(p,timeout=15000)
        context=_context(browser)
        page=next((t for t in context.pages if t.url.startswith(url)),None) or context.new_page()
        page.goto(url,wait_until='domcontentloaded',timeout=45000)
        if urlsplit(page.url).hostname!='docs.google.com' or not urlsplit(page.url).path.startswith(f'/spreadsheets/d/{sid}/'):
            page.bring_to_front()
            raise RuntimeError('Sign into Google in the dedicated browser window and verify access, then Fetch again.')
        # Use the ordinary visible File > Download menu. If unavailable, stop;
        # never try an alternate export route around an administrator restriction.
        try:
            page.get_by_role('menuitem',name='File',exact=True).click(timeout=15000)
            page.get_by_role('menuitem',name=re.compile(r'^Download')).hover(timeout=10000)
            with page.expect_download(timeout=45000) as pending:
                page.get_by_role('menuitem',name=re.compile(r'Microsoft Excel',re.I)).click(timeout=10000)
            download=pending.value
            with tempfile.TemporaryDirectory(prefix='peace_') as tmp:
                target=Path(tmp)/'sheet.xlsx';download.save_as(str(target))
                if target.stat().st_size>MAX_BYTES: raise ValueError('Download exceeds 20 MB.')
                data=target.read_bytes()
        except (Error,TimeoutError) as exc:
            raise RuntimeError('Normal Google Sheets Excel download did not complete. Check sign-in, permissions, and the File > Download menu. If permitted, use manual upload instead.') from exc
        finally:
            # Keep the tab available for sign-in or manual inspection.
            pass
    result=peace_connector.analyze_download(None,BytesIO(data))
    for field in ('class_name','subject_id','academic_year','term'):
        if field in registered and registered[field] != result[field]:
            raise ValueError('Saved sheet metadata has changed. Verify the new class/subject/term, remove this saved link and register it again if appropriate.')
    result['download_method']='browser'
    remember(sid,result)
    return result
