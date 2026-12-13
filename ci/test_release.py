from datetime import datetime, timezone
import hashlib
import io
from urllib.error import HTTPError
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release

MAIN = 'refs/heads/main'
TAG = 'v0.1.0-nightly.20261213.9'
PUBLISHED = dict(prerelease=True, draft=False, published_at='2026-12-13T00:00:00Z')
HISTORY = {TAG: PUBLISHED, 'update-feed': {'prerelease': True}}


def dispatch(channel, history=HISTORY, override=''):
    return release.select(history, 'workflow_dispatch', MAIN, 'new', channel, override, '20261214', 10)


class Channels(unittest.TestCase):
    @patch('release.tag_sha', return_value='base')
    @patch('release.run', return_value='base')
    def test_six_hour_boundary_and_recent_older_retry(self, run, resolve):
        now = datetime(2026, 12, 13, 6, tzinfo=timezone.utc)
        self.assertTrue(release.scheduled_due({}, 'new', now))
        self.assertTrue(release.scheduled_due(HISTORY, 'new', now))
        self.assertFalse(release.scheduled_due(HISTORY, 'new', now.replace(hour=5, minute=59, second=59)))
        retry = dict(PUBLISHED, published_at='2026-12-13T05:30:00Z')
        history = {**HISTORY, 'v0.0.9-nightly.20261212.8': retry}
        self.assertFalse(release.scheduled_due(history, 'new', now))
        retry['draft'] = True
        self.assertTrue(release.scheduled_due(history, 'new', now))
        self.assertFalse(release.scheduled_due(HISTORY, 'base', now))
        run.return_value = 'other'
        self.assertFalse(release.scheduled_due(HISTORY, 'behind-or-diverged', now))

    def test_manual_nightly_and_feature_preview(self):
        with patch('release.scheduled_due', side_effect=AssertionError):
            self.assertEqual(dispatch('nightly').channel, 'nightly')
        args = (HISTORY, 'workflow_dispatch', 'refs/heads/fix', 'branch-sha')
        preview = release.select(*args, 'preview', '', '20261214', 11)
        self.assertEqual(preview, release.Plan('preview', 'v0.1.0-preview.20261214.11', 'branch-sha'))
        for channel in ('nightly', 'stable'):
            with self.assertRaises(ValueError):
                release.select(*args, channel, '', '20261214', 11)

    @patch('release.tag_sha', return_value='highest')
    def test_version_and_run_order_are_independent(self, resolve):
        tag = 'nightly-v0.2.0-nightly.20261212.7'
        history = {**HISTORY, tag: PUBLISHED, 'v1.0.0-nightly.20261214.20': dict(PUBLISHED, draft=True)}
        self.assertEqual(dispatch('stable', history).tag, 'v0.2.0')
        resolve.assert_called_with(tag)
        for old in ('v0.1.0-nightly.20261214.15', 'v0.2.0-nightly.20261214.8'):
            with self.assertRaises(ValueError):
                release.check_nightly_order(history, old)
        release.check_nightly_order(history, 'v0.2.0-nightly.20261214.12')

    @patch('release.time.sleep')
    @patch('release.urlopen')
    def test_public_pointer_read_and_repair(self, fetch, sleep):
        fetch.side_effect = [HTTPError('url', 404, '', {}, None)]
        self.assertIsNone(release.read_pointer())
        fetch.side_effect = [OSError(), io.BytesIO(b'{}'), io.BytesIO(b'{"tag_name":"fixed"}')]
        self.assertEqual(release.read_pointer('fixed'), 'fixed')
        fetch.side_effect = [io.BytesIO(b'{}') for _ in range(3)]
        with self.assertRaises(ValueError):
            release.read_pointer('fixed')

    @patch('release.releases', return_value=HISTORY)
    @patch('release.check_atom')
    @patch('release.time.sleep')
    @patch('release.urlopen', side_effect=OSError)
    @patch('release.run')
    def test_failed_pointer_read_never_triggers_upload(self, run, *_):
        with self.assertRaises(OSError):
            release.feed()
        run.assert_not_called()

    def test_preview_and_patch(self):
        self.assertEqual(dispatch('preview', {}).tag, 'v0.1.0-preview.20261214.10')
        history = {'v0.1.9': {'prerelease': False}, 'v0.1.10': {'prerelease': False}}
        self.assertEqual(dispatch('nightly', history).tag, 'v0.1.11-nightly.20261214.10')

    @patch('release.tag_sha', return_value='published')
    def test_promote_latest_even_when_main_advanced(self, _):
        history = {**HISTORY, 'v0.1.1-nightly.20261213.10': PUBLISHED}
        self.assertEqual(dispatch('stable', history), release.Plan('stable', 'v0.1.1', 'published'))
        self.assertEqual(dispatch('stable', override='1.0.0').tag, 'v1.0.0')
        self.assertIsNone(release.select(history, 'schedule', MAIN, 'published', 'nightly', '', '20261214', 11))
        with self.assertRaises(ValueError):
            dispatch('stable', {**history, 'v0.1.1': {'prerelease': False}})

    def test_tag_and_rejections(self):
        def push(tag):
            return release.select({}, 'push', 'refs/tags/' + tag, 'tag-sha', '', '', '', 1)
        self.assertEqual(push('v1.2.3'), release.Plan('stable', 'v1.2.3', 'tag-sha'))
        for tag in ['v1.2.3-preview.1', 'v1.2.03', 'v1.0.0\nsha=other']:
            with self.assertRaises(ValueError):
                push(tag)
        with self.assertRaises(ValueError):
            dispatch('stable', {})
        with self.assertRaises(ValueError):
            release.select({}, 'workflow_dispatch', 'refs/heads/topic', 'new', 'nightly', '', '', 1)

    @patch('release.run', return_value='published')
    @patch('release.api')
    def test_plan_checks_main_ci_and_pins_promoted_bytes(self, api, _):
        source = dict(PUBLISHED, tag_name=TAG, target_commitish='published',
                      assets=[{'name': 'SHA256SUMS.txt', 'digest': 'sha256:' + 'a' * 64}])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out'
            env = dict(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_REF=MAIN, GITHUB_SHA='new',
                       CHANNEL='stable', VERSION='', GITHUB_RUN_NUMBER='14', GITHUB_RUN_ID='123',
                       GITHUB_OUTPUT=str(out))
            with patch.dict(os.environ, env):
                for conclusion in ('failure', 'success'):
                    api.side_effect = [{'run_started_at': '2026-12-13'}, [[source]],
                                       {'workflow_runs': [{'conclusion': conclusion}]}]
                    if conclusion == 'failure':
                        with self.assertRaises(ValueError):
                            release.plan()
                        self.assertNotIn('sha=', out.read_text())
                    else:
                        release.plan()
                        self.assertIn('sha=published', out.read_text())
                        self.assertIn('manifest=' + 'a' * 64, out.read_text())
                source['target_commitish'] = 'moved'
                api.side_effect = [{'run_started_at': '2026-12-13'}, [[source]]]
                with self.assertRaises(ValueError):
                    release.plan()

    @patch('release.api')
    @patch('release.run', return_value='sha')
    def test_fresh_preview_and_published_tag_conflict(self, run, api):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in release.ASSETS:
                (directory / name).touch()
            item = release.Plan('preview', TAG.replace('nightly', 'preview'), 'sha')
            assets = [{'name': n, 'digest': 'sha256:' + hashlib.sha256(b'').hexdigest()}
                      for n in release.ASSETS]
            api.side_effect = [[[]], {'body': 'notes'}, {'id': 5}, {'assets': assets}]
            run.side_effect = ['sha', '', '']
            release.publish(item, directory)
            self.assertIn('draft=true', api.call_args_list[2].args)
            self.assertEqual(api.call_args.args, ('releases/5',))
            api.side_effect = [[[dict(tag_name=item.tag, draft=False)]]]
            run.side_effect = ['sha', 'other']
            with self.assertRaises(ValueError):
                release.publish(item, directory)

    @patch('release.api')
    @patch('release.run')
    @patch('release.check_atom')
    @patch('release.read_pointer', side_effect=[None, TAG])
    def test_create_feed_from_published_nightly(self, pointer, atom, run, api):
        source = dict(PUBLISHED, tag_name=TAG)
        api.side_effect = [[[source]], dict(tag_name=TAG, name='Nightly', body='notes'),
                           dict(id=7, draft=True, assets=[]), {}]
        release.feed()
        self.assertIn('update-feed', run.call_args.args)
        self.assertIn('make_latest=false', api.call_args.args)

    def test_resume_draft_and_check_remote_bytes_before_visibility(self):
        with tempfile.TemporaryDirectory() as tmp, patch('release.run') as run, patch('release.api') as api:
            directory = Path(tmp)
            for name in release.ASSETS:
                (directory / name).write_bytes(b'bytes')
            run.side_effect = lambda *args: 'sha' if args[1] == 'rev-parse' else ''
            digest = 'sha256:' + hashlib.sha256(b'bytes').hexdigest()
            assets = [{'name': name, 'digest': digest} for name in release.ASSETS]
            for channel, tag in [('nightly', TAG), ('preview', TAG.replace('nightly', 'preview')),
                                 ('stable', 'v0.1.0')]:
                item = release.Plan(channel, tag, 'sha')
                draft = {'tag_name': tag, 'draft': True, 'id': 1, 'assets': [], 'target_commitish': 'sha'}
                api.side_effect = [[[draft]], {'assets': assets}, {}]
                release.publish(item, directory)
                if channel == 'preview':
                    self.assertNotIn('PATCH', api.call_args.args)
                else:
                    self.assertIn('draft=false', api.call_args.args)
                    self.assertIn('make_latest=' + str(channel == 'stable').lower(), api.call_args.args)
            assets[0]['digest'] = 'wrong'
            api.side_effect = [[[draft]], {'assets': assets}]
            with self.assertRaises(ValueError):
                release.publish(item, directory)

    @patch('release.api')
    @patch('release.run')
    @patch('release.check_atom')
    @patch('release.read_pointer', side_effect=['stale', TAG, TAG])
    def test_pointer_ignores_preview_and_is_idempotent(self, pointer, atom, run, api):
        history = [dict({'draft': False}, tag_name=t, assets=[], **r) for t, r in HISTORY.items()]
        history.append(dict(tag_name='v0.1.0-preview.20261214.11', draft=True, prerelease=True))
        info = {'tag_name': TAG, 'name': 'Nightly', 'body': 'notes'}
        uploaded = []
        def upload(*args):
            uploaded.append(Path(args[-1]).read_bytes())
        run.side_effect = upload
        api.side_effect = [[history], info]
        release.feed()
        self.assertIn(TAG.encode(), uploaded[0])
        pointer.assert_called_with(TAG)
        api.side_effect = [[history]]
        release.feed()
        self.assertEqual(len(uploaded), 1)


if __name__ == '__main__':
    unittest.main()
