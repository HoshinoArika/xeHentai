import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.name == 'nt', 'requires Windows cmd.exe')
class BatchOutputQuotingTests(unittest.TestCase):
    def test_raw_quoted_trailing_backslash_breaks_arguments(self):
        broken=self.run_batch(r'\\server\share\downloads\GalleryDownload'+'\\',False)
        self.assertNotEqual(broken[-2:],['--probe','on'])

    def test_dot_component_preserves_all_path_shapes(self):
        for root in (r'\\server\share\downloads\GalleryDownload',
                     '\\\\server\\share\\downloads\\GalleryDownload\\',
                     'C:\\',r'C:\Some Folder\下载', 'C:\\Some Folder\\下载\\'):
            with self.subTest(root=root):
                args=self.run_batch(root,True)
                self.assertEqual(args[-2:],['--probe','on'])
                self.assertEqual(Path(args[1]),Path(root))

    @staticmethod
    def run_batch(root,fixed):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            (folder/'args.py').write_text('import sys,json\nprint(json.dumps(sys.argv[1:],ensure_ascii=False))',encoding='utf-8')
            tail='\\.' if fixed else ''
            (folder/'run.bat').write_bytes(('@echo off\r\nchcp 65001 >nul\r\nset "PYTHONUTF8=1"\r\n'
                'set "OUTPUT_DIR='+root+'"\r\n"'+sys.executable+'" "'+str(folder/'args.py')+'" -d "%OUTPUT_DIR%'+tail+'" --probe on\r\n').encode('utf-8'))
            result=subprocess.run(['cmd.exe','/d','/c',str(folder/'run.bat')],capture_output=True,text=True,
                encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),timeout=10)
            assert result.returncode==0,result.stderr
            return json.loads(result.stdout)


if __name__=='__main__':unittest.main()
