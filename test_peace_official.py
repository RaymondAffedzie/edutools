"""Tests for official PEACE column alignment and populate planning."""

from __future__ import annotations

import io
import unittest

from openpyxl import Workbook

import peace_official as po
import score_sheet as ss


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
        # leave tag/denom empty so planner can claim free columns

    for i, st in enumerate(students):
        r = po.STUDENT_START + i
        ws.cell(r, 1).value = i + 1
        ws.cell(r, 2).value = 1
        ws.cell(r, 3).value = 'ICT01'
        ws.cell(r, 4).value = '11H1'
        ws.cell(r, 5).value = st.get('my_students', 'true')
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
            {'student_id': '1003', 'surname': 'Gamma', 'other': 'G', 'my_students': 'false'},
        ])
        _, sheet = po.load_peace_workbook(raw)
        info = po.read_peace_roster(sheet)
        self.assertEqual(set(info['roster']), {'1001'})
        self.assertEqual(info['excluded'], 2)

    def test_plan_matches_email_local_part_and_writes_week_denom(self):
        raw = _make_official_workbook(students=[
            {'student_id': 'stu001', 'surname': 'Smith', 'other': 'Ann'},
            {'student_id': 'stu002', 'surname': 'Jones', 'other': 'Bob'},
        ])
        _, sheet = po.load_peace_workbook(raw)
        info = po.read_peace_roster(sheet)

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
            self.assertEqual(cp['week_tag'], 'Week3')
            self.assertEqual(cp['denominator'], 10)
            self.assertTrue(cp['needs_tag'])
            self.assertEqual(len(cp['scores']), 2)

        wb, sheet = po.load_peace_workbook(raw)
        po.fill_previous_values(sheet, plan)
        out = po.apply_write_plan(wb, sheet, plan)
        _, sheet2 = po.load_peace_workbook(out)
        info2 = po.read_peace_roster(sheet2)
        hw_cols = [c for c in info2['columns'] if c['kind'] == 'HW' and c['week'] == 3]
        cw_cols = [c for c in info2['columns'] if c['kind'] == 'CW' and c['week'] == 3]
        self.assertEqual(len(hw_cols), 1)
        self.assertEqual(len(cw_cols), 1)
        self.assertEqual(hw_cols[0]['denominator'], 10)
        self.assertEqual(cw_cols[0]['denominator'], 10)

        r1 = info2['roster']['stu001']['row']
        r2 = info2['roster']['stu002']['row']
        self.assertEqual(sheet2.cell(r1, hw_cols[0]['col']).value, 8)
        self.assertEqual(sheet2.cell(r2, hw_cols[0]['col']).value, 9)
        self.assertEqual(sheet2.cell(r1, cw_cols[0]['col']).value, 7)
        self.assertEqual(sheet2.cell(r2, cw_cols[0]['col']).value, 6)

    def test_reuse_existing_week_column(self):
        raw = _make_official_workbook(students=[
            {'student_id': 'stu001'},
        ])
        wb, sheet = po.load_peace_workbook(raw)
        # Pre-tag first HW column as Week5 / denom 10
        sheet.cell(po.TAG_ROW, po.FIRST_ASSESS_COL).value = 'Week5'
        sheet.cell(po.DENOM_ROW, po.FIRST_ASSESS_COL).value = 10
        buf = io.BytesIO()
        wb.save(buf)
        raw = buf.getvalue()

        _, sheet = po.load_peace_workbook(raw)
        info = po.read_peace_roster(sheet)
        students = [{
            'Surname': 'X', 'First Name': 'Y',
            'Email Address': 'stu001@x.edu', 'HW1': '4',
        }]
        assessments = [{
            'id': 'a1', 'display': 'HW', 'week': 5, 'points': 10, 'input_col': 'HW1',
        }]
        plan = po.build_write_plan(
            info, students, assessments, {'homework_1': 'a1'},
            ss.SLOT_KEY_TO_SECTION, {},
        )
        self.assertTrue(plan['writable'])
        self.assertEqual(plan['column_plans'][0]['col'], po.FIRST_ASSESS_COL)
        self.assertFalse(plan['column_plans'][0]['needs_tag'])
        self.assertFalse(plan['column_plans'][0]['needs_denom'])

    def test_peace_links_sheet_id(self):
        import peace_links
        sid = peace_links.sheet_id(
            'https://docs.google.com/spreadsheets/d/AbC123_xyz-99/edit'
        )
        self.assertEqual(sid, 'AbC123_xyz-99')
        with self.assertRaises(ValueError):
            peace_links.sheet_id('https://example.com/not-a-sheet')


if __name__ == '__main__':
    unittest.main()
