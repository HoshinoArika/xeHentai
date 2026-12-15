"""Only isolated fixtures and simulated HTTP. Never exercise cleanup on a library."""
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from PIL import Image
from xeHentai import configuration, integrity, manifest, outcomes, verification
from xeHentai.core import xeHentai
from xeHentai.const import ERR_GALLERY_REMOVED, TASK_STATE_FAILED


class RemovedGalleryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fixture(Path(self.tmp.name))

    def fixture(self, root):
        self.root = root
        self.folder = root / 'old'
        self.folder.mkdir()
        for name in ('.partials', '.originals'):
            (self.folder/name).mkdir()
        pages = {}
        for i in (1, 2):
            path = self.folder / ('%d.png' % i)
            Image.new('RGB', (10, 10), (30*i, 60, 70)).save(path)
            info = integrity.inspect_image(path)
            original = '.originals/%06d.source' % i
            pages[str(i)] = dict(info, file=path.name, original=original, original_sha256=info['sha256'])
            for name in (original, '.partials/%06d.part' % i):
                (self.folder/name).write_bytes(path.read_bytes())
        self.data = dict(gid='9000051', total=2, complete=True, pages=pages, title='local')
        manifest.save(self.folder, self.data)
        self.opts = configuration.resolve(dict(dir=str(root), make_archive=False, verify_mode='parallel',
                                         verify_cores=2, verify_level='full', run_directory=str(root/'report')))
        self.log = logging.getLogger('offline')

    def audit(self, dry=False, **overrides):
        from xeHentai.unavailable import inspect_local
        return inspect_local('9000051', dict(self.opts, **overrides), self.log, dry_run=dry)

    def test_final_404_checks_local_without_masking_failure(self):
        with patch.object(xeHentai, 'load_session', return_value=None):
            core = xeHentai()
        self.addCleanup(core._verification_runtime.close)
        core.has_login = True
        url = 'https://exhentai.org/g/9000051/abcdef1234/'
        _, guid = core.add_task(url, **self.opts)
        task = core._all_tasks[guid]
        req = Mock()
        req.request.side_effect = lambda m, u, f, ok, fail: fail(ERR_GALLERY_REMOVED)
        with patch.object(core, '_get_httpreq', return_value=req):
            core._do_task(guid)
        req.request.assert_called_once()
        self.assertEqual(task.state, TASK_STATE_FAILED)
        self.assertEqual(task._unavailable_local['valid'], 2)
        self.assertEqual(task._unavailable_local['cleanup']['removed_files'], 4)
        self.assertEqual(task._unavailable_local['quality'], 'unknown')
        self.assertEqual(manifest.load(self.folder)['pages']['1']['original'], '1.png')
        verification.progress_rows([task], 'failed', self.opts)
        import json
        report = Path(self.opts['run_directory'])
        row = json.loads((report/'check_report.json').read_text(encoding='utf8'))[0]
        self.assertEqual(row['local_gallery']['valid'], 2)
        self.assertEqual(row['status'], 'failed')
        self.assertIn(url, (report/'failed_urls.txt').read_text(encoding='utf8'))

    def test_error_http_with_removal_text_is_not_deletion_authority(self):
        from xeHentai import filters
        from xeHentai.errors import PageError
        from types import SimpleNamespace
        for status in (403, 429, 503):
            response = SimpleNamespace(status_code=status, text='This gallery has been removed or is unavailable.')
            fail = Mock()
            with self.assertRaises(PageError):
                filters.flt_metadata(response, Mock(), fail)
            fail.assert_not_called()

    def test_prepared_failure_and_non_permanent_errors(self):
        from xeHentai.const import ERR_GALLERY_UNAVAILABLE, ERR_CONNECTION_ERROR
        for code in (ERR_CONNECTION_ERROR, ERR_GALLERY_UNAVAILABLE):
            with patch.object(xeHentai, 'load_session', return_value=None):
                core = xeHentai()
            self.addCleanup(core._verification_runtime.close)
            core.has_login = True
            url = 'https://exhentai.org/g/9000051/abcdef1234/'
            _, guid = core.add_task(url, **self.opts)
            task = core._all_tasks[guid]
            task._prepared_failure = (url, code)
            with patch('requests.sessions.Session.request', side_effect=AssertionError('unexpected HTTP')):
                core._do_task(guid)
            self.assertEqual(task.state, TASK_STATE_FAILED)
            if code == ERR_CONNECTION_ERROR:
                self.assertIsNone(task._unavailable_local)
                self.assertTrue((self.folder/'.partials/000001.part').exists())
            else:
                self.assertEqual(task._unavailable_local['cleanup']['removed_files'], 4)

    def test_full_required_even_with_quick_and_interrupted_name_change(self):
        marker = self.folder/'.xeh-name-migration.json'
        marker.touch()
        with self.assertRaises(ValueError):
            self.audit()
        self.assertTrue((self.folder/'.partials/000001.part').exists())
        marker.unlink()
        result = self.audit(True, verify_level='quick')
        self.assertEqual(result['verification']['level'], 'full')
        self.assertEqual(result['verification']['checked'], 2)

    def test_preview_hashes_and_preserves_mismatches_and_unknown_files(self):
        for name in ('.partials/000001.part', '.originals/000002.source', '.partials/000003.part'):
            (self.folder/name).write_bytes(b'')
        stage = self.folder/'.convert-work'
        stage.mkdir()
        (stage/'private').write_bytes(b'stay')
        self.assertEqual(self.audit(True)['cleanup']['files'], 2)
        self.assertTrue((self.folder/'.partials/000002.part').exists())
        self.assertEqual(self.audit()['cleanup']['removed_files'], 2)
        for name in ('.partials/000001.part', '.originals/000002.source', '.partials/000003.part', '.convert-work/private'):
            self.assertTrue((self.folder/name).is_file())

    def test_original_checks_are_independent_of_final_files(self):
        (self.folder/'.originals/000001.source').write_bytes(b'corrupt')
        result = self.audit(verify_originals=True)
        self.assertEqual(result['valid'], 2)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('1', result['source_errors'])
        self.assertTrue((self.folder/'.partials/000002.part').exists())

    def test_missing_or_ambiguous_gallery_no_creation(self):
        manifest.save(self.root/'other', self.data)
        self.assertEqual(self.audit()['status'], 'unresolved')
        self.assertTrue((self.folder/'.partials/000001.part').exists())

    def test_policy_transaction_and_bad_final_refuse_deletion(self):
        for overrides in (dict(unavailable_gallery_local_policy='check'), dict(keep_previous_image=True),
                          dict(verify_images=False), dict(original_backup_policy='always'),
                          dict(download_range=[(1, 1)]), dict(legacy_cleanup_policy='report'),
                          dict(cleanup_temp_after_success=False)):
            self.audit(**overrides)
            self.assertTrue((self.folder/'.partials/000001.part').exists())
        (self.folder/'.partials/000002.resume').touch()
        self.audit()
        self.assertTrue((self.folder/'.partials/000001.part').exists())
        (self.folder/'.partials/000002.resume').unlink()
        (self.folder/'2.png').write_bytes(b'bad')
        result = self.audit()
        self.assertEqual(result['status'], 'partial')
        self.assertIn('2', result['errors'])
        self.assertTrue((self.folder/'.partials/000001.part').exists())

    def test_cancel_after_unlink_rechecks_and_recovers(self):
        unlink = Path.unlink
        def interrupt(path, *args, **kwargs):
            result = unlink(path, *args, **kwargs)
            if path.suffix in ('.part', '.source'):
                raise KeyboardInterrupt
            return result
        with patch.object(Path, 'unlink', interrupt), self.assertRaises(KeyboardInterrupt):
            self.audit()
        self.assertTrue((self.folder/manifest.STATE).exists())
        self.assertEqual(self.audit()['cleanup']['removed_files'], 3)
        self.assertFalse((self.folder/manifest.STATE).exists())
        self.assertFalse((self.folder/'.originals').exists())
        self.assertFalse((self.folder/'.partials').exists())
        for p in manifest.load(self.folder)['pages'].values():
            self.assertEqual(p['sha256'], integrity.inspect_image(self.folder/p['file'])['sha256'])

    @unittest.skipUnless(os.environ.get('XEH_TEST_SMB_PARENT'), 'requires SMB')
    def test_smb_cancel_and_recovery(self):
        with integrity.staging_directory(Path(os.environ['XEH_TEST_SMB_PARENT']), prefix='_unavailable-') as root:
            self.fixture(Path(root))
            self.test_cancel_after_unlink_rechecks_and_recovers()
