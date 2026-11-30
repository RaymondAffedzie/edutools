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
    'homework': 'Homework', 'classwork': 'Classwork',
    'class test': 'ClassTest', 'classtest': 'ClassTest',
    'project': 'Project', 'mcq': 'MCQ', 'essay': 'Essay',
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
    'surname', 'last name', 'first name', 'firstname', 'given name',
    'email', 'email address', 'id', 'student id', '',
}
REQUIRED_STUDENT_COLS = ['Surname', 'First Name', 'Email Address']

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


def _year_code_from_raw(year_raw: str) -> str:
    year_raw = (year_raw or '').strip()
    if '/' not in year_raw:
        return year_raw
    a, b = year_raw.split('/', 1)
    a, b = a.strip(), b.strip()
    return f"20{a}_{b}" if len(a) == 2 else f"{a}_{b}"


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


def parse_classroom_csv(file_bytes: bytes) -> dict:
    """Parse a Google Classroom / Giblib detailed-scores CSV.

    Returns a dict with assessments, students (records), headers, points,
    detected term/year, and student_count.
    Raises ValueError on validation failure.
    """
    try:
        raw = pd.read_csv(io.BytesIO(file_bytes), header=None, dtype=str)
    except Exception as e:
        raise ValueError(f'Could not read CSV: {e}') from e

    if len(raw) < 4:
        raise ValueError(
            'CSV must have at least 4 rows (headers, dates, points, 1+ students).'
        )

    headers = _dedupe_headers(raw.iloc[0].tolist())
    points_row = raw.iloc[2].tolist()
    student_df = raw.iloc[3:].copy()
    student_df.columns = headers
    student_df = student_df.reset_index(drop=True).fillna('').astype(str)

    for col in REQUIRED_STUDENT_COLS:
        if col not in headers:
            raise ValueError(f'Missing required column: "{col}"')

    assessments = []
    for col_idx, col in enumerate(headers):
        if col in REQUIRED_STUDENT_COLS or not str(col).strip():
            continue
        m = COLUMN_RE.match(str(col).strip())
        if not m:
            # Also accept " - " style used by PEACE parser for non-regex edge cases
            if ' - ' not in str(col) and '\u2013' not in str(col):
                continue
            # Fallback: try PEACE-style split
            sep = ' - ' if ' - ' in str(col) else '\u2013'
            code, label = str(col).split(sep, 1)
            parts = code.strip().split('.')
            if len(parts) < 2:
                continue
            try:
                term, week = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            lesson = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
            year = parts[3].strip() if len(parts) >= 4 else ''
            label = label.strip()
        else:
            term, week, lesson, year, label = m.groups()
            term, week, lesson = int(term), int(week), int(lesson)
            year, label = year.strip(), label.strip()

        atype = detect_atype(label)
        is_prog = label.lower().startswith('progressive')
        cat = 'progressive' if is_prog else ('standard' if atype else 'ambiguous')

        pts_raw = points_row[col_idx] if col_idx < len(points_row) else ''
        try:
            pts = float(pts_raw) if pts_raw and str(pts_raw).strip() not in ('', 'nan') else 0.0
        except (ValueError, TypeError):
            pts = 0.0

        assessments.append({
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
        })

    if not assessments:
        raise ValueError(
            'No valid assessment columns found (expected format: "T.W.L.YY/YY - Type Name").'
        )

    students = student_df.to_dict(orient='records')
    ty_counts = Counter(
        (a['term'], a['year_code']) for a in assessments if a.get('year_code')
    )
    if ty_counts:
        dominant_term, dominant_year = ty_counts.most_common(1)[0][0]
    else:
        dominant_term = assessments[0]['term']
        dominant_year = ''

    # Infer class/subject from filename is done by the caller
    return {
        'headers': headers,
        'assessments': assessments,
        'students': students,
        'student_count': len(students),
        'detected_term': dominant_term,
        'detected_year': dominant_year,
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
        row[1] = email.split('@')[0] if '@' in email else email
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
            admission_no = email.split('@')[0] if '@' in email else email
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
)


def clear_ss_session(session_obj):
    for key in SS_SESSION_KEYS:
        session_obj.pop(key, None)
