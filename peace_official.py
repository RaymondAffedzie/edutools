"""Official PEACE scoresheet column alignment and population.

Maps Classroom Score Sheet slot mappings onto the Module B–compatible
PEACE workbook layout (header row 13, students from row 14, assessments K–FV).
"""

from __future__ import annotations

import io
import math
import re
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula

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
ASSIGNMENT_TAG_ROW = 10  # human-readable Assignment Tag (Classroom title)
TAG_ROW = 11             # week of entry in ISMS
DENOM_ROW = 12           # denominators
STUDENT_START = 14
FIRST_ASSESS_COL = 11    # column K
LAST_ASSESS_COL = 178    # column FV
MAX_WEEK = 16
MAX_ROSTER_SCAN = 1011

# Google Sheets Excel exports often store formula text with a cached fallback:
# =IFERROR(__xludf.DUMMYFUNCTION(...),"Active")
_IFERROR_FALLBACK = re.compile(
    r'^=(?:IFERROR|IFNA)\s*\(.*,\s*(?:"((?:[^"]|"")*)"|(-?\d+(?:\.\d+)?))\s*\)\s*$',
    re.I | re.S,
)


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
    """Classroom column C → PEACE Student ID (e.g. 12207-074@gcihs.edu.gh)."""
    try:
        from score_sheet import extract_student_id
        return extract_student_id(email)
    except Exception:
        # Lightweight fallback if score_sheet is unavailable
        email = (email or '').strip()
        local = email.split('@')[0] if '@' in email else email
        m = re.search(r'(\d{4,}-\d{2,})', email) or re.search(r'(\d{4,}-\d{2,})', local)
        return m.group(1) if m else local


