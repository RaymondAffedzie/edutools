"""Unit tests for Stage B PEACE tab matching (no live browser required)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import peace_browser


class PeaceBrowserTabHelpers(unittest.TestCase):
    def test_path_matches_sheet_variants(self):
        sid = 'AbCdEfGh123'
        self.assertTrue(
            peace_browser._path_matches_sheet(
                f'https://docs.google.com/spreadsheets/d/{sid}/edit#gid=0', sid
            )
        )
        self.assertTrue(
            peace_browser._path_matches_sheet(
                f'https://docs.google.com/spreadsheets/d/{sid}/edit?usp=sharing', sid
            )
        )
        self.assertFalse(
            peace_browser._path_matches_sheet(
                'https://docs.google.com/spreadsheets/d/other/edit', sid
            )
        )
        self.assertFalse(peace_browser._path_matches_sheet('https://isms.gcihs.edu.gh/', sid))

    def test_ensure_sheet_page_reuses_existing_tab(self):
        sid = 'SheetSid999'
        page = SimpleNamespace(url=f'https://docs.google.com/spreadsheets/d/{sid}/edit')
        context = SimpleNamespace(pages=[page])
        with mock.patch.object(peace_browser, 'open_debug_tab') as open_tab:
            found = peace_browser._ensure_sheet_page(
                context, sid, peace_browser.link_for(sid)
            )
            self.assertIs(found, page)
            open_tab.assert_not_called()

    def test_ensure_sheet_page_opens_via_cdp_http_not_new_page(self):
        sid = 'SheetSid888'
        url = peace_browser.link_for(sid)
        page = SimpleNamespace(url=f'https://docs.google.com/spreadsheets/d/{sid}/edit')
        context = SimpleNamespace(pages=[])

        def _open(_url):
            context.pages.append(page)

        with mock.patch.object(peace_browser, 'open_debug_tab', side_effect=_open) as open_tab:
            with mock.patch.object(peace_browser.time, 'sleep', return_value=None):
                found = peace_browser._ensure_sheet_page(context, sid, url)
            self.assertIs(found, page)
            open_tab.assert_called_once_with(url)


if __name__ == '__main__':
    unittest.main()
