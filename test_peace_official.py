"""Tests for official PEACE column alignment and populate planning."""

from __future__ import annotations

import io
import unittest
from pathlib import Path

from openpyxl import Workbook

import peace_official as po
import score_sheet as ss

SAMPLE_PEACE = Path(
    '/home/ubuntu/.cursor/projects/agent-repos-GCIHS-Results-Automation-Staff/uploads/'
    '11H1_PEACE_SHEET_Information_and_Communications_Technology__2026_27_Term_1__1d1e.xlsx'
)


def _make_official_workbook(
    *,
    students: list[dict],
    assess_kinds: list[str] | None = None,
) -> bytes:
    """Minimal official PEACE scoresheet compatible with peace_connector layout."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'scoresheet20262027term1'

    ws.cell(1, 10).value = '11H1'
    ws.cell(2, 10).value = 'ICT'
    ws.cell(4, 10).value = '2026/2027'
    ws.cell(5, 10).value = 1

    for c, h in enumerate(po.HEADERS, start=1):
        ws.cell(po.HEADER_ROW, c).value = h

    kinds = assess_kinds or ['HW', 'HW', 'CW', 'CT', 'PW', 'P-MCQ', 'P-ESS', 'P-MIX', 'P-PRAC']
    for i, kind in enumerate(kinds):
        col = po.FIRST_ASSESS_COL + i
        ws.cell(po.HEADER_ROW, col).value = kind

    for i, st in enumerate(students):
        r = po.STUDENT_START + i
        ws.cell(r, 1).value = i + 1
        ws.cell(r, 2).value = 1
        ws.cell(r, 3).value = 'ICT01'
        ws.cell(r, 4).value = '11H1'
        ws.cell(r, 5).value = st.get('my_students', True)
        ws.cell(r, 6).value = st.get('status', 'active')
        ws.cell(r, 7).value = st.get('sex', 'M')
        ws.cell(r, 8).value = st['student_id']
        ws.cell(r, 9).value = st.get('surname', 'Doe')
        ws.cell(r, 10).value = st.get('other', 'Jane')

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class PeaceOfficialTests(unittest.TestCase):
    def test_roster_filters_inactive(self):
        raw = _make_official_workbook(students=[
            {'student_id': '1001', 'surname': 'Alpha', 'other': 'A'},
            {'student_id': '1002', 'surname': 'Beta', 'other': 'B', 'status': 'inactive'},
            {'student_id': '1003', 'surname': 'Gamma', 'other': 'G', 'my_students': False},
        ])
        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)
        self.assertEqual(set(info['roster']), {'1001'})
        self.assertEqual(info['excluded'], 2)

    def test_plan_matches_email_local_part_and_writes_week_denom(self):
        raw = _make_official_workbook(students=[
            {'student_id': 'stu001', 'surname': 'Smith', 'other': 'Ann'},
            {'student_id': 'stu002', 'surname': 'Jones', 'other': 'Bob'},
        ])
        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)

        students = [
            {
                'Surname': 'Smith', 'First Name': 'Ann',
                'Email Address': 'stu001@school.edu',
                'HW1': '8', 'CW1': '7',
            },
            {
                'Surname': 'Jones', 'First Name': 'Bob',
                'Email Address': 'stu002@school.edu',
                'HW1': '9', 'CW1': '6',
            },
        ]
        assessments = [
            {
                'id': 'a1', 'display': 'Homework 1', 'week': 3, 'points': 10,
                'input_col': 'HW1',
            },
            {
                'id': 'a2', 'display': 'Classwork 1', 'week': 3, 'points': 10,
                'input_col': 'CW1',
            },
        ]
        mapping = {
            'homework_1': 'a1',
            'classwork_1': 'a2',
        }
        meta = {
            'class_name': '11H1', 'subject': 'ICT', 'subject_id': 'ICT01',
            'academic_year': '2026/2027', 'term': 'Term 1',
        }

        plan = po.build_write_plan(
            info, students, assessments, mapping, ss.SLOT_KEY_TO_SECTION, meta,
        )
        self.assertTrue(plan['writable'], plan['errors'])
        self.assertEqual(plan['matched_students'], 2)
        self.assertEqual(len(plan['column_plans']), 2)

        kinds = {cp['kind'] for cp in plan['column_plans']}
        self.assertEqual(kinds, {'HW', 'CW'})
        for cp in plan['column_plans']:
            self.assertEqual(cp['week'], 3)
            self.assertEqual(cp['week_tag'], 3)  # numeric tag
            self.assertEqual(cp['denominator'], 10)
            self.assertEqual(cp['match_mode'], 'empty')
            self.assertTrue(cp['needs_tag'])
            self.assertTrue(cp['needs_assignment_tag'])
            self.assertTrue(cp['assignment_tag'])
            self.assertEqual(len(cp['scores']), 2)

        wb, sheet = po.load_peace_workbook(raw)
        po.fill_previous_values(sheet, plan)
        out = po.apply_write_plan(wb, sheet, plan)
        _, sheet2, cached2, _ = po.load_peace_pair(out)
        info2 = po.read_peace_roster(sheet2, cached2)
        hw_cols = [c for c in info2['columns'] if c['kind'] == 'HW' and c['week'] == 3]
        cw_cols = [c for c in info2['columns'] if c['kind'] == 'CW' and c['week'] == 3]
        self.assertEqual(len(hw_cols), 1)
        self.assertEqual(len(cw_cols), 1)
        self.assertEqual(hw_cols[0]['denominator'], 10)
        self.assertEqual(cw_cols[0]['denominator'], 10)
        self.assertEqual(hw_cols[0]['assignment_tag'], 'Homework 1')
        self.assertEqual(cw_cols[0]['assignment_tag'], 'Classwork 1')
        self.assertEqual(
            sheet2.cell(po.ASSIGNMENT_TAG_ROW, hw_cols[0]['col']).value,
            'Homework 1',
        )

        r1 = info2['roster']['stu001']['row']
        r2 = info2['roster']['stu002']['row']
        self.assertEqual(sheet2.cell(r1, hw_cols[0]['col']).value, 8)
        self.assertEqual(sheet2.cell(r2, hw_cols[0]['col']).value, 9)
        self.assertEqual(sheet2.cell(r1, cw_cols[0]['col']).value, 7)
        self.assertEqual(sheet2.cell(r2, cw_cols[0]['col']).value, 6)

    def test_reuse_exact_week_and_denom_only(self):
        raw = _make_official_workbook(
            students=[{'student_id': 'stu001'}],
            assess_kinds=['HW', 'HW', 'HW', 'CW', 'CT'],
        )
        wb, sheet = po.load_peace_workbook(raw)
        # Pre-tag first HW as week 5 / denom 10 with a score
        sheet.cell(po.TAG_ROW, po.FIRST_ASSESS_COL).value = 5
        sheet.cell(po.DENOM_ROW, po.FIRST_ASSESS_COL).value = 10
        sheet.cell(po.STUDENT_START, po.FIRST_ASSESS_COL).value = 4
        # Second HW occupied with different denom for same week — must not reuse
        sheet.cell(po.TAG_ROW, po.FIRST_ASSESS_COL + 1).value = 5
        sheet.cell(po.DENOM_ROW, po.FIRST_ASSESS_COL + 1).value = 20
        buf = io.BytesIO()
        wb.save(buf)
        raw = buf.getvalue()

        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)
        students = [{
            'Surname': 'X', 'First Name': 'Y',
            'Email Address': 'stu001@x.edu', 'HW1': '4',
        }]
        # Matching denom → reuse first column
        assessments = [{
            'id': 'a1', 'display': 'HW', 'week': 5, 'points': 10, 'input_col': 'HW1',
        }]
        plan = po.build_write_plan(
            info, students, assessments, {'homework_1': 'a1'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan['writable'], plan['errors'])
        self.assertEqual(plan['column_plans'][0]['col'], po.FIRST_ASSESS_COL)
        self.assertEqual(plan['column_plans'][0]['match_mode'], 'exact')
        self.assertFalse(plan['column_plans'][0]['needs_tag'])
        self.assertFalse(plan['column_plans'][0]['needs_denom'])

        # Different denom → must claim an empty HW column, not overwrite week-5/20
        assessments2 = [{
            'id': 'a2', 'display': 'HW2', 'week': 5, 'points': 15, 'input_col': 'HW1',
        }]
        plan2 = po.build_write_plan(
            info, students, assessments2, {'homework_1': 'a2'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan2['writable'], plan2['errors'])
        self.assertEqual(plan2['column_plans'][0]['match_mode'], 'empty')
        self.assertNotEqual(plan2['column_plans'][0]['col'], po.FIRST_ASSESS_COL)
        self.assertNotEqual(plan2['column_plans'][0]['col'], po.FIRST_ASSESS_COL + 1)

    def test_real_11h1_sheet_roster_and_no_overwrite_wrong_denom(self):
        if not SAMPLE_PEACE.exists():
            self.skipTest('sample PEACE xlsx not available')
        raw = SAMPLE_PEACE.read_bytes()
        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)
        self.assertGreaterEqual(len(info['roster']), 20)
        self.assertIn('12207-074', info['roster'])
        self.assertEqual(info['class_name'], '11H1')

        # Classroom-style students using PEACE IDs as email local-parts
        students = [
            {
                'Surname': 'ADDAE-MENSAH', 'First Name': 'Michael',
                'Email Address': '12207-074@school.edu',
                'HW_NEW': '2', 'CW_NEW': '4',
            },
            {
                'Surname': 'ADDO', 'First Name': 'Belisma',
                'Email Address': '12510-015@school.edu',
                'HW_NEW': '3', 'CW_NEW': '5',
            },
        ]
        # Week 2 HW with denom 10 should NOT reuse K (week 2 denom 3)
        assessments = [
            {'id': 'a1', 'display': 'HW new', 'week': 2, 'points': 10, 'input_col': 'HW_NEW'},
            {'id': 'a2', 'display': 'CW new', 'week': 2, 'points': 8, 'input_col': 'CW_NEW'},
        ]
        plan = po.build_write_plan(
            info, students, assessments,
            {'homework_1': 'a1', 'classwork_1': 'a2'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan['writable'], plan['errors'])
        self.assertEqual(plan['matched_students'], 2)
        letters = {cp['letter'] for cp in plan['column_plans']}
        self.assertNotIn('K', letters)   # existing HW week2 denom 3
        self.assertNotIn('AG', letters)  # existing CW week2 denom 4
        self.assertNotIn('AH', letters)  # existing CW week2 denom 5
        for cp in plan['column_plans']:
            self.assertEqual(cp['match_mode'], 'empty')

        # Exact denom match should reuse K
        plan_exact = po.build_write_plan(
            info, students,
            [{'id': 'a1', 'display': 'HW existing', 'week': 2, 'points': 3, 'input_col': 'HW_NEW'}],
            {'homework_1': 'a1'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan_exact['writable'], plan_exact['errors'])
        self.assertEqual(plan_exact['column_plans'][0]['letter'], 'K')
        self.assertEqual(plan_exact['column_plans'][0]['match_mode'], 'exact')

    def test_unwrap_iferror_fallback(self):
        self.assertEqual(po._unwrap_cell('=IFERROR(__xludf.DUMMYFUNCTION("x"),"Active")'), 'Active')
        self.assertEqual(po._unwrap_cell('=IFERROR(__xludf.DUMMYFUNCTION("""COMPUTED_VALUE"""),"12207-074")'), '12207-074')
        self.assertEqual(po._unwrap_cell(True), True)

    def test_name_fallback_match_when_email_not_peace_id(self):
        """Classroom emails often are not PEACE IDs — match surname + first name."""
        if not SAMPLE_PEACE.exists():
            # Use synthetic sheet
            raw = _make_official_workbook(students=[
                {'student_id': '12207-074', 'surname': 'ADDAE-MENSAH', 'other': 'Michael'},
            ])
        else:
            raw = SAMPLE_PEACE.read_bytes()
        # Prefer the newly uploaded sample if present
        newer = Path(
            '/home/ubuntu/.cursor/projects/agent-repos-GCIHS-Results-Automation-Staff/uploads/'
            '11H1_PEACE_SHEET_Information_and_Communications_Technology__2026_27_Term_1__22cb.xlsx'
        )
        if newer.exists():
            raw = newer.read_bytes()

        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)
        students = [{
            'Surname': 'ADDAE-MENSAH',
            'First Name': 'Michael',
            'Email Address': 'michael.addae@school.edu',  # not the PEACE ID
            'HW1': '2',
        }]
        assessments = [{'id': 'a1', 'display': 'HW', 'week': 3, 'points': 10, 'input_col': 'HW1'}]
        plan = po.build_write_plan(
            info, students, assessments, {'homework_1': 'a1'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan['writable'], plan['errors'])
        self.assertEqual(plan['matched_students'], 1)
        self.assertTrue(any('surname + first name' in w for w in plan['warnings']))

    def test_no_match_gives_clear_error_not_generic_writable(self):
        raw = _make_official_workbook(students=[
            {'student_id': '12207-074', 'surname': 'ADDAE-MENSAH', 'other': 'Michael'},
        ])
        _, sheet, cached, _ = po.load_peace_pair(raw)
        info = po.read_peace_roster(sheet, cached)
        students = [{
            'Surname': 'Smith', 'First Name': 'Ann',
            'Email Address': 'ann.smith@school.edu', 'HW1': '8',
        }]
        assessments = [{'id': 'a1', 'display': 'HW', 'week': 3, 'points': 10, 'input_col': 'HW1'}]
        plan = po.build_write_plan(
            info, students, assessments, {'homework_1': 'a1'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertFalse(plan['writable'])
        self.assertTrue(plan['errors'])
        self.assertIn('No Classroom students matched', plan['errors'][0])

    def test_extract_student_id_from_classroom_column_c(self):
        self.assertEqual(ss.extract_student_id('12207-074@gcihs.edu.gh'), '12207-074')
        self.assertEqual(ss.extract_student_id('12510-001@gcihs.edu.gh'), '12510-001')
        # Domain glued without @ (as staff sometimes see / export)
        self.assertEqual(ss.extract_student_id('12207-074gcihs.edu.gh'), '12207-074')
        self.assertEqual(ss.extract_student_id('12207-074'), '12207-074')
        # Still matches PEACE via _student_id_from_email wrapper
        self.assertEqual(po._student_id_from_email('12510-015@gcihs.edu.gh'), '12510-015')

    def test_real_classroom_csv_ids_match_peace_roster(self):
        csv_path = Path(
            '/home/ubuntu/.cursor/projects/agent-repos-GCIHS-Results-Automation-Staff/uploads/'
            'Marks_ICT___WW__-_11H1_YEAR_11H1-2026-27_30-11-2026_-_Sheet0_7290.csv'
        )
        peace_path = Path(
            '/home/ubuntu/.cursor/projects/agent-repos-GCIHS-Results-Automation-Staff/uploads/'
            '11H1_PEACE_SHEET_Information_and_Communications_Technology__2026_27_Term_1__22cb.xlsx'
        )
        if not csv_path.exists() or not peace_path.exists():
            self.skipTest('real Classroom/PEACE samples not available')
        parsed = ss.parse_classroom_csv(csv_path.read_bytes())
        _, sheet, cached, _ = po.load_peace_pair(peace_path.read_bytes())
        info = po.read_peace_roster(sheet, cached)
        classroom_ids = {ss.extract_student_id(st['Email Address']) for st in parsed['students']}
        self.assertEqual(classroom_ids, set(info['roster']))
        self.assertEqual(len(classroom_ids), 28)

    def test_peace_links_sheet_id(self):
        import peace_links
        sid = peace_links.sheet_id(
            'https://docs.google.com/spreadsheets/d/AbC123_xyz-99/edit'
        )
        self.assertEqual(sid, 'AbC123_xyz-99')
        with self.assertRaises(ValueError):
            peace_links.sheet_id('https://example.com/not-a-sheet')

    def test_normalize_academic_year_and_sheet_title(self):
        self.assertEqual(po.normalize_academic_year('2026/27'), '2026/27')
        self.assertEqual(po.normalize_academic_year('2026_27'), '2026/27')
        self.assertEqual(po.normalize_academic_year('2026/2027'), '2026/2027')
        self.assertEqual(po.official_sheet_title('2026/27', 1), 'Scoresheet 202627 Term 1')
        self.assertEqual(po.term_number('Term 1'), 1)

    def test_iter_plan_cell_writes_tags_denoms_scores(self):
        plan = {
            'column_plans': [{
                'letter': 'K',
                'week_tag': 3,
                'denominator': 10,
                'assignment_tag': '1.3.1.26/27 - Homework 1',
                'needs_assignment_tag': True,
                'needs_tag': True,
                'needs_denom': True,
                'display': '1.3.1.26/27 - Homework 1',
                'scores': [
                    {'row': 14, 'score': 8, 'previous': None, 'student_id': 'a'},
                    {'row': 15, 'score': 9, 'previous': 9, 'student_id': 'b'},  # skip noop
                ],
            }],
        }
        writes = po.iter_plan_cell_writes(plan)
        a1s = [w['a1'] for w in writes]
        self.assertEqual(a1s, ['K10', 'K11', 'K12', 'K14'])
        self.assertEqual(writes[0]['value'], '1.3.1.26/27 - Homework 1')
        self.assertEqual(writes[0]['kind'], 'assignment_tag')
        self.assertEqual(writes[1]['value'], 3)
        self.assertEqual(writes[2]['value'], 10)
        self.assertEqual(writes[3]['value'], 8)

    def test_meta_mismatch_warnings(self):
        warnings = po._meta_mismatch_warnings(
            {'class_name': '11H1', 'term': 'Term 1', 'academic_year': '2026/27'},
            {'class_name': '11H2', 'term': 2, 'academic_year': '2025/26'},
        )
        self.assertTrue(any('Class mismatch' in w for w in warnings))
        self.assertTrue(any('Term mismatch' in w for w in warnings))
        self.assertTrue(any('Academic year mismatch' in w for w in warnings))

    def test_build_official_workbook_module_b_readable(self):
        students = [
            {
                'Surname': 'Smith', 'First Name': 'Ann',
                'Email Address': '12207-074@gcihs.edu.gh',
                'Sex': 'F', 'HW1': '8', 'CW1': '7',
            },
            {
                'Surname': 'Jones', 'First Name': 'Bob',
                'Email Address': '12510-015@gcihs.edu.gh',
                'Sex': 'M', 'HW1': '9', 'CW1': '6',
            },
        ]
        assessments = [
            {'id': 'a1', 'display': 'Homework 1', 'week': 3, 'points': 10, 'input_col': 'HW1'},
            {'id': 'a2', 'display': 'Classwork 1', 'week': 3, 'points': 10, 'input_col': 'CW1'},
        ]
        meta = {
            'class_name': '11H1',
            'subject': 'Information and Communications Technology',
            'subject_id': 'ICT-WW',
            'academic_year': '2026/27',
            'term': 'Term 1',
        }
        out, plan = po.build_official_workbook_bytes(
            students, assessments,
            {'homework_1': 'a1', 'classwork_1': 'a2'},
            ss.SLOT_KEY_TO_SECTION, meta,
        )
        self.assertTrue(plan['writable'])
        self.assertEqual(plan['matched_students'], 2)

        # Module B must accept the generated workbook
        import sys
        sys.path.insert(0, '/agent/repos/GCIHS_Results_Automation_Staff')
        import peace_connector as pc
        result = pc.analyze_download(None, io.BytesIO(out))
        self.assertEqual(result['class_name'], '11H1')
        self.assertEqual(result['term'], 1)
        self.assertEqual(result['eligible'], 2)
        types = {(a['type'], a['week'], a['denominator']) for a in result['assessments']}
        self.assertIn(('HW', 3, 10), types)
        self.assertIn(('CW', 3, 10), types)


if __name__ == '__main__':
    unittest.main()