def _normalize_id(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if text.startswith('='):
        text = str(_unwrap_cell(text) or '').strip()
    return text


def _unwrap_cell(value):
    """Resolve cached formula fallbacks / ArrayFormula wrappers to plain values."""
    if isinstance(value, ArrayFormula):
        value = getattr(value, 'text', None) or getattr(value, 'ref', None)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    if not text.startswith('='):
        return value
    m = _IFERROR_FALLBACK.match(text)
    if not m:
        return None
    if m.group(1) is not None:
        return m.group(1).replace('""', '"')
    return _number(m.group(2))


def _cell_value(sheet, row: int, col: int, cached_sheet=None):
    """Prefer data_only cached value; fall back to IFERROR literal in formula sheet."""
    if cached_sheet is not None:
        v = cached_sheet.cell(row, col).value
        if v is not None and not (isinstance(v, str) and v.startswith('=')):
            return v
    raw = sheet.cell(row, col).value
    unwrapped = _unwrap_cell(raw)
    return unwrapped if unwrapped is not None else raw


def _truthy_my_students(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or '').strip().casefold() == 'true'


def _is_active(value) -> bool:
    return str(value or '').strip().casefold() == 'active'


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


def _bytes_io(stream_or_bytes):
    if isinstance(stream_or_bytes, (bytes, bytearray)):
        return io.BytesIO(stream_or_bytes)
    stream = stream_or_bytes
    if hasattr(stream, 'seek'):
        stream.seek(0)
    data = stream.read()
    if hasattr(stream, 'seek'):
        stream.seek(0)
    return io.BytesIO(data)


def load_peace_workbook(stream_or_bytes, *, data_only: bool = False):
    stream = _bytes_io(stream_or_bytes)
    workbook = load_workbook(stream, data_only=data_only)
    sheet = _find_scoresheet(workbook)
    return workbook, sheet


def load_peace_pair(stream_or_bytes):
    """Return (formula_workbook, formula_sheet, cached_sheet) for plan+apply."""
    raw = _bytes_io(stream_or_bytes).getvalue()
    formula_wb, formula_sheet = load_peace_workbook(raw, data_only=False)
    try:
        cached_wb, cached_sheet = load_peace_workbook(raw, data_only=True)
    except Exception:
        cached_wb, cached_sheet = None, None
    return formula_wb, formula_sheet, cached_sheet, cached_wb


def read_peace_roster(sheet, cached_sheet=None) -> dict:
    """Return metadata + active roster keyed by student_id.

    Prefer data_only cached values (Google Excel exports). Fall back to IFERROR
    literals embedded in formula text when caches are missing.
    """
    src = cached_sheet or sheet
    header = [src.cell(HEADER_ROW, c).value for c in range(1, 11)]
    if header != HEADERS:
        # Formula sheet may still have plain headers
        header = [sheet.cell(HEADER_ROW, c).value for c in range(1, 11)]
        if header != HEADERS:
            raise ValueError('Unexpected PEACE header layout; expected official scoresheet columns A–J.')

    class_name = str(_cell_value(sheet, 1, 10, cached_sheet) or '').strip()
    subject_name = str(_cell_value(sheet, 2, 10, cached_sheet) or '').strip()
    year = str(_cell_value(sheet, 4, 10, cached_sheet) or '').strip()
    term = _number(_cell_value(sheet, 5, 10, cached_sheet))

    roster = {}
    excluded = 0
    last_row = min(getattr(src, 'max_row', MAX_ROSTER_SCAN) or MAX_ROSTER_SCAN, MAX_ROSTER_SCAN)
    for r in range(STUDENT_START, last_row + 1):
        sid = _normalize_id(_cell_value(sheet, r, 8, cached_sheet))
        surname = str(_cell_value(sheet, r, 9, cached_sheet) or '').strip()
        other = str(_cell_value(sheet, r, 10, cached_sheet) or '').strip()
        my_students = _cell_value(sheet, r, 5, cached_sheet)
        status = _cell_value(sheet, r, 6, cached_sheet)

        if not sid and not surname and not other and not _truthy_my_students(my_students):
            continue
        if not _truthy_my_students(my_students) or not _is_active(status):
            excluded += 1
            continue
        if not sid:
            excluded += 1
            continue
        if sid in roster:
            raise ValueError(f'Duplicate Student ID in PEACE roster: {sid}')
        roster[sid] = {
            'row': r,
            'student_id': sid,
            'surname': surname,
            'other_names': other,
            'class': str(_cell_value(sheet, r, 4, cached_sheet) or '').strip(),
            'subject_id': str(_cell_value(sheet, r, 3, cached_sheet) or '').strip(),
            'term': _number(_cell_value(sheet, r, 2, cached_sheet)),
        }

    columns = []
    for c in range(FIRST_ASSESS_COL, LAST_ASSESS_COL + 1):
        kind = _cell_value(sheet, HEADER_ROW, c, cached_sheet)
        if kind not in FIELDS:
            continue
        assignment_tag = _cell_value(sheet, ASSIGNMENT_TAG_ROW, c, cached_sheet)
        tag = _cell_value(sheet, TAG_ROW, c, cached_sheet)
        denom = _cell_value(sheet, DENOM_ROW, c, cached_sheet)
        # Count existing marks among active roster (helps avoid overwriting)
        entered = 0
        for entry in roster.values():
            if not _blank(_cell_value(sheet, entry['row'], c, cached_sheet)):
                entered += 1
        columns.append({
            'col': c,
            'letter': get_column_letter(c),
            'kind': kind,
            'field': FIELDS[kind],
            'week': _week_number(tag),
            'tag': tag,
            'assignment_tag': (
                str(assignment_tag).strip() if not _blank(assignment_tag) else ''
            ),
            'denominator': _number(denom),
            'occupied': not _blank(tag) or not _blank(denom) or entered > 0,
            'entered': entered,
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


def _norm_name(value: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', (value or '').casefold())


def _name_key(surname: str, first: str) -> str:
    # First token of first/other names is enough for PEACE "Michael" vs Classroom "Michael Kwame"
    first_token = (first or '').strip().split()[0] if (first or '').strip() else ''
    return f'{_norm_name(surname)}|{_norm_name(first_token)}'


def _match_students(students: list[dict], roster: dict) -> tuple[list, list]:
    """Match Classroom students → PEACE rows by Student ID, then surname+first name."""
    by_exact = {sid: entry for sid, entry in roster.items()}
    by_fold = {sid.casefold(): entry for sid, entry in roster.items()}
    by_compact = {re.sub(r'[\s-]+', '', sid).casefold(): entry for sid, entry in roster.items()}

    by_name: dict[str, list] = {}
    for entry in roster.values():
        key = _name_key(entry.get('surname', ''), entry.get('other_names', ''))
        if key != '|':
            by_name.setdefault(key, []).append(entry)

    matches = []
    unmatched = []
    used_rows = set()

    for st in students:
        email = str(st.get('Email Address', '')).strip()
        sid = _student_id_from_email(email)
        surname = str(st.get('Surname', '')).strip()
        first = str(st.get('First Name', '')).strip()
        name = f'{surname} {first}'.strip()

        entry = None
        how = 'id'
        if sid:
            entry = (
                by_exact.get(sid)
                or by_fold.get(sid.casefold())
                or by_compact.get(re.sub(r'[\s-]+', '', sid).casefold())
            )
        if entry is None:
            key = _name_key(surname, first)
            candidates = by_name.get(key) or []
            # Prefer unused rows if duplicate names
            candidates = [c for c in candidates if c['row'] not in used_rows]
            if len(candidates) == 1:
                entry = candidates[0]
                how = 'name'
            elif len(candidates) > 1:
                unmatched.append({
                    'name': name, 'id': sid or None,
                    'reason': f'ambiguous name match ({len(candidates)} PEACE rows)',
                })
                continue

        if entry is None:
            unmatched.append({
                'name': name,
                'id': sid or None,
                'reason': 'not in active PEACE roster (ID/email local-part and name)',
            })
            continue
        if entry['row'] in used_rows:
            unmatched.append({'id': sid or entry['student_id'], 'reason': 'ambiguous duplicate match'})
            continue
        used_rows.add(entry['row'])
        matches.append({
            'student_id': entry['student_id'],
            'classroom_id': sid,
            'match_how': how,
            'row': entry['row'],
            'classroom': st,
            'peace': entry,
        })
    return matches, unmatched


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
    matches, unmatched_classroom = _match_students(students, roster)

    columns = list(sheet_info['columns'])
    reserved = set()
    column_plans = []
    errors = []
    warnings = []

    def find_column(kind: str, week: int, denom_n: float):
        """Prefer exact week+kind+denom; else first empty column of that kind.

        Never reuse an occupied week+kind column when the denominator differs —
        that overwrites a different assessment (common with duplicate week tags).
        """
        # 1) Exact kind + week + denominator
        for col in columns:
            if col['col'] in reserved:
                continue
            if (
                col['kind'] == kind
                and col['week'] == week
                and col['denominator'] == denom_n
            ):
                return col, 'exact'
        # 2) Free / untagged column of that kind
        for col in columns:
            if col['col'] in reserved:
                continue
            if col['kind'] == kind and not col['occupied']:
                return col, 'empty'
        # 3) Same week+kind but different denom — report conflict, do not overwrite
        conflicts = [
            col for col in columns
            if col['col'] not in reserved
            and col['kind'] == kind
            and col['week'] == week
            and col['occupied']
        ]
        return None, conflicts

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
        # Normalize ints for comparison with sheet denominators
        if denom_n == int(denom_n):
            denom_n = int(denom_n)

        col, how = find_column(kind, week, denom_n)
        if col is None:
            conflicts = how if isinstance(how, list) else []
            if conflicts:
                detail = ', '.join(
                    f"{c['letter']} (denom {c['denominator']}, {c['entered']} scores)"
                    for c in conflicts[:3]
                )
                errors.append(
                    f'No free {FIELDS[kind]} column for Week {week} '
                    f'({a["display"]}, denom {denom_n}). Existing: {detail}. '
                    f'Use a free column or match the existing denominator.'
                )
            else:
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
                'previous': None,
            })

        # Official sheet uses numeric week tags (2, 9, …), not "Week2"
        needs_tag = how == 'empty' or col['week'] != week or _blank(col['tag'])
        needs_denom = col['denominator'] != denom_n
        assignment_tag = str(a.get('display') or '').strip()
        existing_assignment = str(col.get('assignment_tag') or '').strip()
        # Row 10 Assignment Tag — always fill for new columns; refresh when blank/different
        needs_assignment_tag = bool(assignment_tag) and (
            how == 'empty'
            or _blank(existing_assignment)
            or existing_assignment != assignment_tag
        )
        column_plans.append({
            'slot_key': slot_key,
            'assessment_id': aid,
            'display': a['display'],
            'kind': kind,
            'field': FIELDS[kind],
            'week': week,
            'week_tag': week,  # numeric — matches live PEACE convention
            'assignment_tag': assignment_tag,
            'denominator': denom_n,
            'col': col['col'],
            'letter': col['letter'],
            'match_mode': how,
            'needs_assignment_tag': needs_assignment_tag,
            'needs_tag': needs_tag,
            'needs_denom': needs_denom,
            'scores': score_writes,
        })

    if not roster:
        errors.append(
            'No active assigned students could be read from the PEACE sheet. '
            'Use a Microsoft Excel export that includes calculated values '
            '(File → Download → Microsoft Excel).'
        )

    name_matched = sum(1 for m in matches if m.get('match_how') == 'name')
    if name_matched:
        warnings.append(
            f'{name_matched} student(s) matched by surname + first name because '
            'Classroom email local-part did not equal PEACE Student ID.'
        )
    warnings.extend(_meta_mismatch_warnings(meta, sheet_info))
    if roster and matches and not column_plans and not errors:
        errors.append(
            'No mapped assessments could be assigned to PEACE columns. '
            'Check that PEACE slots are mapped and weeks/points are valid.'
        )
    if roster and not matches and not errors:
        samples = []
        for u in unmatched_classroom[:3]:
            samples.append(u.get('id') or u.get('name') or '?')
        sample_txt = ', '.join(samples) if samples else 'none'
        errors.append(
            f'No Classroom students matched the PEACE roster '
            f'(0 of {len(roster)} active). '
            f'PEACE IDs look like 12207-074; they are taken from Classroom column C '
            f'(e.g. 12207-074@gcihs.edu.gh). Surname + first name is used as fallback. '
            f'Unmatched examples: {sample_txt}.'
        )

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


def fill_previous_values(sheet, plan: dict, cached_sheet=None) -> dict:
    """Annotate plan with previous cell values for preview/diff."""
    for cp in plan['column_plans']:
        for s in cp['scores']:
            prev = _cell_value(sheet, s['row'], cp['col'], cached_sheet)
            s['previous'] = prev
    return plan


def apply_write_plan(workbook, sheet, plan: dict) -> bytes:
    """Apply planned writes to the workbook and return xlsx bytes."""
    if plan.get('errors'):
        raise ValueError('Cannot apply plan with errors: ' + '; '.join(plan['errors'][:5]))
    if not plan.get('column_plans'):
        raise ValueError('Nothing to write.')

    for cp in plan['column_plans']:
        if cp.get('needs_assignment_tag') and cp.get('assignment_tag'):
            sheet.cell(ASSIGNMENT_TAG_ROW, cp['col']).value = cp['assignment_tag']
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
            'needs_assignment_tag': cp.get('needs_assignment_tag', False),
            'needs_tag': cp['needs_tag'],
            'needs_denom': cp['needs_denom'],
            'match_mode': cp.get('match_mode', ''),
        })
    return rows


