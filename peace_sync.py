"""PEACE adapter for the existing WLEP navigation and verified submission engine.
No writes during audit; one ordinary submit per changed week during live runs.
"""
from copy import deepcopy
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
import peace_connector as source

FIELDS = {'HW':'Homework','CW':'Classwork','CT':'Classtest','PW':'Project',
          'P-MCQ':'MCQ','P-ESS':'Essay','P-MIX':'Mixed','P-PRAC':'Orals'}
DEFAULTS = dict(zip(FIELDS.values(), (5,8,10,5,100,100,100,100)))
NON_ACADEMIC = ('attendnonacademicgrade[]','participatenonacademicgrade[]','effortnonacademicgrade[]',
                'qworknonacademicgrade[]','attbehnonacademicgrade[]','performance[]')


def validate_source(result):
    if not result or result.get('source') != 'peace' or result.get('issues'):
        raise ValueError('PEACE source is missing or has validation errors.')
    if not result.get('roster') or not result.get('records'):
        raise ValueError('PEACE has no eligible roster or no validated marks; refusing bulk cleanup.')
    if len(result['roster']) != result['eligible']:
        raise ValueError('Eligible roster count mismatch.')
    # An untagged assessment with actual scores is ambiguous and could otherwise be cleared everywhere.
    if any(a['week'] is None and a['entered'] for a in result['assessments']):
        raise ValueError('An assessment with marks has no week tag. Assign its week in PEACE and download again before automation.')


def build_weeks(result, configured_count):
    validate_source(result)
    if not 1 <= configured_count <= source.CONFIG['max_week']:
        raise ValueError('ISMS week count is outside the configured PEACE term; verify the term before running.')
    roster = {r['student_id']: f"{r['surname']} {r['other_names']}" for r in result['roster']}
    if len(roster) != result['eligible'] or not set(roster) <= set(result['known_ids']):
        raise ValueError('PEACE roster is incomplete or duplicated.')
    cls = result['class_name']
    weeks = {w: {'week':f'Week{w}', 'activity':'WLEP', 'class':cls,
                 'subject':result['subject_id'], 'denominators':DEFAULTS.copy(),
                 'allocated':set(), 'known_ids':set(result['known_ids']),
                 'students':{sid:{'name':name,'marks':{f:0 for f in DEFAULTS},'non_academic_value':0}
                             for sid,name in roster.items()}} for w in range(1, configured_count+1)}
    for a in result['assessments']:
        if a['week'] is None: continue
        if a['week'] not in weeks: raise ValueError(f"PEACE Week{a['week']} does not exist in ISMS.")
        data = weeks[a['week']]; field = FIELDS[a['type']]
        if field in data['allocated']: raise ValueError('Duplicate assessment allocation.')
        data['allocated'].add(field); data['denominators'][field] = a['denominator']
        for student in data['students'].values():
            student['marks'][field] = None  # preserve a blank allocated mark
            student['non_academic_value'] = 1  # old engine: student listed in allocated week
    seen = set()
    for r in result['records']:
        field = FIELDS[r['field']]; key = (r['week'], r['student_id'], field)
        if key in seen: raise ValueError('Duplicate score record.')
        seen.add(key)
        data = weeks[r['week']]
        if field not in data['allocated'] or r['denominator'] != data['denominators'][field]:
            raise ValueError('Score mapping mismatch.')
        data['students'][r['student_id']]['marks'][field] = r['score']
    return list(weeks.values())


def equivalent(a,b):
    if source.blank(a) or source.blank(b): return source.blank(a) and source.blank(b)
    x,y=source.number(a),source.number(b)
    return x==y if x is not None and y is not None else str(a)==str(b)


