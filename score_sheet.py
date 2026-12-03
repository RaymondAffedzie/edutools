"""Shared Classroom score-sheet parsing and dual exporters (PEACE + ISMS)."""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections import Counter, defaultdict

import pandas as pd

# ── Assessment / ISMS constants ──────────────────────────────────────────────
ASSESSMENT_TYPES = {
    'homework': 'Homework', 'classwork': 'Classwork', 'class work': 'Classwork',
    'class test': 'ClassTest', 'classtest': 'ClassTest',
    'project': 'Project', 'group project': 'Project', 'assignment': 'Project',
    'mcq': 'MCQ', 'essay': 'Essay',
    'mixed': 'Mixed', 'orals': 'Orals', 'oral': 'Orals',
}
ALL_TYPES = ['Homework', 'Classwork', 'ClassTest', 'Project', 'MCQ', 'Essay', 'Mixed', 'Orals']
OUTPUT_COLUMNS = [
    'AdmissionNo', 'StudentName', 'Class', 'SubjectID',
    'Homework', 'Classwork', 'ClassTest', 'Project',
    'Attendance', 'Participation', 'Effort', 'Qualitywork',
    'Attitude', 'Performance', 'MCQ', 'Essay', 'Mixed', 'Orals',
]
BEHAVIOURAL_COLS = ['Attendance', 'Participation', 'Effort', 'Qualitywork', 'Attitude', 'Performance']
COLUMN_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)\.([\d/]+)\s*[-\u2013]?\s*(.+)$')
META_COLS = {
    'surname', 'last name', 'first name', 'firstname', 'given name', 'other names',
    'email', 'email address', 'id', 'student id', 'average', 'class average', '',
}
REQUIRED_STUDENT_COLS = ['Surname', 'First Name', 'Email Address']
# Google Classroom Marks export: scores begin at column E (0-based index 4)
GC_SCORE_START_COL = 4
# Classroom column C holds school email / admission ID (matches PEACE Student ID)
STUDENT_ID_RE = re.compile(r'(\d{4,}-\d{2,})')
SCHOOL_EMAIL_DOMAINS = (
    'gcihs.edu.gh',
    'gcihs.edu',
)


def extract_student_id(value: str) -> str:
    """Extract PEACE/ISMS Student ID from Classroom column C (email / ID cell).

    Examples:
      ``12207-074@gcihs.edu.gh`` → ``12207-074``
      ``12207-074gcihs.edu.gh``  → ``12207-074``  (domain glued, no @)
      ``12207-074``              → ``12207-074``
    """
    text = (value or '').strip()
    if not text:
        return ''
    local = text.split('@', 1)[0].strip() if '@' in text else text
    low = local.casefold()
    for domain in SCHOOL_EMAIL_DOMAINS:
        d = domain.casefold()
        if low.endswith(d):
            local = local[: len(local) - len(domain)].rstrip('.@')
            break
        # Also strip a leading dot before domain if present after cut
    local = local.strip()
    if STUDENT_ID_RE.fullmatch(local):
        return local
    # Prefer an admission-number pattern anywhere in the cell
    m = STUDENT_ID_RE.search(text) or STUDENT_ID_RE.search(local)
    if m:
        return m.group(1)
    return local

# PEACE section → ISMS type
SECTION_TO_ISMS = {
    'Homework': 'Homework',
    'Classwork': 'Classwork',
    'Class Test': 'ClassTest',
    'Project': 'Project',
    'MCQ': 'MCQ',
    'Essay': 'Essay',
    'Mixed': 'Mixed',
    'Oral/Practical': 'Orals',
}

PS_MAIN_SECTIONS = ['Homework', 'Classwork', 'Class Test', 'Project']
PS_PROG_SECTIONS = ['MCQ', 'Essay', 'Mixed', 'Oral/Practical']


def fix_name(word: str) -> str:
    return '-'.join(p.capitalize() for p in word.split('-'))


def detect_atype(label: str):
    lower = label.strip().lower()
    for key in sorted(ASSESSMENT_TYPES, key=len, reverse=True):
        if lower.startswith(key):
            return ASSESSMENT_TYPES[key]
    return None


