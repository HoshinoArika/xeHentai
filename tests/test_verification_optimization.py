import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import integrity,verification
from xeHentai import check_engine as engine

_real_job=engine._job
def crash_job(job):
    if Path(job[0]).name=='crash.png':os._exit(9)
    return _real_job(job)


class OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.options=dict(verify_mode='parallel',verify_cores=min(2,len(engine.allowed_cpus())),
            verify_pipeline=True,verify_io_threads=4,verify_prefetch_mib=1)

    def tearDown(self):self.temp.cleanup()

    def image(self,name='image.png',size=(32,32),color='red'):
        path=self.root/name;Image.new('RGB',size,color).save(path);return path

    def test_pipeline_and_direct_full_check_return_identical_information(self):
        paths=[self.image('a.png'),self.image('b.webp'),self.image('c.jpg')]
        bad=self.root/'bad.png';bad.write_bytes(b'broken');paths.append(bad)
        outputs=[]
        for enabled in (False,True):
            with engine.VerificationSession(dict(self.options,verify_pipeline=enabled)) as session:
                session.check_many([(p,None) for p in paths]);result={}
                for p in paths:
                    try:
                        info=session.result(p);result[p.name]={k:info[k] for k in ('sha256','format','size','frames','bytes')}
                    except ValueError:result[p.name]='failed'
                self.assertEqual(session.stats['checked'],3);self.assertEqual(session.stats['errors'],1)
                self.assertGreater(session.stats['decode'],0)
                outputs.append(result)
        self.assertEqual(outputs[0],outputs[1])

    def test_prefetch_budget_is_bounded_and_every_file_is_checked(self):
        paths=[self.image('%02d.bmp'%n,(300,300)) for n in range(16)]
        with engine.VerificationSession(self.options) as session:
            session.check_many([(p,None) for p in paths])
            self.assertEqual(session.stats['checked'],16)
            self.assertGreater(session.stats['prefetch_peak_bytes'],0)
            self.assertLessEqual(session.stats['prefetch_peak_bytes'],1024*1024)
            for p in paths:self.assertEqual(session.result(p)['sha256'],hashlib.sha256(p.read_bytes()).hexdigest())

    def test_oversized_prefetch_file_uses_full_direct_path(self):
        path=self.image('large.bmp',(700,700))
        with engine.VerificationSession(self.options) as session:
            info=session.inspect(path)
            self.assertEqual(session.stats['prefetch_bypassed'],1)
            self.assertEqual(session.stats['checked'],1)
            self.assertEqual(info['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())

    def test_change_after_prefetch_rechecks_current_bytes(self):
        path=self.image();before=hashlib.sha256(path.read_bytes()).hexdigest()
        with engine.VerificationSession(self.options) as session:
            read=session._reader;changed=[False]
            def replace(job,budget):
                payload=read(job,budget)
                if not changed[0]:changed[0]=True;self.image(color='blue')
                return payload
            with patch.object(session,'_reader',side_effect=replace):info=session.inspect(path)
            self.assertNotEqual(info['sha256'],before)
            self.assertEqual(info['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())

    def test_full_animation_keeps_all_frames(self):
        path=self.root/'animated.gif'
        frames=[Image.new('RGB',(20,20),color) for color in ('red','green','blue')]
        frames[0].save(path,save_all=True,append_images=frames[1:],duration=10,loop=0)
        with engine.VerificationSession(self.options) as session:
            info=session.inspect(path);self.assertEqual(info['frames'],3)

    def test_result_after_batch_has_no_extra_stat_and_next_batch_detects_change(self):
        path=self.image();info=integrity.inspect_image(path)
        data=dict(total=1,pages={'1':dict(info,file=path.name)})
        with engine.VerificationSession(self.options) as session:
            good,errors=integrity.verify_manifest(self.root,data,session)
            self.assertFalse(errors);self.assertEqual(session.stats['stat_queries'],0)
            with patch.object(engine,'signature',side_effect=AssertionError('redundant stat')):
                self.assertEqual(session.result(path)['sha256'],info['sha256'])
            self.image(color='blue')
            good,errors=integrity.verify_manifest(self.root,data,session)
            self.assertIn('1',errors);self.assertEqual(session.stats['checked'],2)

    def test_shared_pool_survives_session_close_and_is_reused(self):
        runtime=engine.VerificationRuntime()
        try:
            first=engine.VerificationSession(self.options,runtime=runtime)
            first.inspect(self.image('a.png'));first.close();pool=runtime.pool
            second=engine.VerificationSession(self.options,runtime=runtime)
            second.inspect(self.image('b.png'));second.close()
            self.assertIs(runtime.pool,pool);self.assertEqual(runtime.created,1)
            self.assertEqual(second.stats['pool_reuses'],1)
        finally:runtime.close()

    def test_cancelled_idle_session_does_not_kill_shared_pool(self):
        runtime=engine.VerificationRuntime()
        try:
            with engine.VerificationSession(self.options,runtime=runtime) as active:active.inspect(self.image())
            pool=runtime.pool
            idle=engine.VerificationSession(self.options,runtime=runtime);idle.abort()
            self.assertIs(runtime.pool,pool)
            with engine.VerificationSession(self.options,runtime=runtime) as next_session:next_session.inspect(self.image('next.png'))
            self.assertEqual(runtime.created,1)
        finally:runtime.close()

    def test_broken_shared_pool_is_replaced_for_next_gallery(self):
        runtime=engine.VerificationRuntime()
        try:
            with engine.VerificationSession(self.options,runtime=runtime) as session,patch.object(engine,'_job',crash_job):
                session.check_many([(self.image('crash.png'),None)])
                self.assertGreater(session.stats['errors'],0)
            with engine.VerificationSession(self.options,runtime=runtime) as session:
                self.assertEqual(session.inspect(self.image('next.png'))['format'],'PNG')
            self.assertEqual(runtime.created,2)
        finally:runtime.close()

    def test_changing_cpu_configuration_recreates_pool_safely(self):
        if len(engine.allowed_cpus())<2:self.skipTest('requires two CPUs')
        runtime=engine.VerificationRuntime()
        try:
            for cores in (1,2):
                with engine.VerificationSession(dict(self.options,verify_cores=cores),runtime=runtime) as session:
                    session.inspect(self.image('%d.png'%cores))
            self.assertEqual(runtime.created,2)
        finally:runtime.close()

    def test_active_time_excludes_time_between_checks(self):
        with engine.VerificationSession(self.options) as session:
            session.inspect(self.image());before=session.summary()['active_seconds']
            time.sleep(.05);after=session.summary()
            self.assertAlmostEqual(after['active_seconds'],before)
            self.assertGreater(after['session_age_seconds'],after['active_seconds'])

    def test_deleted_gallery_is_not_recreated_by_cache_flush(self):
        folder=self.root/'gallery';folder.mkdir()
        session=engine.VerificationSession(self.options,folder/'.xeh-check-cache.json')
        session.inspect(self.image());folder.rmdir();session.close()
        self.assertFalse(folder.exists())

    def test_new_scheduler_settings_validate_limits(self):
        for options in ({'verify_io_threads':0},{'verify_io_threads':65},{'verify_prefetch_mib':0},
                        {'verify_pipeline':'True'},{'verify_prefetch_mib':4097}):
            with self.assertRaises(ValueError):engine.settings(options)

    def test_flat_directory_resolution_does_not_resolve_each_image(self):
        paths=[self.image('%d.png'%n) for n in range(6)]
        data={'pages':{str(n):{'file':path.name} for n,path in enumerate(paths)}}
        real=Path.resolve
        with patch.object(Path,'resolve',autospec=True,side_effect=real) as calls:
            resolved=integrity.manifest_files(self.root,data)
            self.assertEqual(len(resolved),6);self.assertEqual(calls.call_count,1)

    def test_reader_io_failure_is_not_success(self):
        path=self.image()
        with engine.VerificationSession(self.options) as session,patch.object(session,'_reader',side_effect=OSError('share disconnected')):
            session.check_many([(path,None)])
            self.assertEqual(session.stats['checked'],0)
            with self.assertRaisesRegex(ValueError,'share disconnected'):session.result(path)

    def test_prefetched_cancellation_checkpoint_resumes_with_fresh_pool(self):
        paths=[self.image('%02d.bmp'%n,(300,300)) for n in range(20)]
        cache=self.root/'checkpoint.json'
        with engine.VerificationSession(self.options,cache,resume=True) as session:
            accept=session._accept
            def stop(key,result):accept(key,result);session.request_cancel()
            session._accept=stop
            with self.assertRaises(InterruptedError):session.check_many([(p,None) for p in paths])
            completed=session.stats['checked']
            self.assertFalse(session._active_readers)
            self.assertGreater(completed,0);self.assertLess(completed,len(paths))
        with engine.VerificationSession(self.options,cache,resume=True) as session:
            session.check_many([(p,None) for p in paths])
            self.assertEqual(session.stats['resumed'],completed)
            self.assertEqual(session.stats['checked'],len(paths)-completed)

    def test_download_cache_is_per_gallery_and_does_not_rewrite_global_cache(self):
        import logging
        from xeHentai import config
        from xeHentai.task import Task
        global_cache=self.root/'.xeh-check-cache.json';global_cache.write_text('{"version":2,"files":{}}')
        before=global_cache.read_bytes()
        cfg={k:v for k,v in vars(config).items() if not k.startswith('_')};cfg.update(dir=str(self.root))
        task=Task('https://e-hentai.org/g/123/abcdef1234/',cfg,logging.getLogger('test'))
        task.meta=dict(title='gallery',gnname='gallery',gjname='',total=1)
        folder=Path(task.get_fpath());folder.mkdir()
        session=verification.get_session(task)
        try:
            self.assertEqual(session.cache_path,folder/'.xeh-check-cache.json')
            session.inspect(self.image());session.flush_cache()
            self.assertEqual(global_cache.read_bytes(),before)
            self.assertTrue(session.cache_path.is_file())
        finally:session.close()

    def test_interrupted_batch_summary_counts_unfinished_urls_as_failed(self):
        from types import SimpleNamespace
        from xeHentai.cli import _write_batch_result
        from xeHentai.const import TASK_STATE_FINISHED,TASK_STATE_PAUSED
        target=self.root/'batch_result.json'
        core=SimpleNamespace(_all_tasks={'a':SimpleNamespace(state=TASK_STATE_FINISHED,url='finished'),
            'b':SimpleNamespace(state=TASK_STATE_PAUSED,url='unfinished')},_verification_runtime=SimpleNamespace(created=1))
        _write_batch_result(core,SimpleNamespace(batch_result_file=str(target)),True)
        data=json.loads(target.read_text(encoding='utf-8'))
        self.assertTrue(data['interrupted']);self.assertEqual(data['successful'],1)
        self.assertEqual(data['failed_urls'],[])
        self.assertEqual(data['pending_urls'],['unfinished'])

    def test_live_log_mirror_matches_primary_and_closes_cleanly(self):
        import io
        from xeHentai.util.logger import Logger
        primary=self.root/'task.log';mirror=self.root/'batch.log'
        with patch('sys.stdout',io.StringIO()):
            logger=Logger();logger.set_logfile(primary);logger.set_mirror(mirror)
            try:
                logger.info('live record')
                self.assertEqual(primary.read_bytes(),mirror.read_bytes())
                self.assertIn(b'live record',mirror.read_bytes())
            finally:logger.cleanup()
            self.assertIsNone(logger.mirrorf)

    def test_log_mirror_same_path_does_not_duplicate_records(self):
        import io
        from xeHentai.util.logger import Logger
        primary=self.root/'task.log'
        with patch('sys.stdout',io.StringIO()):
            logger=Logger();logger.set_logfile(primary);logger.set_mirror(primary)
            logger.info('one record');logger.cleanup()
        self.assertEqual(primary.read_text().count('one record'),1)

    def test_cancel_during_state_query_keeps_completed_checkpoint(self):
        path=self.image();cache=self.root/'checkpoint.json'
        with engine.VerificationSession(self.options,cache,resume=True) as session:
            session.inspect(path);real=engine.signature
            def cancel_after_stat(target):
                result=real(target);session.request_cancel();return result
            with patch.object(engine,'signature',side_effect=cancel_after_stat):
                with self.assertRaises(InterruptedError):session.check_many([(path,None)])
            self.assertTrue(session.interrupted)
        with engine.VerificationSession(self.options,cache,resume=True) as resumed:
            resumed.inspect(path)
            self.assertEqual(resumed.stats['resumed'],1)
            self.assertEqual(resumed.stats['checked'],0)

    def test_reader_is_registered_before_its_first_filesystem_query(self):
        from threading import get_native_id
        path=self.image()
        with engine.VerificationSession(self.options) as session:
            real=engine.signature;calls=[]
            def tracked(target):
                self.assertIn(get_native_id(),session._active_readers)
                calls.append(target);return real(target)
            with patch.object(engine,'signature',side_effect=tracked):session.inspect(path)
            self.assertGreaterEqual(len(calls),2)


if __name__=='__main__':unittest.main()
