"""Official PEACE scoresheet column alignment and population.

Maps Classroom Score Sheet slot mappings onto the Module B–compatible
PEACE workbook layout (header row 13, students from row 14, assessments K–FV).
"""

from __future__ import annotations

import io
import math
import re
from copy import copy
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

# Matches GCIHS peace_connector.FIELDS
FIELDS = {
    'HW': 'Homework',
    'CW': 'Classwork',
    'CT': 'Class Test',
    'PW': 'Project',
    'P-MCQ': 'MCQ',
    'P-ESS': 'Essay',
    'P-MIX': 'Mixed',
    'P-PRAC': 'Orals/Practical',
}
SECTION_TO_KIND = {
    'Homework': 'HW',
    'Classwork': 'CW',
    'Class Test': 'CT',
    'Project': 'PW',
    'MCQ': 'P-MCQ',
    'Essay': 'P-ESS',
    'Mixed': 'P-MIX',
    'Oral/Practical': 'P-PRAC',
}
HEADERS = [
    'S/N', 'Term', 'Subject ID', 'Class', 'My Students', 'Status', 'Sex',
    'Student ID', 'Surname', 'First & Other Names',
]
HEADER_ROW = 13          # 1-based Excel row with type codes (HW/CW/…)
TAG_ROW = 11             # week tags
DENOM_ROW = 12           # denominators
STUDENT_START = 14
FIRST_ASSESS_COL = 11    # column K
LAST_ASSESS_COL = 178    # column FV
MAX_WEEK = 16


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not str(value).strip())


def _number(value):
    if _blank(value) or isinstance(value, bool):
        return None
    try:
        n = float(value)
        return (int(n) if n == int(n) else n) if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _week_number(value):
    if isinstance(value, str):
        m = re.fullmatch(r'Week\s*(\d+)', value.strip(), re.I)
        if m:
            value = m.group(1)
    n = _number(value)
    return int(n) if n is not None and n == int(n) and 1 <= n <= MAX_WEEK else None


def _student_id_from_email(email: str) -> str:
    email = (email or '').strip()
    return email.split('@')[0] if '@' in email else email


def _normalize_id(value) -> str:
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return str(value).strip()


def _find_scoresheet(workbook):
    normalized = lambda name: re.sub(r'[^a-z0-9]', '', name.casefold())
    matches = [
        name for name in workbook.sheetnames
        if re.fullmatch(r'scoresheet20\d{2}(?:20)?\d{2}term[123]', normalized(name))
    ]
    if len(matches) == 1:
        return workbook[matches[0]]
    # Fallback: first sheet that has the official header row
    for name in workbook.sheetnames:
        ws = workbook[name]
        vals = [ws.cell(HEADER_ROW, c).value for c in range(1, 11)]
        if vals == HEADERS:
            return ws
    raise ValueError(
        'Could not find a PEACE scoresheet tab. Use the original PEACE Sheet Excel export.'
    )


def load_peace_workbook(stream_or_bytes):
    if isinstance(stream_or_bytes, (bytes, bytearray)):
        stream = io.BytesIO(stream_or_bytes)
    else:
        stream = stream_or_bytes
        if hasattr(stream, 'seek'):
            stream.seek(0)
    workbook = load_workbook(stream, data_only=False)
    sheet = _find_scoresheet(workbook)
    return workbook, sheet


