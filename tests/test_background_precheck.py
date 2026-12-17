"""Background preparation behavior, actual decoding and process/launcher integration."""
import copy
import hashlib
import io
import json
import logging
import os
from pathlib import Path
from queue import Queue
from threading import Event, Thread
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import config, integrity, precheck, check_engine, verification
from xeHentai.batch_index import GalleryIndex
from xeHentai.const import *
from xeHentai.core import xeHentai
from xeHentai.util.logger import Logger


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.engines=[]

    def tearDown(self):
        for engine in self.engines:
            if engine._prechecker:engine._prechecker.close()
            for task in engine._all_tasks.values():
                if hasattr(task,'_verifier'):task._verifier.close()
            engine._verification_runtime.close();engine.logger.cleanup()
        self.tmp.cleanup()

    def fixture(self,gid,total=3,animated=False):
        folder=self.root/('gallery'+str(gid));folder.mkdir()
        pages={}
        for n in range(1,total+1):
            path=folder/('%06d.%s'%(n,'gif' if animated and n==1 else 'png'))
            frames=[Image.new('RGB',(20+n,24),(int(gid)*30%256,n*30%256,80))]
            if animated and n==1:
                frames.append(Image.new('RGB',(21,24),'red'))
                frames[0].save(path,save_all=True,append_images=frames[1:],duration=100)
            else:frames[0].save(path)
            pages[str(n)]=dict(integrity.inspect_image(path),file=path.name,source_name='original%d'%n+path.suffix)
        data=dict(gid=str(gid),title='gallery'+str(gid),total=total,pages=pages)
        integrity.atomic_json(folder/integrity.MANIFEST,data)
        return folder,data

    def engine(self,gids=('1','2','3'),**extra):
        with patch.object(xeHentai,'load_session',return_value=(0,None)):engine=xeHentai()
        self.engines.append(engine);engine.has_login=True
        engine.update_config(dir=str(self.root),log_path=str(self.root/'foreground.log'),log_mirror=str(self.root/'mirror.log'),
                background_precheck_enabled=True,background_precheck_lookahead=3,background_precheck_log=str(self.root/'background.log'),
                verify_mode='parallel',verify_cores=min(2,len(check_engine.allowed_cpus())),verify_level='full',
                image_name_mode='id-index-original',check_image_names=True,rename_existing_images=False,path_max_utf16_units=1000,**extra)
        tasks=[]
        for gid in gids:
            _,guid=engine.add_task('https://exhentai.org/g/%s/abcdef1234/'%gid)
            tasks.append(engine._all_tasks[guid])
        return engine,tasks

    def attach(self,engine,metadata=None,failures=None):
        calls=[];metadata=metadata or {};failures=failures or {}
        def get_request(policy):
            obj=SimpleNamespace(session=SimpleNamespace(headers={},close=lambda:None))
            def request(method,url,flt,suc,fail):
                gid=url.split('/')[4];calls.append(url)
                if gid in failures:return fail(failures[gid])
                row=dict(gnname='gallery'+gid,gjname='',total=3,finished=0,thumbnail_cnt=3,use_multipage_viewer=False)
                row.update(metadata.get(gid,{}));return suc(row)
            obj.request=request;return obj
        engine._get_httpreq=get_request
        engine._prechecker=precheck.Prechecker(engine)
        return engine._prechecker,calls

    def wait(self,manager,guid):
        self.assertTrue(manager.jobs[guid].ready.wait(10),'background job did not complete')
        return manager.jobs[guid]

    def test_handoff_rebinds_to_finished_and_never_recreates_main(self):
        finished=self.root/'_Finished'
        pending=self.root/'Pending'
        finished.mkdir()
        pending.mkdir()
        old,_=self.fixture(2,animated=True)
        engine,tasks=self.engine(gids=('1','2'),finished_dir=str(finished),pending_delete_dir=str(pending),
                                 keep_check_cache_after_success=True)
        manager,calls=self.attach(engine)
        manager.take(tasks[0])
        manager.schedule_after(tasks[0])
        task=tasks[1]
        job=self.wait(manager,task.guid)
        self.assertEqual(job.result['valid'],3)
        moved=old.rename(finished/'renamed')
        manager.take(task)
        task.update_meta(task._prepared_metadata[1])
        task.scan_downloaded()
        self.assertEqual(Path(task.get_fpath()),moved)
        self.assertEqual(task._verifier.cache_path.parent,moved)
        self.assertEqual(task._verifier.stats['frames_checked'],4)
        self.assertEqual(task.get_fid_unfinished(),[])
        self.assertEqual(calls,[task.url])
        self.assertFalse(old.exists())

    def test_finished_background_handoff_excludes_pending(self):
        finished = self.root/'_Finished'
        pending = self.root/'Pending'
        finished.mkdir()
        pending.mkdir()
        folder,_ = self.fixture(2, animated=True)
        gallery = folder.rename(finished/folder.name)
        (pending/'skipped [3]').mkdir()
        engine,tasks = self.engine(finished_dir=str(finished), pending_delete_dir=str(pending))
        manager,calls = self.attach(engine)
        manager.take(tasks[0])
        manager.schedule_after(tasks[0])
        job = self.wait(manager, tasks[1].guid)
        self.assertTrue(tasks[2].skipped)
        self.assertNotIn(tasks[2].guid,manager.jobs)
        self.assertEqual(job.folder, gallery)
        self.assertEqual(job.session.stats['frames_checked'],4)
        manager.take(tasks[1])
        tasks[1].update_meta(tasks[1]._prepared_metadata[1])
        tasks[1].scan_downloaded()
        self.assertEqual(tasks[1]._verifier.stats['checked'],3)
        self.assertEqual(Path(tasks[1].get_fpath()),gallery)
        self.assertEqual(calls,[tasks[1].url])
        self.assertFalse(folder.exists())

    def test_cancel_flushes_only_unchanged_evidence_and_never_temporary_urls(self):
        from xeHentai import quality, quality_policy, manifest
        folder,data=self.fixture(2)
        engine,tasks=self.engine(gids=('1','2'),quality_metadata_check=True,
            background_quality_check=True,existing_image_upgrade='smart',download_quality='prefer-original')
        manager,calls=self.attach(engine)
        def probe(pipeline,ids):
            for i in ids:
                yield i,quality_policy.Page('preview','a.png',full='temporary-secret',dimensions=(64,64))
        with patch.object(quality.Pipeline,'probe',probe):
            manager.take(tasks[0])
            manager.schedule_after(tasks[0])
            job=self.wait(manager,tasks[1].guid)
        self.assertEqual(len(job.evidence),3,job.error)
        self.assertNotIn('source_quality',manifest.load(folder)['pages']['1'])
        (folder/'000002.png').write_bytes(b'changed')
        manager.close()
        engine._prechecker=None
        saved=manifest.load(folder)
        self.assertEqual(saved['pages']['1']['source_quality']['s'],'r')
        self.assertNotIn('source_quality',saved['pages']['2'])
        self.assertNotIn('temporary-secret',repr(saved))

    def test_real_full_readonly_while_foreground_active_then_reuse_and_changed_file_recheck(self):
        folder,data=self.fixture(2,animated=True)
        before={p.name:p.read_bytes() for p in folder.iterdir()}
        engine,tasks=self.engine(gids=('1','2'))
        manager,calls=self.attach(engine)
        tasks[0].state=TASK_STATE_DOWNLOAD;manager.take(tasks[0]);manager.schedule_after(tasks[0])
        job=self.wait(manager,tasks[1].guid)
        self.assertEqual(tasks[0].state,TASK_STATE_DOWNLOAD)
        self.assertEqual(job.result['valid'],3);self.assertEqual(job.result['pending_names'],3)
        self.assertEqual(job.session.stats['checked'],3)
        self.assertEqual(job.session.stats['frames_checked'],4)
        for name,content in before.items():self.assertEqual((folder/name).read_bytes(),content)
        self.assertEqual(list(folder.glob('2_*')),[])
        tasks[0].state=TASK_STATE_FINISHED
        manager.take(tasks[1]);tasks[1].update_meta(tasks[1]._prepared_metadata[1])
        tasks[1]._gallery_index=manager.index;tasks[1]._background_manager=manager
        tasks[1].scan_downloaded()
        self.assertEqual(tasks[1]._verifier.stats['checked'],3,'unchanged pages must not be decoded a second time')
        self.assertEqual(tasks[1].get_fid_unfinished(),[])
        self.assertEqual(len(calls),1)
        self.assertNotIn('后台检查完成',(self.root/'foreground.log').read_text(encoding='utf-8'))
        self.assertIn('后台检查完成',(self.root/'background.log').read_text(encoding='utf-8'))
        path=folder/'000002.png';Image.new('RGB',(40,40),'blue').save(path)
        good,errors=integrity.verify_manifest(folder,data,tasks[1]._verifier)
        self.assertIn('2',errors);self.assertEqual(tasks[1]._verifier.stats['checked'],4)

    def test_missing_and_unavailable_skip_image_inspection_and_no_empty_directory(self):
        engine,tasks=self.engine()
        manager,_=self.attach(engine,failures={'3':ERR_GALLERY_REMOVED})
        tasks[0].state=TASK_STATE_DOWNLOAD;manager.take(tasks[0])
        with patch.object(precheck,'inspect_local',side_effect=AssertionError('must not inspect images')):
            manager.schedule_after(tasks[0])
            missing=self.wait(manager,tasks[1].guid);removed=self.wait(manager,tasks[2].guid)
        self.assertEqual(missing.result['status'],'missing-directory')
        self.assertEqual(removed.result['status'],'unavailable')
        self.assertFalse((self.root/'gallery2').exists())
        self.assertFalse((self.root/'gallery3').exists())
        self.assertIsNone(missing.session);self.assertIsNone(removed.session)
        self.assertEqual(tasks[2].state,TASK_STATE_WAITING,'background cannot fail foreground tasks early')

    def test_temporary_error_is_not_permanent_and_foreground_retries(self):
        engine,tasks=self.engine(gids=('1','2'))
        manager,_=self.attach(engine,failures={'2':ERR_CONNECTION_ERROR})
        manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        manager.take(tasks[1])
        self.assertTrue(job.error);self.assertFalse(hasattr(tasks[1],'_prepared_failure'))
        self.assertEqual(tasks[1].state,TASK_STATE_WAITING)

    def test_directory_permission_error_not_negative_lookup(self):
        engine,tasks=self.engine(gids=('1','2'));manager,_=self.attach(engine)
        real=Path.stat
        def denied(path,*a,**kw):
            if path==self.root/'gallery2':raise PermissionError('SMB denied')
            return real(path,*a,**kw)
        with patch.object(Path,'stat',denied):
            manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        self.assertIn('SMB denied',job.error)
        self.assertNotEqual(job.result.get('status'),'missing-directory')

    def test_index_reused_and_updates_after_local_gallery_creation(self):
        folder,data=self.fixture(2)
        index=GalleryIndex(self.root)
        meta=dict(gid='2',title='gallery2',gjname='')
        for _ in range(5):self.assertEqual(index.locate(meta),folder)
        self.assertEqual(index.builds,1)
        new,_=self.fixture(3);index.note(new)
        self.assertEqual(index.locate(dict(gid='3',title='gallery3',gjname='')),new)
        self.assertEqual(index.builds,1)

    def test_index_duplicate_identity_and_archived_gallery_preserved(self):
        folder,data=self.fixture(2)
        archive=integrity.archive_gallery(folder,data)
        for p in folder.iterdir():p.unlink()
        folder.rmdir()
        index=GalleryIndex(self.root)
        self.assertEqual(index.locate(dict(gid='2',title='renamed',gjname='')),folder)
        self.assertFalse(folder.exists())
        paths=list(index.readable_archives('2'));self.assertEqual(len(paths),1)
        for _,handle in paths:handle.close()
        self.fixture(3);other=self.root/'duplicate';other.mkdir()
        integrity.atomic_json(other/integrity.MANIFEST,dict(gid='3',total=1,pages={}))
        with self.assertRaisesRegex(ValueError,'multiple directories'):index.locate(dict(gid='3',title='x',gjname=''))

    def test_full_check_while_metadata_blocked(self):
        self.fixture(2)
        engine,tasks=self.engine(gids=('1','2'))
        manager,calls=self.attach(engine)
        start,release,decoded=Event(),Event(),Event()
        original=engine._get_httpreq
        inspect=precheck.inspect_local
        def slow(policy):
            req=original(policy)
            run=req.request
            def waiting(*args):
                start.set()
                if not release.wait(10):raise AssertionError('metadata timeout')
                return run(*args)
            req.request=waiting
            return req
        def checked(*args,**kw):
            result=inspect(*args,**kw)
            if result['valid']==3:decoded.set()
            return result
        engine._get_httpreq=slow
        with patch.object(precheck,'inspect_local',checked):
            try:
                manager.schedule_after(tasks[0])
                self.assertTrue(start.wait(2))
                self.assertTrue(decoded.wait(5),'web wait blocked local full decoding')
                self.assertFalse(manager.jobs[tasks[1].guid].ready.is_set())
            finally:release.set()
            job=manager.take(tasks[1])
        self.assertEqual(len(calls),1)
        self.assertEqual(job.session.stats['checked'],3)
        self.assertTrue(tasks[1]._prepared_metadata)

    def test_metadata_workers_overlap_and_honor_window(self):
        engine,tasks=self.engine(gids=('1','2','3','4'),background_metadata_workers=2,
                                 background_metadata_lookahead=2)
        manager,calls=self.attach(engine)
        first,release=Event(),Event()
        original=engine._get_httpreq
        def slow(policy):
            req=original(policy)
            run=req.request
            def waiting(method,url,*args):
                if '/g/2/' in url:
                    first.set()
                    if not release.wait(8):raise AssertionError('test timeout')
                return run(method,url,*args)
            req.request=waiting
            return req
        engine._get_httpreq=slow
        try:
            manager.schedule_after(tasks[0])
            self.assertTrue(first.wait(3))
            self.wait(manager,tasks[2].guid)
            self.assertFalse(manager.jobs[tasks[3].guid].web_started)
        finally:release.set()
        manager.take(tasks[1])
        manager.schedule_after(tasks[1])
        self.wait(manager,tasks[3].guid)
        self.assertCountEqual(calls,[t.url for t in tasks[1:]])

    def test_local_lookahead_without_metadata_and_foreground_take(self):
        self.fixture(3)
        engine,tasks=self.engine(background_metadata_lookahead=1)
        manager,calls=self.attach(engine)
        done=Event()
        real=precheck.inspect_local
        def inspect(*args,**kwargs):
            result=real(*args,**kwargs)
            done.set()
            return result
        with patch.object(precheck,'inspect_local',inspect):
            manager.schedule_after(tasks[0])
            self.assertTrue(done.wait(5))
            self.wait(manager,tasks[1].guid)
            self.assertEqual(calls,[tasks[1].url])
            job=manager.take(tasks[2])
        self.assertEqual(job.result['valid'],3)
        self.assertTrue(job.priority)
        self.assertEqual(calls,[tasks[1].url,tasks[2].url])

    def test_slow_local_preparation_does_not_block_another_gallery(self):
        self.fixture(2);self.fixture(3)
        engine,tasks=self.engine(gids=('1','2','3'))
        manager,_=self.attach(engine);blocked=Event();release=Event();fast=Event()
        original=precheck.inspect_local
        def inspect(folder,meta,*args):
            if str(meta['gid'])=='2':
                blocked.set()
                if not release.wait(8):raise AssertionError('test did not release slow preparation')
            result=original(folder,meta,*args)
            if str(meta['gid'])=='3':fast.set()
            return result
        with patch.object(precheck,'inspect_local',inspect):
            try:
                manager.schedule_after(tasks[0]);self.assertTrue(blocked.wait(4))
                self.assertTrue(fast.wait(5),'another gallery must finish while the first is blocked in preparation')
                self.assertFalse(manager.jobs[tasks[1].guid].ready.is_set())
            finally:release.set()
            jobs=[self.wait(manager,task.guid) for task in tasks[1:]]
        self.assertEqual([job.result['valid'] for job in jobs],[3,3])
        self.assertEqual(engine._verification_runtime.created,1,'coordinators must share the existing CPU pool')

    def test_same_gallery_foreground_is_deferred(self):
        self.fixture(1)
        engine,tasks=self.engine(gids=('1','1'))
        manager,_=self.attach(engine)
        tasks[0].state=TASK_STATE_DOWNLOAD;manager.take(tasks[0]);manager.schedule_after(tasks[0])
        job=self.wait(manager,tasks[1].guid)
        self.assertEqual(job.result['status'],'deferred-same-gallery');self.assertIsNone(job.session)

    def test_lookahead_and_duplicate_url_reuse_both_metadata_and_full_results(self):
        self.fixture(2)
        engine,tasks=self.engine(gids=('1','2','2','2','4'),background_metadata_workers=2)
        manager,calls=self.attach(engine)
        manager.take(tasks[0]);manager.schedule_after(tasks[0])
        jobs=[self.wait(manager,task.guid) for task in tasks[1:4]]
        self.assertEqual(len(manager.jobs),3)
        self.assertNotIn(tasks[4].guid,manager.jobs)
        self.assertEqual(len(calls),1)
        # Two metadata workers and directory hints may enqueue identical URLs
        # out of order. Exactly one job must decode all three frames, and the
        # other two must reuse exactly those validated files.
        self.assertEqual([job.result['valid'] for job in jobs],[3,3,3])
        self.assertCountEqual([(job.session.stats['checked'],job.session.stats['frames_checked'])
                               for job in jobs],[(3,3),(0,0),(0,0)])
        self.assertEqual(len(jobs[0].session.cache),3)
        for job in jobs[1:]:
            self.assertEqual(job.session.cache,jobs[0].session.cache)
        self.assertEqual([job.metadata_at for job in jobs],[jobs[0].metadata_at]*3)

    def test_config_or_credentials_changed_discards_metadata_and_session(self):
        self.fixture(2);engine,tasks=self.engine(gids=('1','2'))
        manager,_=self.attach(engine);manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        engine.headers['Cookie']='synthetic changed'
        self.assertIsNone(manager.take(tasks[1]))
        self.assertFalse(hasattr(tasks[1],'_prepared_metadata'));self.assertFalse(hasattr(tasks[1],'_verifier'))

    def test_cancel_background_checkpoint_and_restart_decodes_remaining_pages(self):
        self.fixture(2,total=12)
        engine,tasks=self.engine(gids=('1','2'))
        manager,_=self.attach(engine,metadata={'2':{'total':12}})
        real=check_engine.VerificationSession._run_jobs;done=Event()
        def pause(session,jobs,error):
            result=real(session,jobs,error)
            if session.background:
                done.set()
                while not manager.stop.wait(.01):pass
            return result
        with patch.object(check_engine.VerificationSession,'_run_jobs',pause):
            manager.schedule_after(tasks[0]);self.assertTrue(done.wait(10));manager.cancel()
            job=self.wait(manager,tasks[1].guid)
        manager.close()
        self.assertIn('interrupted',json.loads((self.root/'gallery2/.xeh-check-cache.json').read_text(encoding='utf-8')))
        engine._prechecker=None
        replacement=precheck.Prechecker(engine);engine._prechecker=replacement
        replacement.schedule_after(tasks[0]);restored=self.wait(replacement,tasks[1].guid)
        self.assertGreaterEqual(restored.session.stats['resumed'],1)
        self.assertEqual(restored.result['valid'],12)
        self.assertLess(restored.session.stats['checked'],12)
        self.assertEqual(tasks[1].state,TASK_STATE_WAITING)

    def test_pending_rename_transaction_never_read_or_modified_in_background(self):
        folder,_=self.fixture(2);journal=folder/precheck.image_names.JOURNAL;journal.write_text('pending',encoding='utf-8')
        engine,tasks=self.engine(gids=('1','2'));manager,_=self.attach(engine)
        with patch.object(precheck,'inspect_local',side_effect=AssertionError('pending transaction needs foreground recovery')):
            manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        self.assertEqual(job.result['status'],'pending-rename-recovery');self.assertIsNone(job.session)
        self.assertEqual(journal.read_text(),'pending')

    def test_default_and_invalid_settings_and_log_isolation(self):
        self.assertFalse(config.background_precheck_enabled)
        for opts in ({'background_precheck_enabled':'True'},{'background_precheck_lookahead':0},
                     {'background_precheck_lookahead':33},{'background_precheck_enabled':True,'background_precheck_log':'same.log','log_path':'same.log'},
                     {'background_precheck_enabled':True,'log_path':'background_precheck.log'}):
            with self.assertRaises(ValueError):precheck.settings(opts)
        root=Logger(console=False);root.set_logfile(self.root/'silent.log')
        with patch('sys.stdout',new_callable=io.StringIO) as output:
            root.warning('silent background warning');root.error('silent background error')
        self.assertEqual(output.getvalue(),'');root.cleanup()

    def test_known_removed_html_and_public_to_private_metadata_fallback(self):
        from xeHentai import filters
        failure=[]
        filters.flt_metadata(SimpleNamespace(status_code=200,text='<html>This gallery has been removed or is unavailable.</html>'),lambda meta:self.fail('removed page cannot succeed'),failure.append)
        self.assertEqual(failure,[ERR_GALLERY_UNAVAILABLE])
        with patch('sys.stdout',new_callable=io.StringIO) as output:
            task=precheck.Task('https://exhentai.org/g/2/abcdef1234/',{},Logger())
            task.set_fail(ERR_GALLERY_UNAVAILABLE);task.log_error()
        self.assertNotIn('HTTP 404',output.getvalue())
        self.fixture(2);engine,tasks=self.engine(gids=('1','2'))
        tasks[1].url=tasks[1].url.replace('exhentai.org','e-hentai.org')
        manager,calls=self.attach(engine)
        original=engine._get_httpreq
        def get(policy):
            request=original(policy);real=request.request
            def call(method,url,flt,suc,fail):
                if 'e-hentai.org' in url:calls.append(url);return fail(ERR_ONLY_VISIBLE_EXH)
                return real(method,url,flt,suc,fail)
            request.request=call;return request
        engine._get_httpreq=get
        manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        self.assertEqual(job.result['valid'],3)
        self.assertEqual([url.split('/')[2] for url in calls],['e-hentai.org','exhentai.org'])
        self.assertIn('exhentai.org',job.resolved_url)

    def test_malformed_unrelated_manifest_does_not_break_other_galleries(self):
        folder,_=self.fixture(2)
        broken=self.root/'broken';broken.mkdir();(broken/integrity.MANIFEST).write_text('bad json')
        index=GalleryIndex(self.root)
        self.assertEqual(index.locate(dict(gid='2',title='gallery2',gjname='')),folder)

    def test_foreground_waits_for_same_directory_background_reader_before_mutation(self):
        folder,_=self.fixture(2)
        engine,tasks=self.engine(gids=('1','2'))
        manager,_=self.attach(engine);started=Event();release=Event();claimed=Event()
        real=precheck.inspect_local
        def blocked(*a,**kw):
            started.set();release.wait(5);return real(*a,**kw)
        with patch.object(precheck,'inspect_local',blocked):
            manager.schedule_after(tasks[0]);self.assertTrue(started.wait(5))
            # Different URL/ID resolving to the same old directory must also wait.
            task=tasks[0]
            thread=Thread(target=lambda:(manager.reserve_folder(folder,task),claimed.set()))
            thread.start();self.assertFalse(claimed.wait(.05))
            release.set();thread.join(5);self.assertTrue(claimed.is_set())

    def test_grouped_root_reports_do_not_rebuild_index_and_external_directory_does(self):
        folder,_=self.fixture(2)
        group=self.root/'group';group.mkdir();folder.rename(group/folder.name);folder=group/folder.name
        index=GalleryIndex(self.root);meta=dict(gid='2',title='gallery2',gjname='')
        self.assertEqual(index.locate(meta),folder)
        for n in range(3):
            integrity.atomic_json(self.root/'check_report.json',{'round':n})
            self.assertEqual(index.locate(meta),folder)
        self.assertEqual(index.builds,1)
        new,_=self.fixture(3)
        # Reproduce the real failure: directory timestamps may not advance yet.
        real_stamp=index._stamp
        with patch.object(index,'_stamp',side_effect=lambda path:index.containers.get(path,real_stamp(path))):
            self.assertEqual(index.locate(dict(gid='3',title='gallery3',gjname='')),new)
        self.assertEqual(index.builds,2)

    def test_transient_background_worker_errors_are_retried_locally_at_handoff(self):
        self.fixture(2);engine,tasks=self.engine(gids=('1','2'));manager,_=self.attach(engine)
        def unavailable_worker(session,jobs,error):
            for key,job in jobs.items():error(key,job,RuntimeError('temporary worker failure'))
        with patch.object(check_engine.VerificationSession,'_run_jobs',unavailable_worker):
            manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        self.assertEqual(job.result['valid'],0)
        self.assertEqual(len(job.session.errors),3)
        manager.take(tasks[1]);tasks[1].update_meta(tasks[1]._prepared_metadata[1])
        tasks[1]._gallery_index=manager.index;tasks[1]._background_manager=manager
        tasks[1].scan_downloaded()
        self.assertEqual(tasks[1].get_fid_unfinished(),[])
        self.assertEqual(tasks[1]._verifier.stats['checked'],3)

    def test_expired_metadata_refetched_without_discarding_same_run_full_results(self):
        self.fixture(2);engine,tasks=self.engine(gids=('1','2'));manager,_=self.attach(engine)
        manager.schedule_after(tasks[0]);job=self.wait(manager,tasks[1].guid)
        job.metadata_at=time.monotonic()-301
        manager.take(tasks[1])
        self.assertFalse(hasattr(tasks[1],'_prepared_metadata'))
        self.assertIs(tasks[1]._verifier,job.session)
        # Simulate the normal fresh metadata response; unchanged local pages still need no decode.
        tasks[1].update_meta(job.metadata);tasks[1]._gallery_index=manager.index;tasks[1]._background_manager=manager
        tasks[1].scan_downloaded()
        self.assertEqual(tasks[1]._verifier.stats['checked'],3)
        self.assertEqual(tasks[1].get_fid_unfinished(),[])

    def test_duplicate_removed_url_reuses_availability_result_without_image_checks(self):
        engine,tasks=self.engine(gids=('1','2','2'))
        manager,calls=self.attach(engine,failures={'2':ERR_GALLERY_REMOVED})
        manager.schedule_after(tasks[0])
        jobs=[self.wait(manager,task.guid) for task in tasks[1:]]
        self.assertEqual(len(calls),1)
        self.assertTrue(all(job.result['status']=='unavailable' and job.session is None for job in jobs))
        self.assertEqual(jobs[0].metadata_at,jobs[1].metadata_at)

    def test_waiting_foreground_precedes_next_background_lease(self):
        runtime=check_engine.VerificationRuntime();options=check_engine.settings()
        entered=[];first=Event();fg_wait=Event();bg_wait=Event();release=Event()
        def active():
            with runtime.lease(options,background=True):first.set();release.wait(5)
        def foreground():
            fg_wait.set()
            with runtime.lease(options):entered.append('foreground')
        def background():
            bg_wait.set()
            with runtime.lease(options,background=True):entered.append('background')
        threads=[Thread(target=active),Thread(target=background),Thread(target=foreground)]
        try:
            threads[0].start();self.assertTrue(first.wait(3))
            threads[1].start();self.assertTrue(bg_wait.wait(3))
            threads[2].start();self.assertTrue(fg_wait.wait(3))
            deadline=time.monotonic()+3
            while not runtime.foreground_waiters and time.monotonic()<deadline:time.sleep(.01)
            self.assertEqual(runtime.foreground_waiters,1)
            release.set()
            for thread in threads:thread.join(5);self.assertFalse(thread.is_alive())
            self.assertEqual(entered,['foreground','background'])
        finally:release.set();runtime.close()


    def test_default_five_second_handoff_reports_before_session_exists_and_stops(self):
        engine,tasks=self.engine(gids=('1','2'))
        manager,calls=self.attach(engine)
        task=tasks[1]
        job=precheck.Job(task.guid,task.url,copy.deepcopy(task.config),manager._auth())
        job.phase='识别本地目录';manager.jobs[task.guid]=job
        seen=Event();lines=[];failures=[];original=task.logger.info
        def info(fmt,*args,**kwargs):
            message=fmt%args if args else fmt
            if message.startswith('后台接管等待：'):
                lines.append((time.monotonic(),message));seen.set()
            return original(fmt,*args,**kwargs)
        def take():
            try:manager.take(task)
            except BaseException as exc:failures.append(exc)
        start=time.monotonic()
        with patch.object(task.logger,'info',info):
            thread=Thread(target=take);thread.start()
            try:
                self.assertTrue(seen.wait(7),'default 5-second handoff wait must be visible before session creation')
                self.assertGreaterEqual(lines[0][0]-start,4.8)
                self.assertIn('识别本地目录',lines[0][1]);self.assertIn('尚未开始图片校验',lines[0][1])
            finally:job.ready.set();thread.join(3)
            self.assertFalse(thread.is_alive());self.assertEqual(failures,[])
            count=len(lines);Event().wait(.1);self.assertEqual(len(lines),count)
        self.assertEqual(len(lines),1);self.assertEqual(calls,[])

    def test_handoff_before_session_creation_reports_later_session_and_keeps_logs_separate(self):
        self.fixture(2);engine,tasks=self.engine(gids=('1','2'),verify_progress_interval_seconds=.05)
        manager,calls=self.attach(engine);task=tasks[1]
        located=Event();release_location=Event();checking=Event();release_check=Event()
        no_session=Event();with_session=Event();failures=[];lines=[]
        locate=manager.index.locate;inspect=precheck.inspect_local;original=task.logger.info
        def blocked_location(*args,**kwargs):
            located.set()
            if not release_location.wait(4):raise RuntimeError('test location timeout')
            return locate(*args,**kwargs)
        def blocked_inspect(*args,**kwargs):
            checking.set()
            if not release_check.wait(4):raise RuntimeError('test inspection timeout')
            return inspect(*args,**kwargs)
        def info(fmt,*args,**kwargs):
            message=fmt%args if args else fmt
            if message.startswith('后台接管等待：'):
                lines.append(message)
                (with_session if '已检查' in message else no_session).set()
            return original(fmt,*args,**kwargs)
        def take():
            try:manager.take(task)
            except BaseException as exc:failures.append(exc)
        with patch.object(manager.index,'locate',blocked_location),patch.object(precheck,'inspect_local',blocked_inspect),patch.object(task.logger,'info',info):
            manager.schedule_after(tasks[0]);self.assertTrue(located.wait(3))
            thread=Thread(target=take);thread.start()
            try:
                self.assertTrue(no_session.wait(2));self.assertIsNone(manager.jobs[task.guid].session)
                release_location.set();self.assertTrue(checking.wait(3));self.assertTrue(with_session.wait(2))
                job=manager.jobs[task.guid]
                job.session.progress('background-progress-route-sentinel')
                self.assertIn('background-progress-route-sentinel',(self.root/'background.log').read_text(encoding='utf-8'))
                self.assertNotIn('background-progress-route-sentinel',(self.root/'foreground.log').read_text(encoding='utf-8'))
            finally:release_location.set();release_check.set();thread.join(5)
        self.assertFalse(thread.is_alive());self.assertEqual(failures,[])
        self.assertEqual(task._verifier.stats['checked'],3)
        before=len(lines);Event().wait(.1);self.assertEqual(len(lines),before)
        self.assertIn('RAM',next(line for line in lines if '已检查' in line))
        self.assertNotIn('后台检查完成',(self.root/'foreground.log').read_text(encoding='utf-8'))
        self.assertNotIn('后台接管等待',(self.root/'background.log').read_text(encoding='utf-8'))

    def test_handoff_wait_cancel_and_directory_reservation_report_without_late_output(self):
        for kind in ('take','reserve'):
            with self.subTest(kind=kind):
                engine,tasks=self.engine(gids=('1','2'),verify_progress_interval_seconds=.03)
                manager,calls=self.attach(engine);task=tasks[1]
                job=precheck.Job('other',task.url,copy.deepcopy(task.config),manager._auth())
                job.local_gid=task.gid;job.folder=self.root/'same';manager.local_active[job.guid]=job
                seen=Event();errors=[];lines=[];original=task.logger.info
                def info(fmt,*args,**kwargs):
                    if fmt.startswith('后台接管等待：'):lines.append(fmt%args);seen.set()
                    return original(fmt,*args,**kwargs)
                def wait():
                    try:
                        if kind=='take':manager.take(task)
                        else:manager.reserve_folder(job.folder,task)
                    except BaseException as exc:errors.append(exc)
                with patch.object(task.logger,'info',info):
                    thread=Thread(target=wait);thread.start()
                    try:self.assertTrue(seen.wait(2))
                    finally:manager.cancel();thread.join(3);job.ready.set()
                self.assertFalse(thread.is_alive());self.assertEqual(len(errors),1);self.assertIsInstance(errors[0],InterruptedError)
                self.assertIn('同作品' if kind=='take' else '同目录',lines[0])
                count=len(lines);Event().wait(.05);self.assertEqual(count,len(lines))


class RealSMBBackgroundTests(unittest.TestCase):
    def test_real_smb_readonly_reuse_and_cancel_resume(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('real SMB not configured')
        for method in ('test_full_check_while_metadata_blocked',
                       'test_real_full_readonly_while_foreground_active_then_reuse_and_changed_file_recheck',
                       'test_cancel_background_checkpoint_and_restart_decodes_remaining_pages'):
            with self.subTest(method=method),integrity.staging_directory(Path(parent),prefix='_background-check-') as folder:
                test=BackgroundTests(method);test.setUp()
                try:test.root=Path(folder);getattr(test,method)()
                finally:test.tearDown()


if __name__=='__main__':unittest.main()
