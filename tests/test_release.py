"""No real release requests or use of the personal profile."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from xeHentai import config, const

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_default_and_entry_equivalence(self):
        self.assertEqual(config.auto_update, 'off')
        with tempfile.TemporaryDirectory() as wd:
            for name in ('xeH.py', 'xeH'):
                result = subprocess.check_output([sys.executable, '-B', str(ROOT/name), '--version'], cwd=wd)
                self.assertIn(const.__version__.encode(), result)
                self.assertIn(b'Python ', result)
                self.assertNotIn(b'upstream', result)

    def test_versions(self):
        from xeHentai.version import key
        self.assertLess(key('3.9.9'), key('3.10.0b1'))
        self.assertLess(key('3.10.0b2'), key('3.10.0rc1'))
        self.assertLess(key('3.10.0rc1'), key('3.10.0'))
        self.assertRaises(ValueError, key, '3.0.0/../../other')

    def test_channels_and_origin(self):
        from xeHentai.updater.github import GithubUpdater
        session = Mock()
        client = GithubUpdater(session)
        response = session.get.return_value
        response.status_code = 200
        response.json.return_value = [
            dict(tag_name='v999.2.0b1', prerelease=True),
            dict(tag_name='v999.1.0'), dict(tag_name='v9.0.0', draft=True),
            dict(tag_name='v'+const.__version__), dict(tag_name='master')]
        info = client.get_latest_release()
        self.assertEqual(info.update_id, '999.1.0')
        self.assertIn('HoshinoArika/xeHentai/releases', session.get.call_args.args[0])
        self.assertEqual(client.get_latest_release(True).update_id, '999.2.0b1')
        response.json.return_value = [dict(tag_name='v'+const.__version__)]
        self.assertIsNone(client.get_latest_release())
        response.json.return_value = [dict(tag_name='v999.1.0', assets=[dict(name='xeHentai-999.1.0.zip',
            browser_download_url='https://example.invalid/other', digest='sha256:'+'a'*64)])]
        self.assertFalse(client.get_latest_release().download_link)

    def test_off_and_checkout_do_not_fetch_assets(self):
        from xeHentai.updater import updater
        with patch.object(updater.requests, 'Session') as session:
            updater.check_update(Mock(), {'auto_update':'off'})
            session.assert_not_called()
            with patch.object(updater, 'standalone', return_value=False), patch.object(
                    updater.GithubUpdater, 'get_latest_release', return_value=Mock(update_id='999.1.0')):
                updater.check_update(Mock(), {'auto_update':'download'})
                session.return_value.__enter__.return_value.get.assert_not_called()

    def test_valid_download_and_redirect_boundaries(self):
        from xeHentai.updater import updater
        from xeHentai.version import RELEASES
        session = Mock()
        info = Mock(download_link=RELEASES + '/download/v999.1.0/xeHentai-999.1.0.zip')
        session.get.return_value.__enter__ = Mock()
        session.get.return_value.__exit__ = Mock(return_value=False)
        response = session.get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [b'one', b'two']
        with patch.object(updater, 'stage') as stage:
            response.url='https://example.invalid/asset'
            self.assertRaises(ValueError, updater.fetch, session, info)
            stage.assert_not_called()
            response.url='https://release-assets.githubusercontent.com/asset'
            updater.fetch(session, info)
            stage.assert_called_once_with(b'onetwo', info)

    def test_redirect_checked_before_next_request(self):
        from contextlib import nullcontext
        from xeHentai.updater import updater
        from xeHentai.version import RELEASES
        info = Mock(download_link=RELEASES+'/download/v999.1.0/xeHentai-999.1.0.zip')
        session = Mock()
        redirect = Mock(status_code=302, url=info.download_link, headers={'Location':'https://example.invalid/x'})
        session.get.return_value = nullcontext(redirect)
        with patch.object(updater,'stage') as stage:
            with self.assertRaises(ValueError):
                updater.fetch(session,info)
            stage.assert_not_called()
            self.assertEqual(session.get.call_count,1)
            self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
            asset = 'https://release-assets.githubusercontent.com/test'
            redirect.headers['Location'] = asset
            ok = Mock(status_code=200,url=asset)
            ok.iter_content.return_value = [b'archive']
            session.get.side_effect = [nullcontext(redirect),nullcontext(ok)]
            updater.fetch(session,info)
            self.assertEqual(session.get.call_args.args[0],asset)
            stage.assert_called_once_with(b'archive',info)
