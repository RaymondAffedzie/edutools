"""Unit tests for Stage B PEACE tab matching / attach helpers (no live browser)."""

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

    def test_open_peace_page_uses_context_new_page(self):
        sid = 'SheetSid888'
        url = peace_browser.link_for(sid)
        created = SimpleNamespace(url='about:blank', goto=mock.Mock())

        def _goto(target, **_kwargs):
            created.url = target

        created.goto.side_effect = _goto
        context = SimpleNamespace(
            pages=[SimpleNamespace(url='https://isms.gcihs.edu.gh/x')],
            new_page=mock.Mock(return_value=created),
        )
        browser = SimpleNamespace(
            contexts=[context],
            new_browser_cdp_session=mock.Mock(),
        )
        page = peace_browser._open_peace_page_with_playwright(browser, sid, url)
        self.assertIs(page, created)
        context.new_page.assert_called_once_with()
        created.goto.assert_called_once()
        browser.new_browser_cdp_session.assert_not_called()
        self.assertTrue(peace_browser._sheet_id_in_url(page.url, sid))

    def test_open_peace_page_falls_back_to_cdp_create_target(self):
        sid = 'SheetSid777'
        url = peace_browser.link_for(sid)
        isms = SimpleNamespace(url='https://isms.gcihs.edu.gh/x')
        created = SimpleNamespace(
            url=f'https://docs.google.com/spreadsheets/d/{sid}/edit',
            goto=mock.Mock(),
        )
        context = SimpleNamespace(
            pages=[isms],
            new_page=mock.Mock(side_effect=RuntimeError('new_page failed')),
        )
        session = SimpleNamespace(send=mock.Mock(return_value={'targetId': 't1'}))

        def _after_create(*_a, **_k):
            context.pages.append(created)
            return {'targetId': 't1'}

        session.send.side_effect = _after_create
        browser = SimpleNamespace(
            contexts=[context],
            new_browser_cdp_session=mock.Mock(return_value=session),
        )
        with mock.patch.object(peace_browser.time, 'sleep', return_value=None):
            page = peace_browser._open_peace_page_with_playwright(browser, sid, url)
        self.assertIs(page, created)
        session.send.assert_called()
        args = session.send.call_args[0]
        self.assertEqual(args[0], 'Target.createTarget')
        self.assertEqual(args[1].get('url'), url)


if __name__ == '__main__':
    unittest.main()
