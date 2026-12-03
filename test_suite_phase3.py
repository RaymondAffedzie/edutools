"""Phase 3: shared PEACE registry + suite home routes."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import peace_registry


class SharedRegistryTests(unittest.TestCase):
    def test_env_override_load_save_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shared' / 'my_peace_sheets.json'
            with mock.patch.dict(os.environ, {'PEACE_SHEETS_REGISTRY': str(path)}):
                self.assertEqual(peace_registry.resolve_registry_path(), path)
                payload = {
                    'sheetABC12345': {
                        'url': 'https://docs.google.com/spreadsheets/d/sheetABC12345/edit',
                        'label': '11H1 ICT',
                    }
                }
                saved = peace_registry.save_registry(payload)
                self.assertEqual(saved, path)
                self.assertTrue(path.exists())
                loaded = peace_registry.load_registry()
                self.assertEqual(loaded['sheetABC12345']['label'], '11H1 ICT')
                status = peace_registry.registry_status()
                self.assertEqual(status['count'], 1)
                self.assertTrue(status['shared'])
                self.assertIsNone(status['error'])

    def test_legacy_migrates_into_shared_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / 'app'
            app_dir.mkdir()
            legacy = app_dir / 'my_peace_sheets.json'
            legacy.write_text(
                json.dumps({'legacySid': {'url': 'https://docs.google.com/spreadsheets/d/legacySid/edit', 'label': 'Legacy'}}),
                encoding='utf-8',
            )
            shared = Path(tmp) / 'gcihs_staff' / 'my_peace_sheets.json'
            with mock.patch.dict(os.environ, {'PEACE_SHEETS_REGISTRY': str(shared)}):
                data = peace_registry.load_registry(app_dir)
                self.assertIn('legacySid', data)
                self.assertTrue(shared.exists())
                # Second load uses shared file (no re-migrate needed)
                shared.write_text(
                    json.dumps({'legacySid': {'url': 'https://docs.google.com/spreadsheets/d/legacySid/edit', 'label': 'Updated'}}),
                    encoding='utf-8',
                )
                data2 = peace_registry.load_registry(app_dir)
                self.assertEqual(data2['legacySid']['label'], 'Updated')


class SuiteRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import app after env is clean enough for tests
        import app as edutools_app
        cls.app_module = edutools_app
        cls.client = edutools_app.app.test_client()

    def test_suite_home_renders_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'reg.json'
            with mock.patch.dict(os.environ, {'PEACE_SHEETS_REGISTRY': str(path), 'MODULE_B_URL': 'http://127.0.0.1:5001'}):
                resp = self.client.get('/suite')
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn('Classroom → PEACE', body)
                self.assertIn('PEACE → ISMS', body)
                self.assertIn('http://127.0.0.1:5001', body)
                self.assertIn('/score-sheet', body)

    def test_suite_runbook_served(self):
        resp = self.client.get('/suite/runbook')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Classroom → PEACE → ISMS', body)
        self.assertIn('PORT=5001', body)


if __name__ == '__main__':
    unittest.main()
