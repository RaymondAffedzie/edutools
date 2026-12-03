"""Smoke tests: Stage B (PEACE→ISMS) mounted inside EduTools."""

from __future__ import annotations

import unittest


class ResultsBlueprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as edutools_app
        cls.client = edutools_app.app.test_client()

    def test_results_index_renders(self):
        resp = self.client.get('/results/')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Stage B', body)
        self.assertIn('PEACE', body)
        self.assertIn('/score-sheet', body)
        self.assertIn('/suite', body)

    def test_suite_links_in_app_stage_b(self):
        resp = self.client.get('/suite')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('/results/', body)
        self.assertIn('Stage B', body)
        self.assertNotIn('PORT=5001', body)

    def test_automation_status_json(self):
        resp = self.client.get('/results/automation-status')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn('running', data)
        self.assertIn('message', data)


if __name__ == '__main__':
    unittest.main()
