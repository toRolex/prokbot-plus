import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release

MAIN = 'refs/heads/main'
TAG = 'v0.1.0-nightly.20261213.9'
HISTORY = {TAG: {'prerelease': True}, 'update-feed': {'prerelease': True}}


def dispatch(channel, history=HISTORY, override=''):
    return release.select(history, 'workflow_dispatch', MAIN, 'new', channel, override, '20261214', 10)


class Channels(unittest.TestCase):
    def test_preview_and_patch(self):
        self.assertEqual(dispatch('preview', {}).tag, 'v0.1.0-preview.20261214.10')
        history = {'v0.1.9': {'prerelease': False}, 'v0.1.10': {'prerelease': False}}
        self.assertEqual(dispatch('nightly', history).tag, 'v0.1.11-nightly.20261214.10')

    @patch('release.tag_sha', return_value='published')
    def test_promote_latest_even_when_main_advanced(self, _):
        history = {**HISTORY, 'v0.1.1-nightly.20261213.10': {'prerelease': True}}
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
        source = dict(tag_name=TAG, draft=False, prerelease=True, target_commitish='published',
                      assets=[{'name': 'SHA256SUMS.txt', 'digest': 'sha256:' + 'a' * 64}])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out'
            env = dict(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_REF=MAIN, GITHUB_SHA='new',
                       CHANNEL='stable', VERSION='', GITHUB_RUN_NUMBER='14', GITHUB_RUN_ID='123',
                       GITHUB_OUTPUT=str(out))
            with patch.dict(os.environ, env):
                for conclusion in ('failure', 'success'):
                    api.side_effect = [{'created_at': '2026-12-13'}, [[source]],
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
                api.side_effect = [{'created_at': '2026-12-13'}, [[source]]]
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
    def test_create_feed_from_published_nightly(self, run, api):
        source = dict(tag_name=TAG, draft=False, prerelease=True)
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
    def test_pointer_ignores_preview_and_is_idempotent(self, run, api):
        history = [dict(tag_name=t, draft=False, assets=[], **r) for t, r in HISTORY.items()]
        history.append(dict(tag_name='v0.1.0-preview.20261214.11', draft=True, prerelease=True))
        info = {'tag_name': TAG, 'name': 'Nightly', 'body': 'notes'}
        uploaded = []
        def upload(*args):
            uploaded.append(Path(args[-1]).read_bytes())
        run.side_effect = upload
        api.side_effect = [[history], info]
        release.feed()
        self.assertIn(TAG.encode(), uploaded[0])
        digest = 'sha256:' + hashlib.sha256(uploaded[0]).hexdigest()
        history[1]['assets'] = [{'name': 'nightly.json', 'digest': digest}]
        api.side_effect = [[history], info]
        release.feed()
        self.assertEqual(len(uploaded), 1)


if __name__ == '__main__':
    unittest.main()
