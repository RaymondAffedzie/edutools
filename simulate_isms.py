"""Optional offline DOM test: Search and Submit are mocked, no network access.
Run with a local Chromium executable path: python simulate_isms.py /path/to/chromium
"""
import sys, tempfile
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from html import escape
from unittest.mock import patch
from playwright.sync_api import sync_playwright
import automation_engine as eng
import peace_sync as sync
from test_peace_sync import SyncTests

fixture=SyncTests();fixture.setUp(); data=fixture.data; saved=fixture.current; submits=0
url='http://127.0.0.1:18765/mock/processresultabridged.php'
def esc(v): return escape(str(v),quote=True)
def inp(name,v): return f'<input name="{esc(name)}" value="{esc(v)}">'
def select(name,values,chosen): return '<select name="'+esc(name)+'">'+''.join(f'<option value="{esc(v)}"'+(' selected' if str(v)==str(chosen) else '')+'>'+esc(v)+'</option>' for v in values)+'</select>'
def render():
    html='<form method="get" action="'+url+'">'
    for key,n in [('week','Week1'),('activity','WLEP'),('class','12C'),('subjectId','IT-AL')]: html+=select(key,[n],n)
    html+='<input type="submit" name="search" value="Search">'
    for field,n in eng.DENOMINATORS.items():html+=inp(n,saved['denominators'][field])
    html+='<table>'
    for sid,row in saved['students'].items():
        html+=f'<tr><td>1</td><td>IT-AL</td><td>{esc(sid)}</td><td>{esc(row["name"])}</td><td><input type="hidden" name="RecordKey[]" value="{esc(row["key"])}"></td>'
        for f,n in eng.ACADEMIC.items():html+='<td>'+inp(n,row['marks'][f])+'</td>'
        for n in eng.NON_ACADEMIC:html+='<td>'+select(n,['0','1','2','3','4','5'],row['nonacademic'][n])+'</td>'
        html+='</tr>'
    return html+'</table><button name="SaveAll2" value="1" type="submit">Submit</button></form>'
def load_grid(page, data):
    page.set_content(render())
    return eng.map_rows(page,data)
def submit(page):
    global submits
    submits+=1
    for f,n in eng.DENOMINATORS.items():saved['denominators'][f]=page.locator(f"[name='{n}']").input_value()
    rows=eng.map_rows(page,data)
    for sid,row in saved['students'].items():
        loc=rows[sid]['row']
        for f,n in eng.ACADEMIC.items():row['marks'][f]=loc.locator(f"[name='{n}']").input_value()
        for n in eng.NON_ACADEMIC:row['nonacademic'][n]=loc.locator(f"[name='{n}']").input_value()
with tempfile.TemporaryDirectory() as tmp, patch.object(sync,'__file__',str(Path(tmp)/'peace_sync.py')), patch.object(sync,'ensure_page',lambda page: None), patch.object(eng,'search_and_load_week',load_grid), patch.object(eng,'submit_once',submit), sync_playwright() as p:
    b=p.chromium.launch(executable_path=sys.argv[1],headless=True,args=['--no-sandbox']); page=b.new_page();page.set_content(render())
    a=sync.process_peace(fixture.result,page,audit=True);assert submits==0 and a['changes']>0
    result=sync.process_peace(fixture.result,page,audit=False);assert submits==1 and result['submitted_weeks']==1
    assert saved['students']['0013']['marks']['Classwork']=='0' and saved['students']['0015']['marks']['Classwork']=='7'
    assert saved['denominators']['Essay']=='139' and saved['denominators']['Project']=='60'
    result=sync.process_peace(fixture.result,page,audit=False);assert submits==1 and result['submitted_weeks']==0
    b.close()
print('Offline Chromium DOM simulation passed: audit, mock submit + reload, protected student and repeated no-op run.')