def _is_progressive(label: str) -> bool:
    return 'progressive' in label.strip().lower()


def _year_code_from_raw(year_raw: str) -> str:
    year_raw = (year_raw or '').strip()
    if '/' not in year_raw:
        return year_raw
    a, b = year_raw.split('/', 1)
    a, b = a.strip(), b.strip()
    return f"20{a}_{b}" if len(a) == 2 else f"{a}_{b}"


def _cell(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ''
    text = str(val).strip()
    return '' if text.lower() in ('nan', 'none') else text


def _dedupe_headers(headers) -> list:
    seen: dict[str, int] = {}
    unique = []
    for h in headers:
        key = str(h) if pd.notna(h) else ''
        if key in seen:
            seen[key] += 1
            unique.append(f"{key}.{seen[key]}")
        else:
            seen[key] = 0
            unique.append(key)
    return unique


def _looks_named_header_row(row) -> bool:
    """True when row 0 has named student columns (legacy Giblib layout)."""
    lowered = {_cell(c).lower() for c in row[:6]}
    return 'surname' in lowered or 'last name' in lowered


def _looks_assessment_header(text: str) -> bool:
    text = _cell(text)
    if not text:
        return False
    return bool(COLUMN_RE.match(text)) or (
        ('.' in text.split()[0] if text.split() else False)
        and (' - ' in text or '\u2013' in text)
    )


def _parse_assessment_header(col: str):
    """Return term/week/lesson/year/label or None."""
    col = _cell(col)
    if not col:
        return None
    m = COLUMN_RE.match(col)
    if m:
        term, week, lesson, year, label = m.groups()
        return int(term), int(week), int(lesson), year.strip(), label.strip()

    if ' - ' not in col and '\u2013' not in col:
        return None
    sep = ' - ' if ' - ' in col else '\u2013'
    code, label = col.split(sep, 1)
    parts = code.strip().split('.')
    if len(parts) < 2:
        return None
    try:
        term, week = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    lesson = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
    year = parts[3].strip() if len(parts) >= 4 else ''
    return term, week, lesson, year, label.strip()


def _infer_from_title(title: str) -> tuple[str, str]:
    """Infer (subject_hint, class_name) from 'ICT  (WW) - 11H1' style titles."""
    title = _cell(title)
    if not title:
        return '', ''
    if ' - ' in title:
        left, right = title.rsplit(' - ', 1)
        return left.strip(), right.strip()
    return title, ''


def _infer_year_from_label(label: str) -> str:
    """Extract year_code from 'YEAR 11H1-2026/27' style cells."""
    label = _cell(label)
    m = re.search(r'(\d{2,4})\s*/\s*(\d{2,4})', label)
    if not m:
        return ''
    return _year_code_from_raw(f'{m.group(1)}/{m.group(2)}')


def _build_assessment_entry(col: str, col_idx: int, points_row) -> dict | None:
    parsed = _parse_assessment_header(col)
    if parsed is None:
        return None
    term, week, lesson, year, label = parsed
    atype = detect_atype(label)
    is_prog = _is_progressive(label)
    cat = 'progressive' if is_prog else ('standard' if atype else 'ambiguous')

    pts_raw = points_row[col_idx] if col_idx < len(points_row) else ''
    pts_raw = _cell(pts_raw)
    try:
        pts = float(pts_raw) if pts_raw else 0.0
    except (ValueError, TypeError):
        pts = 0.0

    return {
        'id': str(uuid.uuid4()),
        'display': col,
        'original_header': col,
        'input_col': col,
        'index': col_idx,
        'points': pts,
        'week': week,
        'term': term,
        'lesson': lesson,
        'year': year,
        'year_code': _year_code_from_raw(year),
        'label': label,
        'atype': atype,
        'category': cat,
    }


def _build_slots():
    slots = []
    for sec in PS_MAIN_SECTIONS:
        for i in range(1, 11):
            slots.append({
                'section': sec, 'slot': str(i), 'is_total': False,
                'key': f"{sec.lower().replace(' ', '')}_{i}",
            })
        slots.append({
            'section': sec, 'slot': 'Total', 'is_total': True,
            'key': f"{sec.lower().replace(' ', '')}_total",
        })
    for sec in PS_PROG_SECTIONS:
        for i in range(1, 3):
            slots.append({
                'section': sec, 'slot': str(i), 'is_total': False,
                'key': f"{sec.lower().replace('/', '')}_{i}",
            })
    return slots


PS_SLOTS = _build_slots()
PS_TOTAL_COLS = 4 + len(PS_SLOTS)


def _build_header_row():
    headers = ['S/N', 'Student ID', 'Surname', 'First & Other Names']
    for s in PS_SLOTS:
        if s['is_total']:
            headers.append(f"{s['section']} Total")
        else:
            headers.append(f"{s['section']} {s['slot']}")
    return headers


PS_HEADER_ROW = _build_header_row()

SLOT_KEY_TO_SECTION = {
    s['key']: s['section'] for s in PS_SLOTS if not s['is_total']
}


def _parse_legacy_named_csv(raw) -> dict:
    """Legacy layout: row0 named headers, row1 dates, row2 points, row3+ students."""
    headers = _dedupe_headers([_cell(h) for h in raw.iloc[0].tolist()])
    points_row = [_cell(v) for v in raw.iloc[2].tolist()]
    student_df = raw.iloc[3:].copy()
    student_df.columns = headers
    student_df = student_df.reset_index(drop=True).fillna('').astype(str)

    # Normalize common aliases to canonical keys
    rename = {}
    for h in headers:
        low = h.lower()
        if low in ('surname', 'last name') and 'Surname' not in student_df.columns:
            rename[h] = 'Surname'
        elif low in ('first name', 'firstname', 'given name', 'other names') and 'First Name' not in student_df.columns:
            rename[h] = 'First Name'
        elif low in ('email', 'email address') and 'Email Address' not in student_df.columns:
            rename[h] = 'Email Address'
    if rename:
        student_df = student_df.rename(columns=rename)
        headers = [rename.get(h, h) for h in headers]

    for col in REQUIRED_STUDENT_COLS:
        if col not in student_df.columns:
            raise ValueError(f'Missing required column: "{col}"')

    assessments = []
    for col_idx, col in enumerate(headers):
        if col in REQUIRED_STUDENT_COLS or col.lower() in META_COLS:
            continue
        entry = _build_assessment_entry(col, col_idx, points_row)
        if entry:
            assessments.append(entry)

    students = []
    for _, row in student_df.iterrows():
        surname = _cell(row.get('Surname', ''))
        email = _cell(row.get('Email Address', ''))
        if not surname and not email:
            continue
        if surname.lower() in ('class average', 'average'):
            continue
        students.append({k: _cell(v) for k, v in row.to_dict().items()})

    return {
        'headers': headers,
        'assessments': assessments,
        'students': students,
        'inferred_class': '',
        'inferred_subject': '',
        'format': 'legacy_named',
    }


def _parse_classroom_marks_csv(raw) -> dict:
    """Google Classroom Marks export (positional A–D + codes on row 2).

    Row 0: subject / class title (optional dates in trailing cells)
    Row 1: assessment codes from column E; A may hold YEAR … label
    Row 2: max points from column E
    Row 3: empty
    Row 4: class average
    Row 5+: students — A surname, B other names, C email/ID, D average, E+ scores
    """
    if len(raw) < 6:
        raise ValueError(
            'Classroom Marks CSV must include title, assessment, points, '
            'blank, average, and student rows.'
        )

    title = _cell(raw.iat[0, 0])
    inferred_subject, inferred_class = _infer_from_title(title)
    year_label = _cell(raw.iat[1, 0])
    sheet_year = _infer_year_from_label(year_label)

    # Prefer class from YEAR label when title class is empty
    year_class_m = re.search(r'YEAR\s+([^\s-]+)', year_label, re.I)
    if year_class_m and not inferred_class:
        inferred_class = year_class_m.group(1)

    header_row = [_cell(v) for v in raw.iloc[1].tolist()]
    points_row = [_cell(v) for v in raw.iloc[2].tolist()]

    # Build synthetic unique headers for score columns
    synthetic = ['Surname', 'First Name', 'Email Address', 'Average']
    assessments = []
    score_headers = []
    for col_idx in range(GC_SCORE_START_COL, len(header_row)):
        col = header_row[col_idx]
        if not _looks_assessment_header(col):
            # Keep placeholder so column indices stay aligned
            score_headers.append(f'__skip_{col_idx}')
            continue
        # Deduplicate display names
        display = col
        n = 1
        existing = {a['original_header'] for a in assessments}
        while display in existing:
            n += 1
            display = f'{col}.{n}'
        entry = _build_assessment_entry(display, col_idx, points_row)
        if not entry:
            score_headers.append(f'__skip_{col_idx}')
            continue
        # Preserve original display text for UI (without .n suffix if first)
        entry['display'] = col
        entry['original_header'] = display
        entry['input_col'] = display
        if sheet_year and not entry['year_code']:
            entry['year_code'] = sheet_year
        assessments.append(entry)
        score_headers.append(display)

    headers = synthetic + score_headers

    # Find first student row: after blank + class average rows
    start_row = 5
    for ridx in range(3, min(len(raw), 10)):
        c0 = _cell(raw.iat[ridx, 0]).lower()
        if c0 in ('', 'class average', 'average'):
            continue
        # Likely a student once we have a non-meta first cell
        start_row = ridx
        break

    students = []
    width = int(raw.shape[1])
    for ridx in range(start_row, len(raw)):
        row_vals = [_cell(raw.iat[ridx, c]) for c in range(width)]
        surname = row_vals[0] if row_vals else ''
        first = row_vals[1] if len(row_vals) > 1 else ''
        email = row_vals[2] if len(row_vals) > 2 else ''
        if not surname and not email:
            continue
        if surname.lower() in ('class average', 'average', 'open classroom'):
            continue
        record = {
            'Surname': surname,
            'First Name': first,
            'Email Address': email,
            'Average': row_vals[3] if len(row_vals) > 3 else '',
        }
        for col_idx, header in enumerate(score_headers, start=GC_SCORE_START_COL):
            if header.startswith('__skip_'):
                continue
            record[header] = row_vals[col_idx] if col_idx < len(row_vals) else ''
        students.append(record)

    return {
        'headers': headers,
        'assessments': assessments,
        'students': students,
        'inferred_class': inferred_class,
        'inferred_subject': inferred_subject,
        'format': 'classroom_marks',
    }


def parse_classroom_csv(file_bytes: bytes) -> dict:
    """Parse a Google Classroom Marks export or legacy named-header CSV.

    Returns assessments, students, detected term/year, and optional inferred
    class/subject. Raises ValueError on validation failure.
    """
    try:
        raw = pd.read_csv(io.BytesIO(file_bytes), header=None, dtype=str)
    except Exception as e:
        raise ValueError(f'Could not read CSV: {e}') from e

    if len(raw) < 4:
        raise ValueError(
            'CSV must have at least 4 rows (headers/meta, points, and students).'
        )

    row0 = raw.iloc[0].tolist()
    if _looks_named_header_row(row0):
        parsed = _parse_legacy_named_csv(raw)
    else:
        # Classroom Marks: assessment codes live on row 1 from column E
        row1 = raw.iloc[1].tolist() if len(raw) > 1 else []
        has_codes = any(
            _looks_assessment_header(_cell(c))
            for c in row1[GC_SCORE_START_COL:GC_SCORE_START_COL + 5]
        )
        if not has_codes:
            raise ValueError(
                'Unrecognized CSV layout. Expected Google Classroom Marks export '
                '(assessment codes on row 2 from column E) or a named-header sheet '
                'with Surname / First Name / Email Address columns.'
            )
        parsed = _parse_classroom_marks_csv(raw)

    assessments = parsed['assessments']
    students = parsed['students']
    if not assessments:
        raise ValueError(
            'No valid assessment columns found (expected format: "T.W.L.YY/YY - Type Name").'
        )
    if not students:
        raise ValueError('No student rows found in the CSV.')

    ty_counts = Counter(
        (a['term'], a['year_code']) for a in assessments if a.get('year_code')
    )
    if ty_counts:
        dominant_term, dominant_year = ty_counts.most_common(1)[0][0]
    else:
        dominant_term = assessments[0]['term']
        dominant_year = assessments[0].get('year_code', '')

    return {
        'headers': parsed['headers'],
        'assessments': assessments,
        'students': students,
        'student_count': len(students),
        'detected_term': dominant_term,
        'detected_year': dominant_year,
        'inferred_class': parsed.get('inferred_class', ''),
        'inferred_subject': parsed.get('inferred_subject', ''),
        'format': parsed.get('format', ''),
    }


def isms_type_for_slot(slot_key: str) -> str | None:
    section = SLOT_KEY_TO_SECTION.get(slot_key)
    return SECTION_TO_ISMS.get(section) if section else None


def build_peace_rows(students, assessments, mapping_dict, meta) -> list[list]:
    """Build PEACE sheet rows (meta + header + students)."""
    assess_map = {a['id']: a for a in assessments}

    def empty():
        return [''] * PS_TOTAL_COLS

    r0 = empty()
    r0[0] = 'Class';         r0[1] = meta.get('class_name', '')
    r0[2] = 'Academic Year'; r0[3] = meta.get('academic_year', '')
    r0[4] = 'Term';          r0[5] = meta.get('term', '')
    r0[6] = 'Class Size';    r0[7] = str(meta.get('class_size', len(students)))
    r0[8] = 'Subject';       r0[9] = meta.get('subject', '')

    r_tag = empty(); r_tag[0] = 'Assignment Tag'
    r_week = empty(); r_week[0] = 'Week of Entry in ISMS'
    r_mark = empty(); r_mark[0] = 'Total Mark for Assessment [Den]'

    for pos, slot in enumerate(PS_SLOTS):
        col_i = 4 + pos
        if slot['is_total']:
            r_tag[col_i] = 'Section Total'
            continue
        aid = mapping_dict.get(slot['key'])
        if aid and aid in assess_map:
            a = assess_map[aid]
            r_tag[col_i] = a['original_header']
            r_week[col_i] = str(a['week'])
            r_mark[col_i] = str(a['points'])

    rows = [r0, r_tag, r_week, r_mark, PS_HEADER_ROW[:]]

    for s_idx, student in enumerate(students):
        row = empty()
        row[0] = str(s_idx + 1)
        email = str(student.get('Email Address', ''))
        row[1] = extract_student_id(email)
        row[2] = str(student.get('Surname', ''))
        row[3] = str(student.get('First Name', ''))

        for pos, slot in enumerate(PS_SLOTS):
            col_i = 4 + pos
            if slot['is_total']:
                sec = slot['section']
                total = 0.0
                had_score = False
                for sub_slot in PS_SLOTS:
                    if sub_slot['section'] == sec and not sub_slot['is_total']:
                        sub_aid = mapping_dict.get(sub_slot['key'])
                        if sub_aid and sub_aid in assess_map:
                            orig = assess_map[sub_aid]['input_col']
                            val = student.get(orig, '')
                            try:
                                total += float(val)
                                had_score = True
                            except (ValueError, TypeError):
                                pass
                row[col_i] = f'{total:.2f}' if had_score else ''
            else:
                aid = mapping_dict.get(slot['key'])
                if aid and aid in assess_map:
                    orig = assess_map[aid]['input_col']
                    val = student.get(orig, '')
                    row[col_i] = (
                        '' if (val is None or str(val).strip() in ('', 'nan', 'None'))
                        else str(val)
                    )
        rows.append(row)
    return rows


def peace_csv_bytes(students, assessments, mapping_dict, meta) -> tuple[bytes, str]:
    rows = build_peace_rows(students, assessments, mapping_dict, meta)
    output = io.StringIO()
    writer = csv.writer(output)
    for row in rows:
        writer.writerow(row)
    filename = (
        f"{meta.get('class_name', 'CLASS')} PEACE SHEET "
        f"{meta.get('academic_year', '')} {meta.get('term', '')}.csv"
    )
    return output.getvalue().encode('utf-8-sig'), filename


def build_isms_column_map(assessments, mapping_dict, isms_overrides) -> list[dict]:
    """Derive ISMS column_map entries from PEACE slots + optional overrides.

    isms_overrides: {assessment_id: {isms_week, isms_type, conflict_action}}
    """
    assess_map = {a['id']: a for a in assessments}
    column_map = []

    for slot_key, aid in mapping_dict.items():
        if not aid or aid not in assess_map:
            continue
        a = assess_map[aid]
        default_type = isms_type_for_slot(slot_key)
        if not default_type:
            continue
        ov = (isms_overrides or {}).get(aid, {})
        week = int(ov.get('isms_week') or a['week'])
        atype = ov.get('isms_type') or default_type
        conflict_action = ov.get('conflict_action') or 'first'
        column_map.append({
            'assessment_id': aid,
            'source_index': a['index'],
            'original': a['original_header'],
            'input_col': a['input_col'],
            'output_week': week,
            'output_type': atype,
            'action': 'include',
            'conflict_action': conflict_action,
        })
    return column_map


def generate_isms_weekly(
    students,
    column_map,
    class_name: str,
    subject_id: str,
    weeks: list[int] | None = None,
) -> list[dict]:
    """Generate ISMS weekly CSV contents.

    Returns list of {week, filename, content, students}.
    """
    active = [cm for cm in column_map if cm.get('action') != 'skip']
    if not active:
        raise ValueError('No assessments mapped for ISMS export.')

    week_type_map = defaultdict(lambda: defaultdict(list))
    for cm in active:
        week_type_map[int(cm['output_week'])][cm['output_type']].append(cm)

    target_weeks = weeks or sorted(week_type_map.keys())
    if not target_weeks:
        raise ValueError('No weeks selected for ISMS export.')

    generated = []
    for week in target_weeks:
        type_cols = week_type_map.get(week, {})
        output_rows = []
        for student in students:
            email = str(student.get('Email Address', '')).strip()
            admission_no = extract_student_id(email)
            surname = str(student.get('Surname', '')).strip()
            firstname = str(student.get('First Name', '')).strip()
            student_name = (
                f"{' '.join(fix_name(w) for w in surname.split())} {firstname}"
            ).strip()

            out = {
                'AdmissionNo': admission_no,
                'StudentName': student_name,
                'Class': class_name,
                'SubjectID': subject_id,
            }

            for atype in ALL_TYPES:
                cms = type_cols.get(atype, [])
                if not cms:
                    out[atype] = ''
                    continue
                conflict_action = cms[0].get('conflict_action', 'first')
                if conflict_action == 'sum':
                    total = 0
                    for cm in cms:
                        raw = str(student.get(cm['input_col'], '')).strip()
                        try:
                            total += float(raw) if raw else 0
                        except ValueError:
                            pass
                    out[atype] = str(int(total))
                else:
                    raw = str(student.get(cms[0]['input_col'], '')).strip()
                    try:
                        out[atype] = str(int(float(raw))) if raw else '0'
                    except ValueError:
                        out[atype] = '0'

            for b in BEHAVIOURAL_COLS:
                out[b] = '1'
            output_rows.append(out)

        output_rows.sort(key=lambda r: r['StudentName'].lower())
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=OUTPUT_COLUMNS)
        w.writeheader()
        w.writerows(output_rows)

        base = (subject_id or 'Subject').replace('-', '_')
        filename = f'{base}_{class_name}_Week_{week}.csv'
        generated.append({
            'week': week,
            'filename': filename,
            'content': buf.getvalue(),
            'students': len(output_rows),
        })
    return generated


SS_SESSION_KEYS = (
    'ss_assessments',
    'ss_students',
    'ss_student_count',
    'ss_detected_term',
    'ss_detected_year',
    'ss_mapping',
    'ss_isms_overrides',
    'ss_metadata',
    'ss_filename',
    'ss_inferred_class',
    'ss_inferred_subject',
    'ss_peace_plan',
    'ss_peace_xlsx',
    'ss_peace_xlsx_key',
    'ss_peace_sid',
    'ss_peace_applied',
)


def clear_ss_session(session_obj):
    for key in SS_SESSION_KEYS:
        session_obj.pop(key, None)
