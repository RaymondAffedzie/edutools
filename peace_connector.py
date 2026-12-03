"""Private, read-only PEACE Sheet source adapter. No ISMS writes."""
from pathlib import Path
import math
import os
import json
import re
from datetime import datetime, timezone
from zipfile import ZipFile
from openpyxl import load_workbook

BASE = Path(__file__).resolve().parent
CONFIG = json.loads((BASE / 'peace_sources.json').read_text(encoding='utf-8'))
FIELDS = {'HW':'Homework','CW':'Classwork','CT':'Class Test','PW':'Project',
          'P-MCQ':'MCQ','P-ESS':'Essay','P-MIX':'Mixed','P-PRAC':'Orals/Practical'}
HEADERS = ['S/N','Term','Subject ID','Class','My Students','Status','Sex','Student ID','Surname','First & Other Names']


def cell(row, index):
    return row[index] if index < len(row) else None


def blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def number(value):
    if blank(value) or isinstance(value, bool):
        return None
    try:
        n = float(value)
        return (int(n) if n.is_integer() else n) if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None


def week_number(value):
    if isinstance(value, str):
        m = re.fullmatch(r'Week\s*(\d+)', value.strip(), re.I)
        if m:
            value = m.group(1)
    n = number(value)
    return int(n) if n is not None and n == int(n) and 1 <= n <= CONFIG['max_week'] else None


def colname(index):
    s = ''
    n = index + 1
    while n:
        n, r = divmod(n-1, 26)
        s = chr(65+r) + s
    return s


def detect_metadata(raw):
    if len(raw) < 13 or raw[12][:10] != HEADERS:
        raise ValueError('Unexpected PEACE header layout; no data was imported.')
    cls, subject, year = (str(cell(raw[i],9) or '').strip() for i in (0,1,3))
    term = number(cell(raw[4],9))
    match = re.fullmatch(r'(20\d{2})/(\d{2}|20\d{2})', year)
    if not match or int(match.group(2)) % 100 != (int(match.group(1))+1)%100:
        raise ValueError('Missing or invalid PEACE academic year.')
    if term not in (1,2,3) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}',cls) or not subject:
        raise ValueError('Missing or invalid PEACE class, subject or term.')
    # Only active, assigned rows determine the subject. Other roster rows
    # remain known/protected in parse_scoresheet, but cannot select the subject.
    active_rows = [(i, r) for i, r in enumerate(raw[13:], start=14)
                   if str(cell(r,4)).strip().casefold() == 'true'
                   and str(cell(r,5)).strip().casefold() == 'active']
    if not active_rows:
        raise ValueError('No active assigned students found. Check My Students and Status, or download a fresh Excel copy if formula values are missing.')
    missing = [i for i, r in active_rows if blank(cell(r,2)) or isinstance(cell(r,2), bool)
               or str(cell(r,2)).strip().startswith('#') or str(cell(r,2)).strip() == '0']
    if missing:
        rows = ', '.join(map(str, missing[:12])) + (' ...' if len(missing) > 12 else '')
        raise ValueError(f'Missing or invalid Subject ID in Column C for {len(missing)} active assigned row(s): {rows}. Check the original PEACE Sheet or try a fresh manual Excel download. No data imported.')
    ids = {str(cell(r,2)).strip() for _, r in active_rows}
    if len(ids) != 1:
        detail = ', '.join(repr(x) for x in sorted(ids)[:12])
        raise ValueError(f'PEACE must contain one nonblank subject ID among active assigned students; found {len(ids)}: {detail}. Resolve the conflicting subject IDs before proceeding.')
    return {'class_name':cls,'subject_name':subject,'subject_id':next(iter(ids)),
            'academic_year':year,'term':int(term),'teacher':str(cell(raw[5],9) or '').strip()}


