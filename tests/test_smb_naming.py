"""Offline naming and creation checks. Only synthetic titles in this module."""
import errno
import logging
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from xeHentai import configuration, integrity, manifest, naming, verification
from xeHentai.task import Task


class DirectoryBudgetTests(TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.options = dict(configuration.defaults(), gallery_name='{title_enriched} {compact_meta}',
                            name_truncate=True, name_truncate_mode='keep-id',
                            smb_dir_name_max_utf8_bytes=210, directory_name_auto_retry=True,
                            path_max_utf16_units=512, verify_mode='serial', dir=work.name)

    def meta(self, title='本'*67, tags=()):
        return dict(gid='9000008', title=title, category='doujinshi', total=22, tags=list(tags))

    def task(self, **kwargs):
        t = Task('https://example.test/g/9000008/abcdef1234/', dict(self.options, **kwargs),
                 logging.getLogger('directory-budget'))
        t.meta = self.meta()
        t.meta['finished'] = 0
        self.addCleanup(lambda: getattr(t, '_verifier', None) and t._verifier.close())
        return t

    def name(self, meta, limit):
        return naming.gallery_path(self.root, meta, dict(self.options, dir_name_max_utf8_bytes=limit))[0].name

    def test_title_before_added_credits_and_no_tag_fragments(self):
        title = '旅行'*17
        meta = self.meta(title, ['artist:extra name', 'parody:'+'x'*180])
        self.assertEqual(self.name(meta, 130), title+' [9000008] [DJ] [22p]')

    def test_shorten_lists_and_restore_extra_when_room_remains(self):
        meta = self.meta('Title', ['artist:abc','artist:defghijklmnopqrstuvwxyz','parody:original'])
        wanted = '[abc +1] Title [9000008] [DJ] [orig] [22p]'
        self.assertEqual(self.name(meta, len(wanted)), wanted)
        meta = self.meta('Title', ['parody:abc','parody:def','parody:longname','parody:original'])
        wanted = 'Title [9000008] [DJ] [abc、def +1] [22p]'
        self.assertEqual(self.name(meta, len(wanted.encode())), wanted)

    def test_unambiguous_group_translation_and_event(self):
        core = '世界の旅'*10+' (Series)'
        title = '(C99) ['+'長い♥'*12+' (作者)] '+core+' [中国翻訳]'
        meta = self.meta(title, ['language:chinese','language:translated','artist:extra','group:team'])
        wanted = '(C99) [作者] '+core+' [9000008] [DJ] [zh-tr] [22p]'
        self.assertEqual(self.name(meta,len(wanted.encode())),wanted)
        self.assertEqual(self.name(meta,len(wanted.encode())-6),wanted[6:])
        self.assertEqual(meta['title'],title)

    def test_dont_remove_unknown_brackets_or_preexisting_credit(self):
        title = '[Pixiv] Artist (12345) [AI Generated] [DL版]'
        expected = title+' [9000008] [DJ] [22p]'
        self.assertEqual(self.name(self.meta(title,['parody:original']),len(expected.encode())),expected)

    def test_smb_only_budget_and_config(self):
        local = self.name(self.meta(),240)
        self.assertGreater(len(local.encode()),210)
        with patch.object(naming,'is_smb_path',return_value=True):
            self.assertLessEqual(len(self.name(self.meta(),240).encode()),210)
            self.assertEqual(naming.file_name('x'*230+'.jpg',self.root,self.options),'x'*230+'.jpg')
        self.assertTrue(naming.is_smb_path(r'\\server\share\downloads'))
        self.assertTrue(naming.is_smb_path(r'\\?\UNC\server\share'))
        with patch.object(naming,'_remote_drive',return_value=True):
            self.assertTrue(naming.is_smb_path('Z:\\downloads'))
        for bad in (False,0,31,'210'):
            with self.assertRaises(ValueError):
                naming.settings(dict(self.options,smb_dir_name_max_utf8_bytes=bad))

    def test_retry_updates_path_and_does_not_oscillate(self):
        t = self.task()
        first = Path(t.get_fpath())
        mkdir = Path.mkdir
        def limit(p,*args,**kw):
            if p.parent==self.root and len(p.name.encode())>180:
                raise OSError(errno.ENAMETOOLONG,'test')
            return mkdir(p,*args,**kw)
        with patch.object(Path,'mkdir',limit), self.assertLogs(t.logger,'INFO') as logs:
            t.scan_downloaded()
        folder = Path(t.get_fpath())
        self.assertNotEqual(folder,first)
        self.assertFalse(first.exists())
        self.assertLessEqual(len(folder.name.encode()),180)
        self.assertEqual(manifest.load(folder)['metadata']['title_selected'],t.meta['title'])
        self.assertTrue(any('WARNING' in line and '重试' in line for line in logs.output))
        self.assertEqual(Path(self.task().get_fpath()),folder)

    def test_permission_error_and_disabled_retry_do_not_change_path(self):
        for exc,enabled in [(PermissionError('denied'),True),(OSError(errno.ENAMETOOLONG,'test'),False)]:
            t = self.task(directory_name_auto_retry=enabled)
            t.get_fpath()
            with patch.object(Path,'mkdir',side_effect=exc) as create, self.assertRaises(type(exc)):
                t.scan_downloaded()
            self.assertEqual(create.call_count,1)

    def test_cancel_during_first_failure_never_creates_a_second_folder(self):
        t = self.task()
        def cancel(*args, **kwargs):
            t._verification_cancel_requested = True
            raise OSError(errno.ENAMETOOLONG, 'cancel')
        t.get_fpath()
        with patch.object(Path,'mkdir',side_effect=cancel) as create, self.assertRaises(InterruptedError):
            t.scan_downloaded()
        self.assertEqual(create.call_count,1)
        self.assertFalse(list(self.root.iterdir()))

    def test_existing_folder_and_archive_never_overwritten_on_retry(self):
        for archive in (True, False):
            t = self.task()
            t.config['make_archive'] = archive
            first = Path(t.get_fpath())
            fallback, _ = next(naming.retry_paths(self.root, t.meta,t.config,first))
            existing = Path(str(fallback)+'.zip') if archive else fallback
            if archive:
                existing.write_bytes(b'not ours')
            else:
                existing.mkdir()
                (existing/'guard').write_bytes(b'not ours')
            mkdir = Path.mkdir
            def fail(p,*a,**kw):
                if p==first:
                    raise OSError(errno.ENAMETOOLONG,'test')
                return mkdir(p,*a,**kw)
            with patch.object(Path,'mkdir',fail), self.assertRaises(FileExistsError):
                verification.ensure_gallery_folder(t)
            self.assertEqual((existing if archive else existing/'guard').read_bytes(),b'not ours')
            if archive:
                existing.unlink()

    def test_safe_name_fallback_on_name_error_and_legacy_mode(self):
        t = self.task(verify_images=False)
        t.meta['tags']=['language:japanese']
        mkdir = Path.mkdir
        calls=[]
        def fail(p,*a,**kw):
            calls.append(p.name)
            if not p.name.startswith('Gallery '):
                exc=OSError('simulated invalid name')
                exc.winerror=123
                raise exc
            return mkdir(p,*a,**kw)
        with patch.object(Path,'mkdir',fail):
            t.scan_downloaded()
        self.assertEqual(len(calls),len(set(calls)))
        self.assertEqual(Path(t.get_fpath()).name,'Gallery [9000008] [DJ] [ja] [22p]')
        self.assertTrue(Path(t.get_fpath()).is_dir())

    def test_existing_long_smb_folder_and_prior_fallback_are_stable(self):
        from xeHentai.gallery_migration import maybe_relocate
        from types import SimpleNamespace
        t = self.task()
        initial = Path(t.get_fpath())
        fallback, _ = next(naming.retry_paths(self.root,t.meta,t.config,initial))
        session=SimpleNamespace(options={'level':'full'})
        for path, smb in ((initial,True), (fallback,False)):
            path.mkdir()
            t._verified_path=str(path)
            with patch.object(naming,'is_smb_path',return_value=smb):
                self.assertEqual(maybe_relocate(t,{"total":22},dict.fromkeys(range(22)),session),path)
                self.assertTrue(path.is_dir())

    def test_real_smb_cap_create_and_reopen(self):
        parent = os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:
            self.skipTest('actual SMB not provided')
        with integrity.staging_directory(Path(parent), prefix='_name-cap-') as tmp:
            root=Path(tmp)
            self.assertEqual(root.resolve().parent, Path(parent).resolve())
            if os.name!='nt':
                self.skipTest('requires a Windows SMB path')
            t=self.task(dir=tmp)
            t.scan_downloaded()
            path=Path(t.get_fpath())
            self.assertLessEqual(len(path.name.encode()),210)
            self.assertTrue(path.is_dir())
            self.assertEqual(Path(self.task(dir=tmp).get_fpath()),path)
            self.assertEqual(manifest.load(path)['metadata']['title_selected'],t.meta['title'])
            t._verifier.close()

    def test_cli_config_cap_and_retry_propagate(self):
        from xeHentai.cli import parse_opt
        from xeHentai.core import xeHentai
        config = self.root/'config.py'
        config.write_text("CONFIG={'name_limits':{'smb_dir_name_max_utf8_bytes':210}}")
        args = ['xeH.py','--config',str(config),'--show-config',
                '--smb-dir-name-max-utf8-bytes','190','--directory-name-auto-retry','False']
        with patch('sys.argv',args),patch.object(xeHentai,'load_session'):
            parsed=parse_opt()
            engine=xeHentai(vars(parsed))
            _,guid=engine.add_task('https://e-hentai.org/g/9000008/abcdef1234/')
            saved=engine._all_tasks[guid].config
            self.assertEqual(saved['smb_dir_name_max_utf8_bytes'],190)
            self.assertIs(saved['directory_name_auto_retry'],False)
            engine._verification_runtime.close()
