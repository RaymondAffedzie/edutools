"""Unit tests for Stage B PEACE tab matching / CDP helpers (no live browser)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import peace_browser


class PeaceBrowserTabHelpers(unittest.TestCase):
    def test_sheet_id_in_url_accepts_u_prefixed_paths(self):
        sid = 'AbCdEfGh123'
        self.assertTrue(
            peace_browser._sheet_id_in_url(
                f'https://docs.google.com/spreadsheets/u/0/d/{sid}/edit#gid=0', sid
            )
        )
        self.assertTrue(
            peace_browser._sheet_id_in_url(
                f'https://docs.google.com/spreadsheets/d/{sid}/edit?usp=sharing', sid
            )
        )
        self.assertFalse(
            peace_browser._sheet_id_in_url(
                'https://docs.google.com/spreadsheets/u/0/d/otherSid/edit', sid
            )
        )
        self.assertFalse(
            peace_browser._sheet_id_in_url('https://isms.gcihs.edu.gh/x', sid)
        )

    def test_sheet_id_parses_u_prefixed_links(self):
        sid = 'SheetZZZ999'
        parsed = peace_browser.sheet_id(
            f'https://docs.google.com/spreadsheets/u/1/d/{sid}/edit'
        )
        self.assertEqual(parsed, sid)

    def test_find_sheet_page_searches_all_contexts(self):
        sid = 'SheetSid999'
        page = SimpleNamespace(
            url=f'https://docs.google.com/spreadsheets/u/0/d/{sid}/edit'
        )
        browser = SimpleNamespace(
            contexts=[
                SimpleNamespace(pages=[SimpleNamespace(url='https://isms.gcihs.edu.gh/')]),
                SimpleNamespace(pages=[page]),
            ]
        )
        found = peace_browser._find_sheet_page(browser, sid)
        self.assertIs(found, page)

    def test_find_navigable_page_skips_isms(self):
        blank = SimpleNamespace(url='about:blank')
        browser = SimpleNamespace(
            contexts=[
                SimpleNamespace(
                    pages=[
                        SimpleNamespace(url='https://isms.gcihs.edu.gh/process'),
                        blank,
                    ]
                )
            ]
        )
        self.assertIs(peace_browser._find_navigable_page(browser), blank)

    def test_attach_reconnects_when_first_context_misses_tab(self):
        sid = 'SheetSid888'
        url = peace_browser.link_for(sid)
        page = SimpleNamespace(url=f'https://docs.google.com/spreadsheets/d/{sid}/edit')
        browser1 = SimpleNamespace(contexts=[SimpleNamespace(pages=[])], close=mock.Mock())
        browser2 = SimpleNamespace(
            contexts=[SimpleNamespace(pages=[page])], close=mock.Mock()
        )
        playwright = object()
        with mock.patch.object(
            peace_browser,
            'connect_over_cdp',
            side_effect=[browser1, browser2],
        ) as connect:
            browser, found = peace_browser._attach_sheet_page(playwright, sid, url)
            self.assertIs(browser, browser2)
            self.assertIs(found, page)
            self.assertEqual(connect.call_count, 2)
            browser1.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
