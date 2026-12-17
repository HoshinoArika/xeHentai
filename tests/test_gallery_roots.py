"""Regression cases for existing galleries outside the primary root."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xeHentai import configuration
from xeHentai.core import xeHentai


class GalleryRootsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.main = Path(tmp.name).resolve()
        self.pending = self.main / 'pending'
        self.finished = self.main / 'finished'
        self.pending.mkdir()
        self.finished.mkdir()
        self.options = configuration.resolve(dict(dir=str(self.main), finished_dir=str(self.finished),
            pending_delete_dir=str(self.pending), session_path=str(self.main/'session.json'),
            make_archive=False, auto_update='off'))

    def test_pending_precedes_login_and_network(self):
        (self.pending / 'Book [345678]').mkdir()
        engine = xeHentai(self.options)
        with patch.object(engine, '_get_httpreq', side_effect=AssertionError):
            code, guid = engine.add_task('https://exhentai.org/g/345678/abcdef1234/')
            self.assertEqual(code, 0)
            self.assertTrue(engine._all_tasks[guid].skipped)
            self.assertTrue(engine.tasks.empty())
            from xeHentai.rpc import xeHentaiRPCExtended
            rpc = xeHentaiRPCExtended(engine,None)
            self.assertTrue(rpc.task_summary()[1][0]['skipped'])
            self.assertIsNone(rpc._get_archive_path(guid))
            self.assertIsNone(rpc.get_image(guid)[1])
            self.assertEqual(rpc._get_image_path(guid,1),(None,None,None))

    def library(self):
        from xeHentai.gallery_roots import Library
        return Library(self.options)

    def test_priorities_recheck_and_no_permanent_exclusion(self):
        meta = dict(gid='42',title='New')
        lib = self.library()
        self.assertEqual(lib.locate(meta,self.options), self.main/'New')
        second = self.finished/'Moved [42]'
        second.mkdir()
        self.assertEqual(lib.locate(meta,self.options),second)
        first = self.main/'Primary [42]'
        first.mkdir()
        self.assertEqual(lib.locate(meta,self.options),first)
        moved = second.rename(self.pending/second.name)
        self.assertTrue(lib.excludes('42',refresh=True))
        with self.assertRaises(ValueError):
            lib.locate(meta,self.options)
        moved.rename(second)
        self.assertFalse(lib.excludes('42',refresh=True))
        self.assertEqual(lib.locate(meta,self.options),first)

    def test_legacy_title_id_preference_and_collision(self):
        (self.finished/'Old title').mkdir()
        meta = dict(gid='72',title='Old title')
        self.assertEqual(self.library().locate(meta,self.options),self.finished/'Old title')
        (self.main/'Old title').mkdir()
        identified = self.finished/'Renamed [72]'
        identified.mkdir()
        self.assertEqual(self.library().locate(meta,self.options),identified)
        (self.finished/'Duplicate [72]').mkdir()
        with self.assertRaises(ValueError):
            self.library().locate(meta,self.options)

    def test_pending_requires_identity_and_never_reads_images(self):
        loose = self.pending/'group'/'Title [2024]'
        loose.mkdir(parents=True)
        (loose/'42_000001_file.jpg').write_bytes(b'not an image')
        (self.pending/'Title [2025]').mkdir()
        (self.pending/'Book [45].zip').write_bytes(b'not a zip')
        (self.finished/'Book [46].zip').write_bytes(b'not a zip')
        lib = self.library()
        with patch('zipfile.ZipFile',side_effect=AssertionError), patch('PIL.Image.open',side_effect=AssertionError):
            self.assertTrue(lib.excludes('42'))
            self.assertTrue(lib.excludes('45'))
            self.assertFalse(lib.excludes('2024'))
            self.assertFalse(lib.excludes('2025'))
            self.assertEqual(lib.locate(dict(gid='46',title='New'),self.options),self.main/'New')

    def test_overlap_and_missing_storage_fail_closed(self):
        from xeHentai.gallery_roots import writable_roots,check_target
        for bad in (self.pending,self.pending/'nested',self.main,self.main.parent):
            with self.assertRaises(ValueError):
                configuration.validate(dict(self.options,finished_dir=str(bad)))
        with self.assertRaises(ValueError):
            check_target(self.pending/'oops',self.options)
        self.finished.rmdir()
        with self.assertRaises(OSError):
            with writable_roots(self.options):
                self.fail('missing secondary storage')
        self.assertFalse(self.finished.exists())
        with self.assertRaises(OSError):
            self.library().locate(dict(gid='123',title='New'),self.options)
        self.pending.rmdir()
        with self.assertRaises(OSError):
            self.library().excludes('42')

    def test_saved_queue_excluded_before_legacy_scan(self):
        import json
        from xeHentai.const import TASK_STATE_DOWNLOAD
        from xeHentai.task import Task
        from xeHentai.util.logger import Logger
        (self.pending/'Book [42]').mkdir()
        t = Task('https://exhentai.org/g/42/abcdef1234/',dict(self.options,verify_images=False),Logger())
        t.meta['filelist'] = {}
        t.state = TASK_STATE_DOWNLOAD
        Path(self.options['session_path']).write_text(json.dumps(dict(cookies={},tasks={t.guid:t.to_dict()})))
        with patch.object(Task,'scan_downloaded',side_effect=AssertionError):
            engine = xeHentai(self.options)
            self.assertTrue(engine._all_tasks[t.guid].skipped)
            self.assertTrue(engine.tasks.empty())
            engine.save_session()
            self.assertFalse(json.loads(Path(self.options['session_path']).read_text())['tasks'])

    def test_relative_paths_and_offline_fence(self):
        from xeHentai.gallery_roots import offline
        from xeHentai.naming import gallery_directories
        cfg = self.main/'settings.py'
        cfg.write_text("CONFIG={'paths':{'dir':'.','finished_dir':'finished','pending_delete_dir':'pending'}}")
        opts = configuration.load(path=cfg)[0]
        self.assertEqual(Path(opts['finished_dir']),self.finished)
        self.assertEqual(Path(opts['pending_delete_dir']),self.pending)
        for root in (self.main,self.finished,self.pending):
            (root/'Keep out [43]').mkdir()
        (self.main/'Book [52]').mkdir()
        (self.finished/'Copy [52]').mkdir()
        (self.finished/'Read [57]').mkdir()
        self.assertCountEqual(offline(opts,gallery_directories),[self.main/'Book [52]',self.finished/'Read [57]'])

    def test_offline_operations_and_startup_exclude_pending_duplicates(self):
        import json
        from PIL import Image
        from xeHentai import integrity,manifest,verification
        from xeHentai.gallery_roots import offline
        from xeHentai.util.logger import Logger
        self.options.update(verify_mode='serial',verify_level='full',manifest_auto_compact=True)
        protected = []
        for i, (root,gid) in enumerate(((self.pending,'43'),(self.main,'43'),(self.finished,'43'),
                                        (self.finished,'47'),(self.main,'48'))):
            folder = root/('moved'+str(i))
            folder.mkdir()
            image = folder/'1.png'
            Image.new('RGB',(18+i,12),'blue').save(image)
            data = dict(gid=gid,total=1,title='moved',pages={'1':dict(integrity.inspect_image(image),file=image.name)})
            record = folder/manifest.LEGACY
            record.write_text(json.dumps(data))
            if gid=='43':
                protected.append((folder,record.read_bytes()))
                image.write_bytes(b'broken')
        log = Logger()
        scopes = self.library().scopes()
        for root,opts in scopes:
            result = manifest.automatic(root,opts,log)
            self.assertEqual(result['passed'],1)
        rows = offline(self.options,verification.check_directory)
        self.assertCountEqual([(r['gid'],r['status']) for r in rows],[('47','passed'),('48','passed')])
        for folder,raw in protected:
            self.assertEqual(set(p.name for p in folder.iterdir()),{manifest.LEGACY,'1.png'})
            self.assertEqual((folder/manifest.LEGACY).read_bytes(),raw)

    def test_missing_storage_records_pending_urls_before_requests(self):
        import json
        from types import SimpleNamespace
        from xeHentai import cli
        self.finished.rmdir()
        link='https://exhentai.org/g/42/abcdef1234/'
        result=self.main/'batch.json'
        opt=SimpleNamespace(**dict(self.options,urls=[link],batch_result_file=str(result)))
        engine=xeHentai(self.options)
        with patch.object(engine,'_get_httpreq',side_effect=AssertionError), self.assertRaises(SystemExit) as stopped:
            cli.main(engine,opt)
        self.assertEqual(stopped.exception.code,3)
        self.assertFalse(self.finished.exists())
        row=json.loads(result.read_bytes())
        self.assertEqual(row['pending_urls'],[link])
        self.assertFalse(row['failed_urls'])
        self.assertEqual(row['successful'],0)

    def test_finished_zip_only_in_archive_mode(self):
        import zipfile
        from xeHentai import manifest
        archive=self.finished/'Book.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr(manifest.NAME,manifest.encode(dict(gid='42',title='Book',total=1,pages={})))
        meta=dict(gid='42',title='Other')
        lib=self.library()
        self.assertEqual(lib.locate(meta,self.options),self.main/'Other')
        self.assertEqual(lib.locate(meta,dict(self.options,make_archive=True)),self.finished/'Book')

    def test_disappearing_finished_gallery_is_not_recreated(self):
        from xeHentai.verification import ensure_gallery_folder
        folder=self.finished/'Book [42]'
        folder.mkdir()
        engine=xeHentai(self.options)
        engine.has_login=True
        code,guid=engine.add_task('https://exhentai.org/g/42/abcdef1234/')
        task=engine._all_tasks[guid]
        task.meta=dict(title='Book',total=1)
        self.assertEqual(Path(task.get_fpath()),folder)
        folder.rmdir()
        with self.assertRaises(FileNotFoundError):
            ensure_gallery_folder(task)
        self.assertFalse(folder.exists())
        self.assertFalse((self.main/'Book').exists())

    def test_hidden_groups_and_galleries_are_not_scratch(self):
        from xeHentai import manifest
        from xeHentai.gallery_roots import offline
        from xeHentai.naming import manifest_paths
        for n, prefix in enumerate(('_', '.', 'xeh-stage-'), 1):
            for root, gid in ((self.pending,str(100+n)),(self.finished,str(200+n))):
                path=root/(prefix+'group')/(prefix+'title')
                path.mkdir(parents=True)
                manifest.save(path,dict(gid=gid,title='Book',total=1,pages={}))
        lib=self.library()
        for n in range(1,4):
            self.assertTrue(lib.excludes(str(100+n)))
            path=lib.locate(dict(gid=str(200+n),title='New'),self.options)
            self.assertTrue(path.is_relative_to(self.finished))
        self.assertEqual(len(offline(self.options,manifest_paths)),3)
        self.assertEqual(len(manifest._automatic_folders(self.finished,self.options)[0]),3)

    def test_padded_gid_and_conflicting_title_cannot_redownload(self):
        from xeHentai import manifest
        folder=self.pending/'Book [46]'
        folder.mkdir()
        manifest.save(folder,dict(gid='47',total=1,pages={}))
        engine=xeHentai(self.options)
        engine.has_login=True
        for gid in ('0047','46'):
            _,guid=engine.add_task('https://exhentai.org/g/'+gid+'/abcdef1234/')
            task=engine._all_tasks[guid]
            self.assertTrue(task.skipped or getattr(task,'_pending_status',None)=='paused')
            self.assertTrue(engine.tasks.empty())

    def test_late_manifest_in_existing_directory_even_on_coarse_smb_clock(self):
        from xeHentai import manifest
        for root in (self.pending,self.finished):(root/'partial copy').mkdir()
        lib=self.library()
        lib.scopes()
        for index in (lib.blocked,lib.index(self.finished,self.options)):
            original=index._stamp
            mock=patch.object(index,'_stamp',side_effect=lambda p,i=index,s=original:i.containers.get(p,s(p)))
            mock.start()
            self.addCleanup(mock.stop)
        for root,gid in ((self.pending,'51'),(self.finished,'50')):
            manifest.save(root/'partial copy',dict(gid=gid,total=1,pages={}))
        self.assertTrue(lib.excludes('51',refresh=True))
        self.assertEqual(lib.locate(dict(gid='50',title='Other'),self.options),self.finished/'partial copy')

    def test_disappears_between_id_lookup_and_title(self):
        from xeHentai import manifest
        folder=self.finished/'Known'
        folder.mkdir()
        manifest.save(folder,dict(gid='42',total=1,pages={}))
        engine=xeHentai(self.options)
        engine.has_login=True
        _,guid=engine.add_task('https://exhentai.org/g/42/abcdef1234/')
        task=engine._all_tasks[guid]
        engine.library().bind(task)
        with tempfile.TemporaryDirectory(dir=self.main.parent) as other:
            folder.rename(Path(other)/'moved')
            task.meta.update(title='Different',total=1)
            with self.assertRaises(FileNotFoundError):
                task.get_fpath()
            self.assertFalse((self.main/'Different').exists())

    def test_cached_new_path_rechecked_before_creation(self):
        from xeHentai import manifest, verification
        engine=xeHentai(self.options)
        self.addCleanup(engine._verification_runtime.close)
        engine.has_login=True
        _,guid=engine.add_task('https://exhentai.org/g/42/abcdef1234/')
        task=engine._all_tasks[guid]
        task.meta=dict(title='New',total=1)
        proposal=Path(task.get_fpath())
        target=self.finished/'_arrived'
        target.mkdir()
        manifest.save(target,dict(gid='42',total=1,pages={}))
        self.assertEqual(verification.ensure_gallery_folder(task),target)
        self.assertFalse(proposal.exists())

    def test_rpc_refuses_foreign_folder_or_archive(self):
        import zipfile
        from xeHentai import manifest
        from xeHentai.gallery_roots import LibraryChanged
        folder=self.finished/'book'
        folder.mkdir()
        manifest.save(folder,dict(gid='42',total=1,pages={}))
        engine=xeHentai(dict(self.options,make_archive=True,delete_task_files=True))
        self.addCleanup(engine._verification_runtime.close)
        engine.has_login=True
        _,guid=engine.add_task('https://exhentai.org/g/42/abcdef1234/')
        task=engine._all_tasks[guid]
        task.meta=dict(title='book',total=1)
        self.assertEqual(Path(task.get_fpath()),folder)
        archive=folder.with_suffix('.zip')
        with zipfile.ZipFile(archive,'w') as z:z.writestr('keep',b'foreign')
        with self.assertRaises(LibraryChanged):task.cleanup(before_delete=True)
        self.assertTrue(archive.is_file())
        archive.rename(self.main/'unrelated.zip')
        manifest.save(folder,dict(gid='43',total=1,pages={}))
        with self.assertRaises(LibraryChanged):task.cleanup(before_delete=True)
        self.assertEqual(manifest.load(folder)['gid'],'43')

    def test_reject_cleanup_overlap_before_lock_or_write(self):
        from xeHentai.gallery_roots import writable_roots
        from xeHentai import manifest
        gallery=self.main/'book'
        gallery.mkdir()
        for name in ('.partials','.originals','.previous','other'):
            (gallery/name).mkdir()
        marker=gallery/'.partials'/'000001.part'
        marker.write_bytes(b'keep')
        for name in ('.partials','.originals','.previous'):
            with self.assertRaises(ValueError):
                configuration.validate(dict(self.options,pending_delete_dir=str(gallery/name)))
        manifest.save(gallery,dict(gid='42',total=1,pages={}))
        for key in ('pending_delete_dir','finished_dir'):
            with self.assertRaises(ValueError):
                with writable_roots(dict(self.options,**{key:str(gallery/'other')})):
                    self.fail('accepted a path inside a gallery')
        self.assertFalse((self.main/'.xeh.lock').exists())
        self.assertEqual(marker.read_bytes(),b'keep')

    def test_complete_cleanup_rejects_pending_inside_gallery_without_touching_files(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from tests.test_cleanup_versions import CleanupVersions
        from xeHentai import cli

        fixture = CleanupVersions()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.root = self.main
        fixture.build(upgrade=False)
        pending = fixture.folder / '.partials'
        options = dict(self.options, pending_delete_dir=str(pending), legacy_cleanup_policy='complete',
                       cleanup_existing=True, dry_run=False, gallery_id=[], legacy_cleanup_audit=None,
                       compact_manifests=False, log_path=str(self.main / 'test.log'))

        def snapshot():
            return {p.relative_to(fixture.folder): (p.stat().st_mtime_ns, p.read_bytes())
                    for p in fixture.folder.rglob('*') if p.is_file()}

        before = snapshot()
        self.assertEqual(sum(p.parent == Path('.partials') for p in before), 2)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            cli._start(SimpleNamespace(**options))
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.main / '.xeh.lock').exists())

    def test_offline_all_excluded_is_not_an_empty_or_failed_scan(self):
        import contextlib,io
        from types import SimpleNamespace
        from xeHentai import manifest,cli
        for root in (self.main,self.finished,self.pending):
            folder=root/'copy'
            folder.mkdir()
            manifest.save(folder,dict(gid='42',total=1,pages={}))
        for mode in ('cleanup_existing','check_only','compact_manifests'):
            for selected in (None,['999']) if mode!='check_only' else (None,):
                opt=SimpleNamespace(**dict(self.options,compact_manifests=False,cleanup_existing=False,
                    check_only=False,rename_existing=False,preview_names=False,preview_image_names=False,
                    dry_run=False,legacy_cleanup_audit=None,gallery_id=selected,log_path=str(self.main/'test.log')))
                setattr(opt,mode,True)
                output=io.StringIO()
                with contextlib.redirect_stdout(output),self.assertRaises(SystemExit) as stopped:
                    cli._start(opt)
                self.assertEqual(stopped.exception.code,1 if selected else 0)
                if not selected:
                    self.assertIn('skipped',output.getvalue())
                    self.assertIn('42',output.getvalue())
                for root in (self.main,self.finished,self.pending):
                    self.assertEqual([p.name for p in (root/'copy').iterdir()],[manifest.NAME])
