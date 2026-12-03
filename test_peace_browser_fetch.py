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

    def test_adopt_cdp_page_targets_attaches_pages(self):
        isms = SimpleNamespace(url='https://isms.gcihs.edu.gh/x')
        context = SimpleNamespace(pages=[])
        session = SimpleNamespace(
            send=mock.Mock(
                side_effect=[
                    None,  # setAutoAttach
                    None,  # setDiscoverTargets
                    {
                        'targetInfos': [
                            {'type': 'page', 'targetId': 't-isms', 'url': isms.url},
                            {'type': 'service_worker', 'targetId': 'sw'},
                        ]
                    },
                    {'sessionId': 's1'},  # attachToTarget
                ]
            )
        )

        def _pages_become_visible():
            if not context.pages:
                context.pages.append(isms)
            return True

        browser = SimpleNamespace(
            contexts=[context],
            new_browser_cdp_session=mock.Mock(return_value=session),
        )
        with mock.patch.object(
            peace_browser, '_wait_until', side_effect=lambda pred, timeout=6.0, interval=0.2: _pages_become_visible() and pred()
        ):
            attached = peace_browser._adopt_cdp_page_targets(browser)
        self.assertEqual(attached, 1)
        self.assertTrue(any(
            call.args and call.args[0] == 'Target.attachToTarget'
            for call in session.send.call_args_list
        ))

    def test_open_peace_page_uses_new_page_after_adopt(self):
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
        browser = SimpleNamespace(contexts=[context])
        with mock.patch.object(peace_browser, '_adopt_cdp_page_targets', return_value=1):
            page = peace_browser._open_peace_page_with_playwright(browser, sid, url)
        self.assertIs(page, created)
        context.new_page.assert_called_once_with()
        self.assertTrue(peace_browser._sheet_id_in_url(page.url, sid))

    def test_open_peace_page_create_target_when_context_empty(self):
        sid = 'SheetSid777'
        url = peace_browser.link_for(sid)
        created = SimpleNamespace(
            url=f'https://docs.google.com/spreadsheets/d/{sid}/edit',
            goto=mock.Mock(),
        )
        empty = SimpleNamespace(pages=[], new_page=mock.Mock(side_effect=RuntimeError('empty')))
        browser = SimpleNamespace(contexts=[empty])

        with mock.patch.object(peace_browser, '_adopt_cdp_page_targets', return_value=0):
            with mock.patch.object(
                peace_browser, '_create_target_and_adopt', return_value=created
            ) as create:
                page = peace_browser._open_peace_page_with_playwright(browser, sid, url)
        self.assertIs(page, created)
        create.assert_called_once_with(browser, url, sid)


if __name__ == '__main__':
    unittest.main()