def iter_plan_cell_writes(plan: dict) -> list[dict]:
    """Flatten a writable plan into ordered A1 cell writes for live Google Sheets typing.

    Assessment cells teachers can typically edit: assignment tag (row 10), week of
    entry (row 11), denominator (row 12), and student scores.
    """
    writes = []
    for cp in plan.get('column_plans') or []:
        letter = cp['letter']
        if cp.get('needs_assignment_tag') and cp.get('assignment_tag'):
            writes.append({
                'a1': f"{letter}{ASSIGNMENT_TAG_ROW}",
                'value': cp['assignment_tag'],
                'kind': 'assignment_tag',
                'display': cp.get('display'),
            })
        if cp.get('needs_tag'):
            writes.append({
                'a1': f"{letter}{TAG_ROW}",
                'value': cp['week_tag'],
                'kind': 'tag',
                'display': cp.get('display'),
            })
        if cp.get('needs_denom'):
            writes.append({
                'a1': f"{letter}{DENOM_ROW}",
                'value': cp['denominator'],
                'kind': 'denom',
                'display': cp.get('display'),
            })
        for s in cp.get('scores') or []:
            # Skip no-ops when previous already equals planned score
            prev = s.get('previous')
            if prev is not None and _number(prev) == _number(s['score']) and prev == s['score']:
                continue
            if prev is not None:
                try:
                    if float(prev) == float(s['score']):
                        continue
                except (TypeError, ValueError):
                    pass
            writes.append({
                'a1': f"{letter}{s['row']}",
                'value': s['score'],
                'kind': 'score',
                'student_id': s.get('student_id'),
                'display': cp.get('display'),
            })
    return writes