def read_peace_roster(sheet) -> dict:
    """Return metadata + active roster keyed by student_id."""
    header = [sheet.cell(HEADER_ROW, c).value for c in range(1, 11)]
    if header != HEADERS:
        raise ValueError('Unexpected PEACE header layout; expected official scoresheet columns A–J.')

    # Metadata often lives in early rows; best-effort from common cells
    class_name = str(sheet.cell(1, 10).value or '').strip()
    subject_name = str(sheet.cell(2, 10).value or '').strip()
    year = str(sheet.cell(4, 10).value or '').strip()
    term_raw = sheet.cell(5, 10).value
    term = _number(term_raw)

    roster = {}
    excluded = 0
    for r in range(STUDENT_START, sheet.max_row + 1):
        sid = _normalize_id(sheet.cell(r, 8).value)
        surname = str(sheet.cell(r, 9).value or '').strip()
        other = str(sheet.cell(r, 10).value or '').strip()
        my_students = str(sheet.cell(r, 5).value or '').strip().casefold()
        status = str(sheet.cell(r, 6).value or '').strip().casefold()
        if not sid and not surname:
            continue
        if my_students != 'true' or status != 'active':
            excluded += 1
            continue
        if not sid:
            continue
        if sid in roster:
            raise ValueError(f'Duplicate Student ID in PEACE roster: {sid}')
        roster[sid] = {
            'row': r,
            'student_id': sid,
            'surname': surname,
            'other_names': other,
            'class': str(sheet.cell(r, 4).value or '').strip(),
            'subject_id': str(sheet.cell(r, 3).value or '').strip(),
            'term': _number(sheet.cell(r, 2).value),
        }

    columns = []
    for c in range(FIRST_ASSESS_COL, LAST_ASSESS_COL + 1):
        kind = sheet.cell(HEADER_ROW, c).value
        if kind not in FIELDS:
            continue
        tag = sheet.cell(TAG_ROW, c).value
        denom = sheet.cell(DENOM_ROW, c).value
        columns.append({
            'col': c,
            'letter': get_column_letter(c),
            'kind': kind,
            'field': FIELDS[kind],
            'week': _week_number(tag),
            'tag': tag,
            'denominator': _number(denom),
            'occupied': not _blank(tag) or not _blank(denom),
        })

    return {
        'class_name': class_name,
        'subject_name': subject_name,
        'academic_year': year,
        'term': int(term) if term in (1, 2, 3) else None,
        'roster': roster,
        'excluded': excluded,
        'columns': columns,
        'sheet_title': sheet.title,
    }