def parse_scoresheet(class_name, raw, identity=None):
    """Detect class/subject/term from the sheet, optionally verify expected class."""
    meta = detect_metadata(raw)
    if class_name and class_name != meta['class_name']:
        raise ValueError(f"Class mismatch: expected {class_name}, received {meta['class_name']}.")
    class_name = meta['class_name']
    source = meta
    issues, warnings, eligible = [], [], []
    known_ids = set()
    excluded = 0
    seen = set()
    for r, row in enumerate(raw[13:], start=14):
        if all(blank(cell(row,i)) for i in (7,8,9)) and str(cell(row,4)).strip().casefold() != 'true':
            continue
        formatted = identity[r-14] if identity is not None and r-14 < len(identity) else row[7:10]
        known_id = str(cell(formatted,0) or '').strip()
        if known_id:
            if known_id in known_ids:
                issues.append(f'Row {r}: duplicate Student ID {known_id} in roster.')
            known_ids.add(known_id)
        if str(cell(row,4)).strip().casefold() != 'true' or str(cell(row,5)).strip().casefold() != 'active':
            excluded += 1
            continue
        formatted = identity[r-14] if identity is not None and r-14 < len(identity) else row[7:10]
        sid = str(cell(formatted,0) or '').strip()
        surname = str(cell(formatted,1) or '').strip()
        other = str(cell(formatted,2) or '').strip()
        if not sid or not surname or not other:
            issues.append(f'Row {r}: missing student ID or name.'); continue
        if sid in seen:
            issues.append(f'Row {r}: duplicate Student ID {sid}.'); continue
        seen.add(sid)
        if str(cell(row,3)).strip() != class_name or str(cell(row,2)).strip() != source['subject_id'] or number(cell(row,1)) != meta['term']:
            issues.append(f'Row {r}: class, subject ID or term mismatch.'); continue
        eligible.append((r, row, {'student_id':sid,'surname':surname,'other_names':other}))
    assessments, records, seen_tags = [], [], set()
    for i in range(10, 178):  # K through FV inclusive; summary columns excluded
        kind = cell(raw[12],i)
        tag, denom = cell(raw[10],i), cell(raw[11],i)
        entered = [(r,cell(row,i),student) for r,row,student in eligible if not blank(cell(row,i))]
        if kind not in FIELDS:
            if not blank(tag):
                issues.append(f'{colname(i)}: week tag on an unsupported assessment column.')
            continue
        if blank(tag) and blank(denom) and not entered:
            continue
        week, maximum = week_number(tag), number(denom)
        errors = []
        if blank(tag):
            if entered or not blank(denom): warnings.append(f'{colname(i)} ({FIELDS[kind]}): no ISMS week tag; skipped.')
        elif week is None:
            errors.append(f'{colname(i)}: invalid week tag {tag!r}.')
        if maximum is None or maximum <= 0:
            if entered or not blank(tag): errors.append(f'{colname(i)}: missing or invalid positive denominator.')
        if week is not None:
            key = (week, kind)
            if key in seen_tags:
                errors.append(f'{colname(i)}: duplicate mapping for Week{week}, {FIELDS[kind]}.')
            seen_tags.add(key)
        valid_marks = []
        for r, mark, student in entered:
            n = number(mark)
            if n is None or maximum is None or maximum <= 0 or n < 0 or n > maximum:
                errors.append(f'{colname(i)} row {r}: invalid mark {mark!r} for denominator {denom!r}.')
            else:
                valid_marks.append({**student,'score':n})
        assessment = {'column':colname(i),'type':kind,'field':FIELDS[kind], 'week':week,'denominator':maximum,
                      'entered':len(entered),'blank':len(eligible)-len(entered),'errors':errors,
                      'activity': 'WLEP' if kind in ('HW','CW','CT','PW') else 'WLEP / CERS fields',
                      'state':'Blocked' if errors else 'Untagged' if week is None else 'No marks' if not entered else 'Ready for review'}
        assessments.append(assessment)
        issues.extend(errors)
        if week is not None and not errors:
            records.extend({**m,'week':week,'field':kind,'denominator':maximum,'column':colname(i),
                            'class':class_name,'subject_id':source['subject_id']} for m in valid_marks)
    # A duplicate or other error blocks the entire analysis from future use as an automation source.
    if issues:
        records = []
    weeks=[]
    for week in sorted({a['week'] for a in assessments if a['week'] is not None}):
        items=[a for a in assessments if a['week']==week]
        ids={m['student_id'] for m in records if m['week']==week}
        if not any(a['entered'] or a['errors'] for a in items):
            continue
        weeks.append({'week':f'Week{week}', 'activity':', '.join(dict.fromkeys(a['activity'] for a in items)),
                      'class_form':class_name,'subject':source['subject_id'],'students':len(ids),
                      'benchmarks':[a['denominator'] for a in items], 'errors':[e for a in items for e in a['errors']]})
    return {**meta,'source':'peace','filename':f'{class_name} PEACE Sheet','weeks':weeks,
            'total_students':sum(w['students'] for w in weeks),'generated_files':[], 'eligible':len(eligible),
            'excluded':excluded,'roster':[student for _, _, student in eligible], 'known_ids':sorted(known_ids),'assessments':assessments,'issues':issues,'warnings':warnings,
            'record_count':len(records),'records':records,'results_url':CONFIG['results_url'],
            'fetched_at':datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}