# ── Phase 2: official full-layout workbook from Classroom mapping ────────────

KIND_ORDER = ['HW', 'CW', 'CT', 'PW', 'P-MCQ', 'P-ESS', 'P-MIX', 'P-PRAC']
COLS_PER_KIND = 12  # enough free slots for a term without a live sheet


def term_number(term) -> int | None:
    if term in (1, 2, 3):
        return int(term)
    if isinstance(term, float) and term in (1.0, 2.0, 3.0):
        return int(term)
    m = re.search(r'([123])', str(term or ''))
    return int(m.group(1)) if m else None


def normalize_academic_year(year: str) -> str:
    """Normalize to PEACE form accepted by Module B (e.g. 2026/27 or 2026/2027)."""
    text = str(year or '').strip().replace('_', '/')
    m = re.fullmatch(r'(20\d{2})\s*/\s*(\d{2}|20\d{2})', text)
    if not m:
        # Also accept 202627 glued
        m2 = re.fullmatch(r'(20\d{2})(\d{2})', re.sub(r'[^0-9]', '', text))
        if m2:
            y1, y2 = m2.group(1), m2.group(2)
            if int(y2) == (int(y1) + 1) % 100:
                return f'{y1}/{y2}'
        raise ValueError(
            f'Academic year must look like 2026/27 or 2026/2027 (got {year!r}).'
        )
    y1, y2 = m.group(1), m.group(2)
    short = int(y2) % 100
    if short != (int(y1) + 1) % 100:
        raise ValueError(f'Academic year years are not consecutive: {year!r}.')
    return f'{y1}/{y2}' if len(y2) == 2 else f'{y1}/{y2}'


