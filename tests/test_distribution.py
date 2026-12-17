import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from xeHentai import const
import zipfile

from tools.check_privacy import issues
from xeHentai.updater.archive import stage, pending, POINTER, standalone

ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def test_privacy(self):
        for name in ('User/new.txt', 'runtime/report', 'config.py', 'keys.pem', 'User/cookie.txt'):
            self.assertTrue(list(issues(name, b'')))
        for value in ['https://exhentai.org/'+'fullimg.php?gid=123&page=1&key='+'f'*10, 'ipb_pass_hash='+'a'*32, 'https://exhentai.org/g/'+'12345/'+'f'*10,
                      'http://'+ 'user'+':password'+'@host', chr(92)*2+'private-host'+chr(92)+'data']:
            self.assertTrue(list(issues('README.md', value.encode())))
        self.assertFalse(list(issues('xeHentai/config.py', b'CONFIG={}')))

    def test_local_archive_activation_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            shutil.copyfile(ROOT/'xeH.py', folder/'xeH.py')
            shutil.copytree(ROOT/'xeHentai', folder/'xeHentai', ignore=shutil.ignore_patterns('__pycache__'))
            buf = io.BytesIO()
            with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
                for file in sorted((folder/'xeHentai').rglob('*.py')):
                    data = file.read_bytes()
                    if file.name == 'version.py':
                        data = data.replace(("__version__ = '%s'" % const.__version__).encode(), b"__version__ = '999.1.0'")
                    z.writestr(file.relative_to(folder).as_posix(),data)
            data = buf.getvalue()
            info = SimpleNamespace(update_id='999.1.0', sha256=hashlib.sha256(data).hexdigest())
            stage(data, info, folder)
            # Obsolete, unverified packages cannot shadow either launch mode.
            with zipfile.ZipFile(folder/'src.zip', 'w') as legacy:
                legacy.writestr('xeHentai/__init__.py', "raise RuntimeError('obsolete archive')")
            previous = (folder/POINTER).read_bytes()
            with self.assertRaises(ValueError):
                stage(b'corrupt', info, folder)
            self.assertEqual((folder/POINTER).read_bytes(),previous)
            path = pending(False,folder)
            self.assertTrue(standalone(folder))
            run = folder/'run'
            run.mkdir()
            meta = run/'run.json'
            meta.write_text(json.dumps({'build': {'version':const.__version__}}))
            self.assertIsNone(pending(False,folder,run=run))
            meta.write_text(json.dumps({'build': {'version':info.update_id,'overlay_sha256':info.sha256}}))
            self.assertEqual(pending(False,folder,run=run),path)
            env = dict(os.environ, PYTHONPATH='', XEH_CONFIG_FILE='')
            def version(mode):
                return subprocess.check_output([sys.executable,'-B','xeH.py','--auto-update',mode,'--version'],
                                               cwd=folder, env=env, stderr=subprocess.STDOUT, timeout=20)
            self.assertIn(b'999.1.0',version('download'))
            self.assertIn(const.__version__.encode(),version('off'))
            self.assertIn(const.__version__.encode(),version('check'))
            (folder/'.git').mkdir()
            self.assertIn(const.__version__.encode(),version('download'))
            (folder/'.git').rmdir()
            path.write_bytes(b'broken')
            result=version('download')
            self.assertIn(const.__version__.encode(),result)
            self.assertIn(b'SHA-256',result)

    def test_compatible_archive_rejects_wrong_version(self):
        from xeHentai.updater.archive import REQUIRED, validate
        buf = io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for name in REQUIRED:
                z.writestr('xeHentai/'+name, "__version__='2.0.0'" if name=='version.py' else '')
        with zipfile.ZipFile(buf) as z:
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                validate(z,'xeHentai','3.0.1')

    def test_missing_runtime_module_does_not_replace_good_pointer(self):
        from xeHentai.updater.archive import REQUIRED
        def package(missing):
            out = io.BytesIO()
            with zipfile.ZipFile(out,'w') as z:
                for name in REQUIRED - {missing}:
                    z.writestr('xeHentai/'+name, "__version__='999.1.0'" if name=='version.py' else '')
            data = out.getvalue()
            return data, SimpleNamespace(update_id='999.1.0',sha256=hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage(*package(None), root)
            path = pending(False,root)
            for missing in ('webui.py','rpc.py','worker.py','quality.py','partial.py',
                            'site_gate.py','updater/updater.py'):
                with self.subTest(missing=missing):
                    with self.assertRaises(ValueError):
                        stage(*package(missing), root)
                    self.assertEqual(pending(False,root),path)