def analyze_download(class_name, stream):
    """Read a user-authorized Google Sheets Excel export, never write to Google or ISMS."""
    # Limit archive expansion and reject non-XLSX input before parsing.
    with ZipFile(stream) as archive:
        if len(archive.infolist()) > 5000 or sum(x.file_size for x in archive.infolist()) > 200 * 1024 * 1024:
            raise ValueError('Workbook is too large to analyze safely.')
        if 'xl/workbook.xml' not in archive.namelist():
            raise ValueError('Select an Excel (.xlsx) download of the PEACE Sheet.')
    stream.seek(0)
    workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        # Excel forbids square brackets and slashes in sheet names. Google exports
        # can sanitize these characters, so normalize punctuation only, not words.
        normalized = lambda name: re.sub(r'[^a-z0-9]', '', name.casefold())
        matches = [name for name in workbook.sheetnames if re.fullmatch(r'scoresheet20\d{2}(?:20)?\d{2}term[123]', normalized(name))]
        if len(matches) != 1:
            raise ValueError('A unique PEACE scoresheet tab could not be identified. Download the original PEACE Sheet.')
        sheet = workbook[matches[0]]
        raw, identities = [], []
        for r, cells in enumerate(sheet.iter_rows(min_row=1, max_row=1011, min_col=1, max_col=178), start=1):
            values = [c.value for c in cells]
            raw.append(values)
            if r >= 14:
                sid = values[7]
                fmt = getattr(cells[7], 'number_format', '') or ''
                if isinstance(sid, (int, float)) and not isinstance(sid, bool):
                    if not math.isfinite(sid) or int(sid) != sid:
                        raise ValueError(f'Row {r}: student ID must be text or a whole number.')
                    sid = str(int(sid))
                    if re.fullmatch(r'0+', fmt):
                        sid = sid.zfill(len(fmt))
                    elif fmt not in ('General', '@', '0', ''):
                        raise ValueError(f'Row {r}: unsupported numeric student ID formatting; cannot safely preserve the ID.')
                identities.append([sid, values[8], values[9]])
    finally:
        workbook.close()
    meta = detect_metadata(raw)
    if normalized(matches[0]) != normalized(f"Scoresheet {meta['academic_year']} Term {meta['term']}"):
        raise ValueError('Scoresheet tab and header year/term disagree.')
    result = parse_scoresheet(class_name, raw, identities)
    # Formula exports may lack cached results. Refuse an empty roster rather than silently trusting it.
    if not result['eligible']:
        raise ValueError('No eligible students could be read. The export may lack calculated values; download a fresh copy and check the sheet.')
    # Validate cached roster count against the sheet's own selected-student count when available.
    declared = number(cell(raw[8],4))
    if declared is None:
        result['warnings'].append('Selected-student count unavailable in the export. Verify the roster manually.')
    elif declared != result['eligible']:
        result['warnings'].append(f'Sheet selected-student count ({declared}) differs from active assigned count ({result["eligible"]}); review status exclusions.')
    result['filename'] = f'{result["class_name"]} · {result["subject_id"]} PEACE Sheet'
    result['warnings'].insert(0, 'Downloaded snapshot only; not a live connection. Download again to refresh. Formula results depend on the cached values in the Excel export; verify counts and scores against PEACE.')
    return result
