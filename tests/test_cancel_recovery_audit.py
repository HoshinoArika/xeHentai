from tests.manifest_test_support import read_manifest_json
import io,json,logging,os
from pathlib import Path
from queue import Queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from PIL import Image
from xeHentai import config,integrity,verification
from xeHentai.check_engine import VerificationSession
from xeHentai.const import *
from xeHentai.core import xeHentai
from xeHentai.task import Task
from xeHentai.worker import HttpWorker,Monitor


class CancelRecoveryAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.sessions=[]
        self.cfg={k:v for k,v in vars(config).items() if not k.startswith('_')}
        self.cfg.update(dir=str(self.root),verify_mode='serial',verify_cores=1,verify_level='full')

    def tearDown(self):
        for session in self.sessions:session.close()
        self.temp.cleanup()

    def task(self,total=6):
        task=Task('https://e-hentai.org/g/123/abcdef1234/',dict(self.cfg),Mock())
        task.meta=dict(title='fixture',total=total,finished=0,gnname='fixture',gjname='')
        return task

    def verifier(self,task):
        session=verification.get_session(task);self.sessions.append(session);return session

    def fixture(self):
        folder=self.root/'fixture';folder.mkdir();pages={}
        for n in range(1,7):
            path=folder/('%06d.png'%n);Image.new('RGB',(20,20),(n,0,0)).save(path)
            pages[str(n)]=dict(integrity.inspect_image(path),file=path.name,conversion=dict(target='original'))
        integrity.atomic_json(folder/integrity.MANIFEST,dict(gid='123',total=6,title='fixture',pages=pages,complete=True))
        return folder

    def interrupt_scan(self):
        task=self.task();session=self.verifier(task);accept=session._accept
        def cancel(key,result):
            accept(key,result)
            if session.stats['checked']==2:session.request_cancel()
        with patch.object(session,'_accept',side_effect=cancel):
            with self.assertRaises(InterruptedError):task.scan_downloaded()
        return session

    def test_native_restart_reuses_only_interrupted_full_checkpoint(self):
        self.fixture();first=self.interrupt_scan();completed=first.stats['checked']
        next_task=self.task();next_session=self.verifier(next_task);next_task.scan_downloaded()
        self.assertEqual(next_session.stats['resumed'],completed)
        self.assertEqual(next_session.stats['checked'],6-completed)
        fresh=self.task();fresh_session=self.verifier(fresh);fresh.scan_downloaded()
        self.assertEqual(fresh_session.stats['resumed'],0);self.assertEqual(fresh_session.stats['checked'],6)

    def test_cancel_before_rechecking_keeps_previous_interrupted_checkpoint(self):
        self.fixture();first=self.interrupt_scan()
        second=self.task();session=self.verifier(second);session.request_cancel();session.close()
        saved=json.loads(session.cache_path.read_text(encoding='utf-8'))
        self.assertEqual(len(saved['interrupted']['files']),first.stats['checked'])
        third=self.task();restored=self.verifier(third);third.scan_downloaded()
        self.assertEqual(restored.stats['resumed'],first.stats['checked'])

    def test_verifier_created_after_cancel_does_not_start_a_pool(self):
        self.fixture();task=self.task();engine=self.engine();engine._all_tasks={task.guid:task};engine._user_cancelled=True
        engine._term_threads();session=self.verifier(task)
        with self.assertRaises(InterruptedError):task.scan_downloaded()
        self.assertEqual(session.stats['checked'],0);self.assertIsNone(session._pool)

    def test_old_session_close_cannot_restore_removed_checkpoint(self):
        self.fixture();first=self.interrupt_scan()
        cache=first.cache_path
        self.assertTrue(cache.exists())
        restored=self.task();session=self.verifier(restored);restored.scan_downloaded()
        self.assertEqual(session.stats['resumed'],first.stats['checked'])
        self.assertFalse(cache.exists())
        first.close();session.close()
        self.assertFalse(cache.exists())

    def test_old_session_close_cannot_resurrect_a_consumed_checkpoint(self):
        self.cfg.update(keep_check_cache_after_success=True)
        self.fixture();first=self.interrupt_scan()
        restored=self.task();session=self.verifier(restored);restored.scan_downloaded()
        self.assertNotIn('interrupted',json.loads(first.cache_path.read_text(encoding='utf-8')))
        before=first.cache_path.read_bytes();first.close()
        self.assertEqual(first.cache_path.read_bytes(),before)
        self.assertNotIn('interrupted',json.loads(first.cache_path.read_text(encoding='utf-8')))

    def test_changed_checkpoint_file_is_rechecked_and_not_marked_complete(self):
        folder=self.fixture();first=self.interrupt_scan()
        history=json.loads(first.cache_path.read_text(encoding='utf-8'))
        key=history['interrupted']['files'][0];path=Path(json.loads(key)[0]);page=str(int(path.stem))
        Image.new('RGB',(22,22),'blue').save(path)
        task=self.task();session=self.verifier(task);task.scan_downloaded()
        self.assertIn(int(page),task.get_fid_unfinished())
        self.assertEqual(session.stats['resumed'],first.stats['checked']-1)
        self.assertNotEqual(task.state,TASK_STATE_FINISHED)

    def test_local_repair_does_not_swallow_cancellation(self):
        folder=self.fixture();manifest=folder/integrity.MANIFEST
        data=read_manifest_json(manifest);entry=data['pages']['1']
        original=folder/'retained.source';original.write_bytes((folder/entry['file']).read_bytes())
        entry.update(original=original.name,original_sha256=entry['sha256'])
        (folder/entry['file']).write_bytes(b'broken')
        integrity.atomic_json(manifest,data)
        task=self.task();session=self.verifier(task)
        def cancelled(*args,**kwargs):session.request_cancel();raise InterruptedError('cancelled during repair')
        with patch.object(session,'inspect',side_effect=cancelled):
            with self.assertRaisesRegex(InterruptedError,'cancelled during repair'):task.scan_downloaded()

    def test_finished_page_remembered_after_move_resumes_without_redecode(self):
        task=self.task(total=2);task.scan_downloaded();self.sessions.append(task._verifier)
        raw=Path(verification.raw_path(task,1));Image.new('RGB',(20,20),'red').save(raw,format='PNG')
        task.renamed_map[1]='source.png';task.set_fid_finished(1)
        task._verifier.request_cancel();task._verifier.close()
        restored=self.task(total=2);session=self.verifier(restored);restored.scan_downloaded()
        self.assertEqual(restored.get_fid_unfinished(),[2])
        self.assertEqual(session.stats['resumed'],1);self.assertEqual(session.stats['checked'],0)

    def engine(self):
        with patch.object(xeHentai,'load_session',return_value=None):return xeHentai()

    def test_stop_state_and_worker_exit_are_published_before_verifier_wakes(self):
        engine=self.engine();engine._user_cancelled=True
        task=self.task();worker=SimpleNamespace(_exit=lambda unused:False)
        def inspect():
            self.assertEqual(engine._exit,XEH_STATE_FULL_EXIT)
            self.assertTrue(worker._exit(None));self.assertTrue(task._cancelled_by_user)
        task._verifier=Mock();task._verifier.request_cancel.side_effect=inspect
        finished=self.task();finished.state=TASK_STATE_FINISHED;finished._verifier=Mock()
        engine._all_tasks={task.guid:task,finished.guid:finished};engine._all_threads[0]=[worker]
        engine._term_threads();task._verifier.request_cancel.assert_called_once()
        finished._verifier.request_cancel.assert_not_called()

    def test_soft_exit_cannot_resurrect_completed_or_cancelled_engine(self):
        engine=self.engine()
        for state in (XEH_STATE_FULL_EXIT,XEH_STATE_CLEAN):
            engine._exit=state;engine._request_soft_exit();self.assertEqual(engine._exit,state)
        engine._exit=XEH_STATE_RUNNING;engine._request_soft_exit();self.assertEqual(engine._exit,XEH_STATE_SOFT_EXIT)

    def test_cancelled_active_task_is_saved_as_waiting_and_explicit_pause_stays_paused(self):
        task=self.task();task.state=TASK_STATE_DOWNLOAD;task.mark_cancelled()
        self.assertEqual(task.state,TASK_STATE_WAITING)
        restored=Task('',{},Mock()).from_dict(task.to_dict());self.assertEqual(restored.state,TASK_STATE_WAITING)
        task.mark_cancelled();self.assertEqual(task.logger.info.call_count,1)
        paused=self.task();paused.state=TASK_STATE_PAUSED;paused.mark_cancelled()
        self.assertEqual(paused.state,TASK_STATE_PAUSED)

    def test_saved_cancelled_task_loads_without_eager_verification(self):
        task=self.task();task.state=TASK_STATE_DOWNLOAD;task.meta['filelist']={};task.mark_cancelled()
        (self.root/'h.json').write_text(json.dumps(dict(tasks={task.guid:task.to_dict()},cookies={})),encoding='utf-8')
        previous=Path.cwd()
        try:
            os.chdir(self.root)
            with patch.object(Task,'scan_downloaded',side_effect=AssertionError('eager scan before logging')):
                engine=xeHentai()
            self.assertEqual(engine._all_tasks[task.guid].state,TASK_STATE_WAITING)
            self.assertEqual(engine.tasks.get_nowait(),task.guid)
        finally:os.chdir(previous)

    def test_interrupted_outcome_replaces_stale_passed_report_and_failed_url_list(self):
        from xeHentai.cli import _write_task_outcome
        task=self.task();task.state=TASK_STATE_WAITING
        verification.write_report(self.root,[dict(gid='123',url=task.url,status='passed')])
        engine=SimpleNamespace(_all_tasks={task.guid:task},_user_cancelled=True,_verification_runtime=SimpleNamespace(created=0))
        options=SimpleNamespace(dir=str(self.root),verify_images=True,batch_result_file=str(self.root/'batch.json'))
        _write_task_outcome(engine,options,True)
        row=json.loads((self.root/'check_report.json').read_text())[0]
        self.assertEqual(row['status'],'interrupted');self.assertIn('checked_at',row)
        self.assertEqual((self.root/'failed_urls.txt').read_text().strip(),'')
        self.assertEqual((self.root/'pending_urls.txt').read_text().strip(),task.url)
        batch=json.loads((self.root/'batch.json').read_text(encoding='utf-8'));self.assertTrue(batch['cancelled_by_user'])
        engine._user_cancelled=False;_write_task_outcome(engine,options,True)
        self.assertEqual(json.loads((self.root/'check_report.json').read_text())[0]['status'],'failed')

    def test_repeated_keyboard_interrupt_still_waits_for_task_completion(self):
        from xeHentai.cli import _run_tasks
        engine=self.engine();task=self.task();engine._all_tasks={task.guid:task};engine.logger=Mock()
        options=SimpleNamespace(urls=['url'],dir=str(self.root),verify_images=False,batch_result_file=None)
        with patch.object(engine,'add_task'),patch('xeHentai.cli.Thread') as thread,patch('xeHentai.cli.Event') as event,patch('xeHentai.cli.time.sleep',side_effect=KeyboardInterrupt),patch.object(engine,'_cleanup') as cleanup:
            event.return_value.wait.side_effect=[KeyboardInterrupt,None]
            with self.assertRaises(SystemExit) as stopped:_run_tasks(engine,options)
        self.assertEqual(stopped.exception.code,130)
        self.assertEqual(event.return_value.wait.call_count,2)
        thread.return_value.join.assert_called_once();cleanup.assert_called_once()

    def test_already_failed_task_stays_failed_in_a_cancelled_batch_report(self):
        from xeHentai.cli import _write_task_outcome
        failed=self.task();failed.state=TASK_STATE_FAILED
        waiting=self.task();waiting.gid='124';waiting.url='https://e-hentai.org/g/124/abcdef1234/'
        engine=SimpleNamespace(_all_tasks={failed.guid:failed,waiting.guid:waiting},_user_cancelled=True,_verification_runtime=SimpleNamespace(created=0))
        options=SimpleNamespace(dir=str(self.root),verify_images=True,batch_result_file=None)
        _write_task_outcome(engine,options,True)
        rows={r['gid']:r for r in json.loads((self.root/'check_report.json').read_text())}
        self.assertEqual(rows['123']['status'],'failed');self.assertEqual(rows['124']['status'],'interrupted')

    def test_completed_engine_keyboard_interrupt_does_not_print_after_completion(self):
        from xeHentai.cli import _run_tasks
        engine=self.engine();task=self.task();task.state=TASK_STATE_FINISHED
        engine._all_tasks={task.guid:task};engine.logger=Mock()
        options=SimpleNamespace(urls=['url'],dir=str(self.root),verify_images=False,batch_result_file=None)
        def signal_during_final_poll(unused):
            engine._exit=XEH_STATE_CLEAN
            raise KeyboardInterrupt()
        with patch.object(engine,'add_task'),patch('xeHentai.cli.Thread') as thread,patch('xeHentai.cli.time.sleep',side_effect=signal_during_final_poll):
            with self.assertRaises(SystemExit) as stopped:_run_tasks(engine,options)
        self.assertEqual(stopped.exception.code,0);engine.logger.info.assert_not_called()
        self.assertFalse(engine._user_cancelled);thread.return_value.join.assert_called_once()

    def test_worker_cancel_does_not_log_exception_or_retry_network_filter(self):
        queue=Queue();queue.put('url');stop=[False];logger=Mock();flt=Mock()
        worker=HttpWorker('test',queue,flt,Mock(),Mock(),logger=logger,keep_alive=lambda *a,**k:False)
        worker._exit=lambda unused:stop[0]
        def interrupted(*a,**k):stop[0]=True;raise InterruptedError('cancelled')
        worker.request=interrupted;worker.run()
        logger.warning.assert_not_called();flt.assert_not_called()

    def test_worker_real_io_interruption_still_reports_error(self):
        queue=Queue();queue.put('url');stop=[False];logger=Mock()
        flt=Mock(side_effect=lambda *a:stop.__setitem__(0,True))
        worker=HttpWorker('test',queue,flt,Mock(),Mock(),logger=logger,keep_alive=lambda *a,**k:False)
        worker._exit=lambda unused:stop[0];worker.request=Mock(side_effect=InterruptedError('real I/O failure'))
        worker.run();logger.warning.assert_called_once();flt.assert_called_once()

    def test_worker_created_after_stop_already_observes_global_exit(self):
        engine=self.engine();engine._exit=XEH_STATE_FULL_EXIT
        worker=engine._get_httpworker('late',Queue(),Mock(),Mock(),Mock(),Mock(),None,10,False,None)
        self.assertTrue(worker._exit(None))

    def test_archive_final_verification_cancel_is_unfinished_without_error(self):
        from xeHentai.worker import ArchiveWorker
        task=self.task();task.state=TASK_STATE_FINISHED;stop=[False]
        worker=ArchiveWorker(task.logger,task,exit_check=lambda unused:stop[0],user_cancelled=lambda:True)
        def interrupted():stop[0]=True;raise InterruptedError('cancelled during archive verification')
        task.make_archive=Mock(side_effect=interrupted);worker.run()
        self.assertEqual(task.state,TASK_STATE_WAITING);task.logger.error.assert_not_called()

    def test_archive_queued_at_cancel_does_not_start_or_claim_success(self):
        from xeHentai.worker import ArchiveWorker
        task=self.task();task.state=TASK_STATE_FINISHED;task.make_archive=Mock()
        worker=ArchiveWorker(task.logger,task,exit_check=lambda unused:True,user_cancelled=lambda:True)
        worker.run();task.make_archive.assert_not_called();self.assertEqual(task.state,TASK_STATE_WAITING)

    def test_final_monitor_cancellation_is_restartable_and_not_failed(self):
        task=self.task();task.meta['finished']=6;task.state=TASK_STATE_DOWNLOAD;task._cancelled_by_user=True
        stop=[False];task.rename_fname=Mock()
        monitor=Monitor(Mock(),None,task.logger,task,exit_check=lambda unused:stop[0]);monitor.set_title=Mock()
        def interrupted():stop[0]=True;raise InterruptedError('cancelled during final check')
        task.rename_fname.side_effect=interrupted;monitor.run()
        self.assertEqual(task.state,TASK_STATE_WAITING);task.logger.error.assert_not_called()
        self.assertTrue(any('cancelled by user' in str(c) for c in task.logger.info.call_args_list))


if __name__=='__main__':unittest.main()
