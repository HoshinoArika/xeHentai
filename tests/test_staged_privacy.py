"""Run a real Git hook against synthetic data, without reading the developer's profile."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StagedPrivacyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        for path in ('tools/check_privacy.py', '.githooks/pre-commit'):
            dest = self.root / path
            dest.parent.mkdir()
            shutil.copyfile(ROOT / path, dest)
        (self.root / '.githooks/pre-commit').chmod(0o755)
        self.git('config', 'core.hooksPath', '.githooks')
        self.user = self.root / 'User'
        self.user.mkdir()
        self.file = self.root / 'notes with spaces.txt'

    def git(self, *args, ok=True):
        p = subprocess.run(['git', *args], cwd=self.root, env=self.env, capture_output=True, timeout=25)
        output = p.stdout + p.stderr
        self.assertEqual(p.returncode == 0, ok, output)
        return output

    def commit(self, ok=False):
        return self.git('commit', '-qm', 'synthetic', ok=ok)

    def test_index_is_checked_in_both_directions(self):
        secret = 'local-synthetic-credential'
        (self.user / 'cookie.txt').write_text('fixture=' + secret, encoding='utf8')
        self.file.write_text(secret, encoding='utf8')
        self.git('add', self.file.name)
        self.file.write_text('public', encoding='utf8')
        output = self.commit()
        self.assertIn(b'local cookie', output)
        self.assertNotIn(secret.encode(), output)
        self.git('add', self.file.name)
        self.file.write_text(secret, encoding='utf8')
        self.commit(ok=True)
        self.assertEqual(self.git('show', 'HEAD:' + self.file.name), b'public')

    def test_proxy_paths_and_tokens_without_executing_profile(self):
        endpoint = 'localhost:' + str(3000 + 75)
        self.user.joinpath('config.py').write_text(
            "raise Exception('do not execute')\nproxy = 'http://" + endpoint + "'\n"
            "folder = 'D:/example-fixture/Books'\n", encoding='utf8')
        token = 'a1' * 5
        (self.user / 'urls.txt').write_text('https://fixture.test/g/42/' + token, encoding='utf8')
        self.file.write_text(r'D:\example-fixture\Books' + '\n' + endpoint + '\n' + token, encoding='utf-16')
        self.git('add', self.file.name)
        output = self.commit()
        for reason in (b'local loopback port', b'local path', b'local gallery token'):
            self.assertIn(reason, output)
        for marker in (token.encode(), endpoint.encode(), b'example-fixture'):
            self.assertNotIn(marker, output)

    def test_nonstandard_socks_port_even_without_profile(self):
        proxy = 'socks5h://' + '127.0.0.1:'
        self.file.write_text(proxy + '3001', encoding='utf8')
        self.git('add', self.file.name)
        self.assertIn(b'loopback SOCKS', self.commit())
        self.file.write_text(proxy + '1080', encoding='utf8')
        self.git('add', self.file.name)
        self.commit(ok=True)

    def test_forced_private_file_and_rename(self):
        self.file.write_text('public', encoding='utf8')
        self.git('add', self.file.name)
        self.commit(ok=True)
        self.git('mv', self.file.name, 'User/config.py')
        self.assertIn(b'private path', self.commit())

    def test_escaped_unc_and_renamed_private_copy(self):
        path = chr(92)*2 + 'server' + chr(92) + 'share' + chr(92) + 'fixture'
        (self.user / 'config.py').write_text('target = ' + repr(path), encoding='utf8')
        self.file.write_text('example = ' + repr(path), encoding='utf8')
        self.git('add', self.file.name)
        self.assertIn(b'local path', self.commit())
        aliases = '{"fixture": "synthetic label"}'
        (self.user / 'naming_aliases.local.json').write_text(aliases, encoding='utf8')
        self.file.write_text(aliases, encoding='utf8')
        self.git('add', self.file.name)
        self.assertIn(b'private file copy', self.commit())

    def test_invalid_local_profile_fails_closed(self):
        (self.user / 'config.py').write_text("config = ('synthetic-secret'", encoding='utf8')
        self.file.write_text('safe', encoding='utf8')
        self.git('add', self.file.name)
        output = self.commit()
        self.assertIn(b'Privacy check failed', output)
        self.assertNotIn(b'synthetic-secret', output)