def official_sheet_title(year: str, term: int) -> str:
    year_n = normalize_academic_year(year)
    m = re.fullmatch(r'(20\d{2})/(\d{2}|20\d{2})', year_n)
    y1 = m.group(1)
    y2 = f'{int(m.group(2)) % 100:02d}'
    return f'Scoresheet {y1}{y2} Term {term}'


def _meta_mismatch_warnings(meta: dict, sheet_info: dict) -> list[str]:
    warnings = []
    cls_m = str(meta.get('class_name') or '').strip()
    cls_p = str(sheet_info.get('class_name') or '').strip()
    if cls_m and cls_p and cls_m.casefold() != cls_p.casefold():
        warnings.append(f'Class mismatch: Classroom “{cls_m}” vs PEACE “{cls_p}”.')

    term_m = term_number(meta.get('term'))
    term_p = sheet_info.get('term')
    if term_m and term_p and term_m != term_p:
        warnings.append(f'Term mismatch: Classroom Term {term_m} vs PEACE Term {term_p}.')

    try:
        year_m = normalize_academic_year(meta.get('academic_year') or '')
    except ValueError:
        year_m = ''
    year_p = str(sheet_info.get('academic_year') or '').strip()
    if year_m and year_p:
        try:
            year_p_n = normalize_academic_year(year_p)
        except ValueError:
            year_p_n = year_p
        # Compare by start year + short end
        def parts(y):
            mm = re.fullmatch(r'(20\d{2})/(\d{2}|20\d{2})', y)
            return (mm.group(1), f'{int(mm.group(2)) % 100:02d}') if mm else (y, '')
        if parts(year_m) != parts(year_p_n):
            warnings.append(
                f'Academic year mismatch: Classroom “{meta.get("academic_year")}” '
                f'vs PEACE “{year_p}”.'
            )
    return warnings


