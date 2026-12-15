"""The User folder must be safe to initialize on a clean or upgraded checkout."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xeHentai import configuration as cfg

REPO = Path(__file__).resolve().parents[1]


class LayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='xeh layout & ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.user = self.root/'User'
        self.user.mkdir()
        self.config = self.user/'config.py'
        self.old = self.root/'config.py'
        self.patch = patch.object(cfg, '__file__', str(self.root/'xeHentai'/'configuration.py'))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        env = patch.dict(os.environ, XEH_CONFIG_FILE='')
        env.start()
        self.addCleanup(env.stop)

    def test_discovery_and_priority(self):
        self.old.write_text("CONFIG={'verification':{'cores':1}}")
        self.assertEqual(cfg.load()[0]['verify_cores'], 1)
        self.config.write_text("CONFIG={'verification':{'cores':2}}")
        self.assertEqual(cfg.load()[0]['verify_cores'], 2)
        with patch.dict(os.environ, XEH_CONFIG_FILE=str(self.old)):
            self.assertEqual(cfg.load()[0]['verify_cores'], 1)
            self.assertEqual(cfg.load(self.config)[0]['verify_cores'], 2)
        self.assertIsNone(cfg.load(discover=False)[2])

    def test_legacy_config_keeps_its_own_paths(self):
        self.old.write_text("CONFIG={'paths':{'urls_file':'mine.txt'}}")
        opts, _, chosen = cfg.load(self.config, launcher=True)
        self.assertEqual(Path(chosen), self.old)
        self.assertEqual(Path(opts['urls_file']), self.root/'mine.txt')
        self.assertFalse(self.config.exists())

    def test_private_initialization_preserves_inputs(self):
        shutil.copytree(REPO/'examples', self.root/'examples')
        (self.user/'cookie.txt').write_bytes(b'existing')
        (self.root/'urls.txt').write_bytes(b'# old local inputs')
        values, _, chosen = cfg.load(self.config, launcher=True)
        self.assertEqual(Path(chosen), self.config)
        self.assertEqual(Path(values['runtime_dir']), self.root/'runtime')
        self.assertEqual(Path(values['dir']), self.root/'temp_downloads')
        self.assertEqual(Path(values['name_aliases_file']), self.user/'naming_aliases.local.json')
        self.assertEqual((self.user/'cookie.txt').read_bytes(), b'existing')
        self.assertEqual((self.user/'urls.txt').read_bytes(), b'# old local inputs')
        alias = self.user/'naming_aliases.local.json'
        self.assertEqual(alias.read_bytes(), (REPO/'examples'/'naming_aliases.json').read_bytes())
        alias.write_bytes(b'{}')
        self.config.write_text("CONFIG={'paths':{'urls_file':'alternate.txt'}}")
        again, _, _ = cfg.load(self.config, launcher=True)
        self.assertEqual(Path(again['urls_file']), self.user/'alternate.txt')
        self.assertEqual(alias.read_bytes(), b'{}')
        self.config.write_text('CONFIG = broken syntax')
        with self.assertRaises(SyntaxError):
            cfg.load(self.config, launcher=True)
        self.assertEqual(self.config.read_text(), 'CONFIG = broken syntax')

    def test_unknown_explicit_config_does_not_initialize(self):
        with self.assertRaises(ValueError):
            cfg.load(self.root/'absent.py', launcher=True)
        self.assertFalse(self.config.exists())

    @unittest.skipUnless(os.name=='nt', 'requires cmd')
    def test_fresh_bat_from_other_directory_no_http(self):
        shutil.copytree(REPO/'examples', self.root/'examples')
        shutil.copytree(REPO/'xeHentai', self.root/'xeHentai', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(REPO/'xeH.py', self.root/'xeH.py')
        bat = self.user/'download.bat'
        shutil.copyfile(REPO/'User'/'download.bat', bat)
        (self.root/'sitecustomize.py').write_text(
            "import socket\n"
            "def deny(*args): raise AssertionError('HTTP forbidden')\n"
            "socket.socket.connect=deny\n")
        (self.root/'xeH.py').write_text("import socket\nassert socket.socket.connect.__name__=='deny'\n"
            "from xeHentai.cli import start\nif __name__=='__main__': start()\n")
        env = dict(os.environ, PYTHONPATH=str(self.root), XEH_CONFIG_FILE='')
        proc = subprocess.run(['cmd.exe','/d','/c','call',str(bat)], env=env,
                              cwd=self.root.parent, input=b'\r\n', capture_output=True, timeout=35)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b'cookie.txt', proc.stdout, (proc.stdout, proc.stderr))
        self.assertTrue(self.config.is_file())
        self.assertEqual((self.user/'cookie.txt').read_bytes(), b'')
        self.assertEqual((self.user/'urls.txt').read_bytes(), b'')
        self.assertFalse((self.user/'runtime').exists())
        self.assertFalse((self.root/'config.py').exists())
        self.assertFalse((self.root/'.xeh.lock').exists())
