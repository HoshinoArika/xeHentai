from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from xeHentai import integrity


class SMBStagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)

    def tearDown(self):self.tmp.cleanup()

    def test_share_acl_fallback_can_write_and_cleans_up(self):
        with patch.object(integrity.tempfile,'TemporaryDirectory',side_effect=PermissionError('0700 DACL refused')), \
             patch.object(integrity,'_is_unc_path',return_value=True):
            with integrity.staging_directory(self.root) as value:
                folder=Path(value);self.assertEqual(folder.parent,self.root)
                integrity.atomic_json(folder/'manifest.json',{'complete':True})
                self.assertTrue((folder/'manifest.json').exists())
            self.assertFalse(folder.exists())

    def test_transient_not_empty_retries_only_empty_directory(self):
        folder=self.root/'stage';folder.mkdir()
        transient=OSError('delayed close');transient.winerror=145
        with patch.object(integrity,'_is_unc_path',return_value=True), patch.object(
                Path,'rmdir',side_effect=[transient,None]) as remove:
            integrity.remove_empty_directory(folder)
            self.assertEqual(remove.call_count,2)
        note=folder/'note';note.write_bytes(b'private')
        with patch.object(integrity,'_is_unc_path',return_value=True), patch.object(
                Path,'rmdir',side_effect=transient) as remove:
            with self.assertRaises(OSError):
                integrity.remove_empty_directory(folder)
            remove.assert_called_once()
        self.assertEqual(note.read_bytes(),b'private')

    def test_local_permission_error_does_not_weaken_permissions(self):
        with patch.object(integrity.tempfile,'TemporaryDirectory',side_effect=PermissionError('denied')), \
             patch.object(integrity,'_is_unc_path',return_value=False):
            with self.assertRaises(PermissionError):
                with integrity.staging_directory(self.root):self.fail('must not enter')
        self.assertEqual(list(self.root.iterdir()),[])

    def test_share_fallback_cleans_on_application_error(self):
        with patch.object(integrity.tempfile,'TemporaryDirectory',side_effect=PermissionError('DACL refused')), \
             patch.object(integrity,'_is_unc_path',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'save failed'):
                with integrity.staging_directory(self.root) as value:
                    (Path(value)/'partial.png').write_bytes(b'partial')
                    raise RuntimeError('save failed')
        self.assertEqual(list(self.root.iterdir()),[])

    def test_other_share_errors_propagate(self):
        with patch.object(integrity.tempfile,'TemporaryDirectory',side_effect=OSError('share disconnected')):
            with self.assertRaisesRegex(OSError,'share disconnected'):
                with integrity.staging_directory(self.root):self.fail('must not enter')

    def test_normal_local_staging_retains_standard_behavior(self):
        with integrity.staging_directory(self.root) as value:
            folder=Path(value);self.assertTrue(folder.is_dir())
            self.assertEqual(folder.parent,self.root)
        self.assertFalse(folder.exists())


if __name__=='__main__':unittest.main()