def build_official_workbook_bytes(
    students: list[dict],
    assessments: list[dict],
    mapping_dict: dict,
    slot_key_to_section: dict,
    meta: dict,
) -> tuple[bytes, dict]:
    """Build a Module-B-readable official PEACE scoresheet from Classroom mapping.

    Returns (xlsx_bytes, plan). Does not require an existing PEACE Google Sheet.
    """
    term = term_number(meta.get('term'))
    if term not in (1, 2, 3):
        raise ValueError('Set Term to 1, 2, or 3 (or “Term 1”) before official export.')
    year = normalize_academic_year(meta.get('academic_year') or '')
    class_name = str(meta.get('class_name') or '').strip()
    subject = str(meta.get('subject') or '').strip()
    subject_id = str(meta.get('subject_id') or '').strip()
    if not class_name or not subject or not subject_id:
        raise ValueError('Class name, subject, and subject ID are required for official PEACE export.')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}', class_name):
        raise ValueError(f'Class name is not PEACE-safe: {class_name!r}.')

    # Collect Classroom students with resolvable IDs
    roster_students = []
    seen_ids = set()
    for st in students:
        sid = _student_id_from_email(str(st.get('Email Address', '')))
        surname = str(st.get('Surname', '')).strip()
        first = str(st.get('First Name', '')).strip()
        if not sid or not surname:
            continue
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        sex = str(st.get('Sex', '') or st.get('Gender', '') or '').strip().upper()[:1]
        if sex not in ('M', 'F'):
            sex = 'M'
        roster_students.append({
            'student_id': sid,
            'surname': surname,
            'other': first,
            'sex': sex,
            'classroom': st,
        })
    if not roster_students:
        raise ValueError(
            'No students with resolvable Student IDs for official PEACE export. '
            'Column C must yield IDs like 12207-074.'
        )

    wb = Workbook()
    ws = wb.active
    ws.title = official_sheet_title(year, term)

    # Metadata block (Module B reads J1/J2/J4/J5)
    labels = {
        1: 'Class', 2: 'Subject', 3: 'Class Size', 4: 'Academic Year',
        5: 'Term', 6: 'Teacher(s)',
    }
    for r, label in labels.items():
        ws.cell(r, 9).value = label
    ws.cell(1, 10).value = class_name
    ws.cell(2, 10).value = subject
    ws.cell(3, 10).value = len(roster_students)
    ws.cell(4, 10).value = year
    ws.cell(5, 10).value = term
    ws.cell(6, 10).value = str(meta.get('teacher') or '').strip()

    ws.cell(10, 10).value = 'Assignment Tag'
    ws.cell(11, 10).value = 'Week of Entry in ISMS'
    ws.cell(12, 10).value = 'Total Mark for Assessment       [Den]'

    for c, h in enumerate(HEADERS, start=1):
        ws.cell(HEADER_ROW, c).value = h

    # Assessment kind blocks K…
    col = FIRST_ASSESS_COL
    for kind in KIND_ORDER:
        for _ in range(COLS_PER_KIND):
            if col > LAST_ASSESS_COL:
                break
            ws.cell(HEADER_ROW, col).value = kind
            col += 1

    for i, st in enumerate(roster_students):
        r = STUDENT_START + i
        ws.cell(r, 1).value = i + 1
        ws.cell(r, 2).value = term
        ws.cell(r, 3).value = subject_id
        ws.cell(r, 4).value = class_name
        ws.cell(r, 5).value = True
        ws.cell(r, 6).value = 'Active'
        ws.cell(r, 7).value = st['sex']
        ws.cell(r, 8).value = st['student_id']
        ws.cell(r, 9).value = st['surname']
        ws.cell(r, 10).value = st['other']

    buf = io.BytesIO()
    wb.save(buf)
    skeleton = buf.getvalue()

    formula_wb, formula_sheet, cached_sheet, _ = load_peace_pair(skeleton)
    info = read_peace_roster(formula_sheet, cached_sheet)
    plan = build_write_plan(
        info, students, assessments, mapping_dict, slot_key_to_section, meta,
    )
    if not plan.get('writable'):
        detail = '; '.join(plan.get('errors') or ['unknown'])
        raise ValueError(f'Could not build an official PEACE workbook: {detail}')
    fill_previous_values(formula_sheet, plan, cached_sheet)
    out = apply_write_plan(formula_wb, formula_sheet, plan)
    return out, plan