def plan_week(data, current):
    """Pure function: preserve protected rows, resolve all intended changes before touching UI."""
    expected = deepcopy(current)
    eligible = set(data['students'])
    unknown = set(current['students']) - data['known_ids']
    if unknown: raise RuntimeError('Unexpected ISMS student IDs: '+', '.join(sorted(unknown)))
    if not eligible <= set(current['students']): raise RuntimeError('Eligible students missing from ISMS.')
    changes=[]; warnings=[]
    def change(kind, field, old, new, sid=None):
        if not equivalent(old,new): changes.append({'kind':kind,'field':field,'old':old,'new':new,'student_id':sid})
    for field, target in data['denominators'].items():
        old = current['denominators'][field]
        if source.number(old) is None or source.number(target) is None or source.number(target)<=0:
            raise RuntimeError(f'Invalid {field} maximum.')
        if not equivalent(old,target):
            for sid, row in current['students'].items():
                preserved = sid not in eligible or data['students'][sid]['marks'][field] is None
                if preserved and not equivalent(row['marks'][field],0):
                    # Blanks or invalid values are ambiguous; fail closed as well.
                    raise RuntimeError(f'{field} maximum {old} → {target} would affect a protected or blank-source score ({sid}).')
            expected['denominators'][field]=str(target)
            change('denominator',field,old,target)
    for sid, student in data['students'].items():
        current_row=current['students'][sid]; dest=expected['students'][sid]
        for field, mark in student['marks'].items():
            old=current_row['marks'][field]
            if mark is None:
                warnings.append(f'{sid} {field}: allocated source blank; ISMS preserved.')
                continue
            n=source.number(mark); maximum=source.number(data['denominators'][field])
            if n is None or n<0 or n>maximum: raise RuntimeError(f'{sid} {field}: mark outside maximum.')
            if not equivalent(old,mark):
                dest['marks'][field]=str(mark)
                change('score' if field in data['allocated'] else 'cleanup',field,old,mark,sid)
        for field in NON_ACADEMIC:
            old=current_row['nonacademic'][field]; new=str(student['non_academic_value'])
            if not equivalent(old,new):
                dest['nonacademic'][field]=new
                change('nonacademic',field,old,new,sid)
    return expected,changes,warnings


def ensure_page(page):
    u=urlsplit(page.url)
    if u.scheme!='https' or u.hostname!='isms.gcihs.edu.gh' or not u.path.endswith('/processresultabridged.php'):
        raise RuntimeError('Not the authorised GCIHS ISMS Results Processing page.')


def capture(page,data,engine):
    ensure_page(page); engine.verify_settings(page,data)
    rows=engine.map_rows(page,data)
    state={'denominators':{},'students':{}}
    def control(owner, name, select=False):
        loc=owner.locator(f"{'select' if select else ''}[name='{name}']")
        if loc.count()!=1: raise RuntimeError(f'Missing or duplicate input: {name}.')
        return loc
    for f,name in engine.DENOMINATORS.items():
        state['denominators'][f]=control(page,name).input_value().strip()
    for sid,info in rows.items():
        row=info['row']; record={'name':info['name'],'key':info['key'],'marks':{},'nonacademic':{}}
        if not info['key'] or row.locator('td').nth(1).inner_text().strip()!=data['subject']:
            raise RuntimeError(f'Invalid ISMS row identity or subject: {sid}.')
        if row.locator("input[name='RecordKey[]']").count()!=1: raise RuntimeError('Duplicate record key control.')
        for f,name in engine.ACADEMIC.items(): record['marks'][f]=control(row,name).input_value().strip()
        for name in NON_ACADEMIC: record['nonacademic'][name]=control(row,name,True).input_value().strip()
        state['students'][sid]=record
    keys=[r['key'] for r in state['students'].values()]
    if len(keys)!=len(set(keys)): raise RuntimeError('Duplicate ISMS record keys.')
    return state,rows


def verify_state(actual,expected,check_keys=True):
    if set(actual['students'])!=set(expected['students']): raise RuntimeError('ISMS roster changed during processing.')
    for field,val in expected['denominators'].items():
        if not equivalent(actual['denominators'][field],val): raise RuntimeError(f'{field} denominator verification failed.')
    for sid,row in expected['students'].items():
        other=actual['students'][sid]
        if row['name']!=other['name'] or (check_keys and row['key']!=other['key']): raise RuntimeError(f'{sid}: row identity changed.')
        for group in ('marks','nonacademic'):
            for f,v in row[group].items():
                if not equivalent(other[group][f],v): raise RuntimeError(f'{sid} {f}: verification failed; expected {v}, got {other[group][f]}.')