def build_write_plan(
    sheet_info: dict,
    students: list[dict],
    assessments: list[dict],
    mapping_dict: dict,
    slot_key_to_section: dict,
    meta: dict,
) -> dict:
    """Plan cell writes from Score Sheet mapping onto an official PEACE sheet."""
    assess_by_id = {a['id']: a for a in assessments}
    roster = sheet_info['roster']

    # Match Classroom students → PEACE rows
    matches = []
    unmatched_classroom = []
    used_rows = set()
    for st in students:
        email = str(st.get('Email Address', '')).strip()
        sid = _student_id_from_email(email)
        if not sid:
            unmatched_classroom.append({'name': f"{st.get('Surname','')} {st.get('First Name','')}".strip(), 'reason': 'no ID'})
            continue
        if sid not in roster:
            unmatched_classroom.append({'name': f"{st.get('Surname','')} {st.get('First Name','')}".strip(), 'id': sid, 'reason': 'not in active PEACE roster'})
            continue
        entry = roster[sid]
        if entry['row'] in used_rows:
            unmatched_classroom.append({'id': sid, 'reason': 'ambiguous duplicate match'})
            continue
        used_rows.add(entry['row'])
        matches.append({
            'student_id': sid,
            'row': entry['row'],
            'classroom': st,
            'peace': entry,
        })

    # Column assignment for each mapped slot
    columns = list(sheet_info['columns'])
    # Track which columns we reserve in this plan
    reserved = set()
    column_plans = []
    errors = []
    warnings = []

    def find_column(kind: str, week: int):
        # Prefer exact week+kind already tagged
        for col in columns:
            if col['col'] in reserved:
                continue
            if col['kind'] == kind and col['week'] == week:
                return col, False
        # Else first empty column of that kind
        for col in columns:
            if col['col'] in reserved:
                continue
            if col['kind'] == kind and not col['occupied']:
                return col, True
        return None, False

    for slot_key, aid in mapping_dict.items():
        if not aid or aid not in assess_by_id:
            continue
        section = slot_key_to_section.get(slot_key)
        kind = SECTION_TO_KIND.get(section or '')
        if not kind:
            warnings.append(f'Slot {slot_key}: no official PEACE column kind.')
            continue
        a = assess_by_id[aid]
        week = int(a.get('week') or 0)
        if week < 1 or week > MAX_WEEK:
            errors.append(f'{a["display"]}: invalid week {week}.')
            continue
        denom = a.get('points')
        try:
            denom_n = float(denom) if denom not in (None, '') else None
        except (TypeError, ValueError):
            denom_n = None
        if denom_n is None or denom_n <= 0:
            errors.append(f'{a["display"]}: missing positive denominator/points.')
            continue

        col, needs_tag = find_column(kind, week)
        if col is None:
            errors.append(
                f'No free {FIELDS[kind]} column for Week {week} ({a["display"]}).'
            )
            continue
        reserved.add(col['col'])

        score_writes = []
        for m in matches:
            st = m['classroom']
            raw = st.get(a['input_col'], '')
            if raw is None or str(raw).strip() in ('', 'nan', 'None'):
                continue
            try:
                score = float(raw)
            except (TypeError, ValueError):
                warnings.append(f'{m["student_id"]}: invalid score {raw!r} for {a["display"]}')
                continue
            if score < 0 or score > denom_n:
                warnings.append(
                    f'{m["student_id"]}: score {score} outside 0–{denom_n} for {a["display"]}'
                )
            score_writes.append({
                'row': m['row'],
                'student_id': m['student_id'],
                'score': score if score != int(score) else int(score),
                'previous': None,  # filled when applying against live cells
            })

        column_plans.append({
            'slot_key': slot_key,
            'assessment_id': aid,
            'display': a['display'],
            'kind': kind,
            'field': FIELDS[kind],
            'week': week,
            'week_tag': f'Week{week}',
            'denominator': denom_n if denom_n != int(denom_n) else int(denom_n),
            'col': col['col'],
            'letter': col['letter'],
            'needs_tag': needs_tag or col['week'] != week or _blank(col['tag']),
            'needs_denom': col['denominator'] != denom_n,
            'scores': score_writes,
        })

    return {
        'meta': {
            'class_name': meta.get('class_name') or sheet_info.get('class_name'),
            'subject': meta.get('subject') or sheet_info.get('subject_name'),
            'subject_id': meta.get('subject_id'),
            'academic_year': meta.get('academic_year') or sheet_info.get('academic_year'),
            'term': meta.get('term'),
            'sheet_title': sheet_info.get('sheet_title'),
        },
        'matched_students': len(matches),
        'unmatched_classroom': unmatched_classroom,
        'peace_active_roster': len(roster),
        'column_plans': column_plans,
        'errors': errors,
        'warnings': warnings,
        'writable': not errors and bool(column_plans) and bool(matches),
    }


def fill_previous_values(sheet, plan: dict) -> dict:
    """Annotate plan with previous cell values for preview/diff."""
    for cp in plan['column_plans']:
        for s in cp['scores']:
            prev = sheet.cell(s['row'], cp['col']).value
            s['previous'] = prev
    return plan


def apply_write_plan(workbook, sheet, plan: dict) -> bytes:
    """Apply planned writes to the workbook and return xlsx bytes."""
    if plan.get('errors'):
        raise ValueError('Cannot apply plan with errors: ' + '; '.join(plan['errors'][:5]))
    if not plan.get('column_plans'):
        raise ValueError('Nothing to write.')

    for cp in plan['column_plans']:
        if cp['needs_tag']:
            sheet.cell(TAG_ROW, cp['col']).value = cp['week_tag']
        if cp['needs_denom']:
            sheet.cell(DENOM_ROW, cp['col']).value = cp['denominator']
        for s in cp['scores']:
            sheet.cell(s['row'], cp['col']).value = s['score']

    buf = io.BytesIO()
    workbook.save(buf)
    buf.seek(0)
    return buf.getvalue()


def plan_summary_rows(plan: dict) -> list[dict]:
    """Flatten plan into preview rows for the UI."""
    rows = []
    for cp in plan['column_plans']:
        rows.append({
            'kind': 'column',
            'letter': cp['letter'],
            'field': cp['field'],
            'week': cp['week'],
            'denominator': cp['denominator'],
            'display': cp['display'],
            'score_count': len(cp['scores']),
            'needs_tag': cp['needs_tag'],
            'needs_denom': cp['needs_denom'],
        })
    return rows
