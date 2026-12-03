"""Unit tests for Stage B PEACE URL matching + page selection."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import peace_browser


class PeaceBrowserFetchHelpers(unittest.TestCase):
    def test_sheet_id_in_url_accepts_u_prefixed_paths(self):
        sid = 'AbCdEfGh123'
        self.assertTrue(
            peace_browser._sheet_id_in_url(
                f'https://docs.google.com/spreadsheets/u/0/d/{sid}/edit#gid=0', sid
            )
        )
        self.assertTrue(
            peace_browser._sheet_id_in_url(
                f'https://docs.google.com/spreadsheets/d/{sid}/edit', sid
            )
        )
        self.assertFalse(
            peace_browser._sheet_id_in_url(
                'https://docs.google.com/spreadsheets/u/0/d/other/edit', sid
            )
        )

    def test_context_prefers_context_with_pages(self):
        empty = SimpleNamespace(pages=[])
        filled = SimpleNamespace(pages=[SimpleNamespace(url='https://isms.gcihs.edu.gh/')])
        browser = SimpleNamespace(contexts=[empty, filled])
        self.assertIs(peace_browser._context(browser), filled)

    def test_page_for_sheet_reuses_matching_tab(self):
        sid = 'SheetSid1'
        url = peace_browser.link_for(sid)
        existing = SimpleNamespace(
            url=f'https://docs.google.com/spreadsheets/u/0/d/{sid}/edit',
            bring_to_front=mock.Mock(),
            goto=mock.Mock(),
        )
        context = SimpleNamespace(
            pages=[SimpleNamespace(url='https://isms.gcihs.edu.gh/'), existing],
            new_page=mock.Mock(),
        )
        page = peace_browser._page_for_sheet(context, sid, url)
        self.assertIs(page, existing)
        context.new_page.assert_not_called()
        existing.goto.assert_called_once()

    def test_page_for_sheet_opens_new_page_when_needed(self):
        sid = 'SheetSid2'
        url = peace_browser.link_for(sid)
        created = SimpleNamespace(
            url='about:blank',
            bring_to_front=mock.Mock(),
            goto=mock.Mock(side_effect=lambda target, **k: setattr(created, 'url', target)),
        )
        context = SimpleNamespace(
            pages=[SimpleNamespace(url='https://isms.gcihs.edu.gh/')],
            new_page=mock.Mock(return_value=created),
        )
        page = peace_browser._page_for_sheet(context, sid, url)
        self.assertIs(page, created)
        context.new_page.assert_called_once_with()
        self.assertTrue(peace_browser._sheet_id_in_url(page.url, sid))


if __name__ == '__main__':
    unittest.main()