def prepare_controls(page,rows,changes,engine):
    controls=[]
    for c in changes:
        kind,f,sid=c['kind'],c['field'],c['student_id']
        if kind=='denominator': loc=page.locator(f"[name='{engine.DENOMINATORS[f]}']")
        elif kind=='nonacademic': loc=rows[sid]['row'].locator(f"select[name='{f}']")
        else: loc=rows[sid]['row'].locator(f"[name='{engine.ACADEMIC[f]}']")
        if loc.count()!=1 or not loc.is_visible() or not loc.is_enabled() or not loc.is_editable():
            raise RuntimeError(f'{f}: required control is not editable.')
        if kind=='nonacademic' and str(c['new']) not in loc.locator('option').evaluate_all('(os)=>os.map(o=>o.value)'):
            raise RuntimeError(f'{f}: non-academic option {c["new"]} unavailable; no marks submitted for this week.')
        controls.append((loc,c))
    return controls


def process_peace(result,page,progress_callback=None,audit=True,first_week=1,last_week=None,stop=None):
    import automation_engine as engine
    def report(message,**kw):
        if progress_callback: progress_callback({'message':message,**kw})
    def check_stop():
        if stop and stop(): raise RuntimeError('Stopped by user; previously submitted weeks remain saved.')
    ensure_page(page); validate_source(result)
    count=engine.detect_school_week_count(page)
    data_list=build_weeks(result,count)
    last_week=count if last_week is None else last_week
    if not 1<=first_week<=last_week<=count: raise RuntimeError('Requested week range is outside ISMS term.')
    data_list=data_list[first_week-1:last_week]
    log_dir=Path(__file__).resolve().parent/'audit_logs'; log_dir.mkdir(exist_ok=True)
    logfile=log_dir/f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{result['class_name']}_{uuid4().hex[:8]}.jsonl"
    def journal(entry):
        with logfile.open('a',encoding='utf-8') as f:
            f.write(json.dumps(entry,ensure_ascii=False)+'\n'); f.flush()
    completed=[]; total=len(data_list); submitted=0; changed=0
    report(f'{"Read-only audit" if audit else "Live PEACE reconciliation"}: {result["class_name"]}, WLEP, Week{first_week}–Week{last_week}.',total=total)
    journal({'event':'start','audit':audit,'class':result['class_name'],'subject':result['subject_id'],'academic_year':result['academic_year'],'term':result['term'],'source_time':result['fetched_at'],'range':[first_week,last_week]})
    try:
        for i,data in enumerate(data_list,1):
            check_stop(); week=data['week']; report(f'{week}: loading ISMS records.',week=week,current=i,total=total,state='processing')
            engine.select_settings(page,data); engine.search_and_load_week(page,data)
            current,rows=capture(page,data,engine)
            expected,changes,warnings=plan_week(data,current)
            # Preflight every required edit including dropdown choices, even for audit.
            controls=prepare_controls(page,rows,changes,engine)
            journal({'event':'planned','week':week,'changes':changes,'warnings':warnings})
            counts={k:sum(c['kind']==k for c in changes) for k in ('score','cleanup','denominator','nonacademic')}
            report(f'{week}: {counts}; {len(warnings)} blank-source score(s) preserved.',week=week,counts=counts)
            changed+=len(changes)
            if not audit and changes:
                check_stop(); actual,_=capture(page,data,engine); verify_state(actual,current)
                for loc,c in controls:
                    check_stop()
                    if c['kind']=='nonacademic': loc.select_option(value=str(c['new']))
                    else: loc.fill(engine.shown(c['new']))
                actual,_=capture(page,data,engine); verify_state(actual,expected)
                check_stop(); journal({'event':'submit_attempt','week':week}); report(f'{week}: submitting once.',week=week,state='submitting')
                engine.submit_once(page); submitted+=1
                engine.select_settings(page,data); engine.search_and_load_week(page,data)
                actual,_=capture(page,data,engine); verify_state(actual,expected,check_keys=False)
                journal({'event':'verified','week':week})
            completed.append(week)
            report(f'{week}: {"audit completed" if audit else "submitted and verified" if changes else "already correct; no submit"}.',week=week,state='completed',completed_weeks=completed.copy())
    except Exception as exc:
        journal({'event':'stopped','error':str(exc),'completed_weeks':completed})
        raise RuntimeError(f'{exc} Audit log: {logfile.name}. Earlier saved weeks are not rolled back. If form edits are visible, reload with Search before continuing.') from exc
    journal({'event':'finished','completed_weeks':completed})
    return {'completed_weeks':completed,'processed_weeks':len(completed),'submitted_weeks':submitted,'changes':changed,'audit_log':logfile.name,'audit':audit}
