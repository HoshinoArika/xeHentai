import io
from pathlib import Path
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import check_engine as engine, config
from xeHentai import integrity

_real_job=engine._job

def slow_job(job):
    real_verify=engine._verify_job
    def delayed_verify(value):
        time.sleep(.15)
        return real_verify(value)
    # Delay inside the production execution marker, rather than before it.
    with patch.object(engine,'_verify_job',side_effect=delayed_verify):
        return _real_job(job)


class RAMVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.options=dict(verify_mode='parallel',verify_cores=min(2,len(engine.allowed_cpus())),
            verify_level='full',verify_io_threads=2,verify_prefetch_mib=512)

    def tearDown(self):self.temp.cleanup()

    def image(self,name='image.png'):
        path=self.root/name;Image.new('RGB',(20,20),'red').save(path);return path

    def test_default_budget_and_explicit_existing_values(self):
        self.assertEqual(config.verify_prefetch_mib,512)
        self.assertEqual(engine.settings()['prefetch_mib'],512)
        for budget in (64,512,1024,2048,4096):
            self.assertEqual(engine.settings(dict(verify_prefetch_mib=budget))['prefetch_mib'],budget)

    def test_original_cli_uses_512_and_accepts_2gib_override(self):
        from xeHentai.cli import parse_opt
        with patch('sys.argv',['xeH','--check-only']):
            self.assertEqual(parse_opt().verify_prefetch_mib,512)
        with patch('sys.argv',['xeH','--check-only','--verify-prefetch-mib','2048']):
            self.assertEqual(parse_opt().verify_prefetch_mib,2048)

    def test_duplicate_requests_have_a_consistent_progress_total(self):
        path=self.image()
        with engine.VerificationSession(self.options) as session:
            session.check_many([(path,None),(path,None)])
            state=session.progress_snapshot()
            self.assertEqual(state['total'],1);self.assertEqual(state['completed'],1)

    def test_budget_wait_is_reported_and_released(self):
        budget=engine._ReadBudget(10);cancel=Event();done=Event()
        budget.acquire(10,cancel)
        thread=Thread(target=lambda:(budget.acquire(5,cancel),done.set()))
        thread.start()
        try:
            deadline=time.perf_counter()+1
            while budget.snapshot()[1]!=1 and time.perf_counter()<deadline:time.sleep(.005)
            self.assertEqual(budget.snapshot(),(10,1));self.assertFalse(done.is_set())
            budget.release(10);self.assertTrue(done.wait(1))
            self.assertEqual(budget.snapshot(),(5,0));budget.release(5)
            self.assertGreater(budget.wait_seconds,0);self.assertEqual(budget.wait_peak,1)
        finally:cancel.set();budget.release(0);thread.join(1)

    def test_cancelled_budget_wait_does_not_consume_allowance(self):
        budget=engine._ReadBudget(10);cancel=Event();errors=[]
        budget.acquire(10,cancel)
        def wait():
            try:budget.acquire(5,cancel)
            except InterruptedError:errors.append('cancelled')
        thread=Thread(target=wait);thread.start()
        deadline=time.perf_counter()+1
        while budget.snapshot()[1]!=1 and time.perf_counter()<deadline:time.sleep(.005)
        cancel.set();budget.release(0);thread.join(1)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,['cancelled'])
        self.assertEqual(budget.snapshot(),(10,0));budget.release(10)

    def test_heartbeat_continues_while_state_query_is_blocked(self):
        path=self.image();messages=[];seen=Event();blocked=Event()
        def progress(message):messages.append(message);seen.set()
        with engine.VerificationSession(self.options,progress=progress) as session:
            session.inspect(path)
            def signature(target):
                blocked.set()
                if not seen.wait(2):raise AssertionError('heartbeat blocked by stat/session lock')
                return real(target)
            real=engine.signature
            with patch.object(engine,'PROGRESS_INTERVAL',.02),patch.object(engine,'signature',side_effect=signature):
                session.check_many([(path,None)])
            self.assertTrue(blocked.is_set());self.assertTrue(seen.is_set())
            self.assertIn('phase file-state',messages[0]);self.assertIn('0/1',messages[0])
            self.assertIsNone(session._heartbeat_thread)
            count=len(messages);time.sleep(.04);self.assertEqual(len(messages),count)

    def test_progress_snapshot_does_no_filesystem_queries(self):
        with engine.VerificationSession(self.options) as session:
            with patch.object(Path,'stat',side_effect=AssertionError('status did filesystem I/O')):
                state=session.progress_snapshot()
            self.assertEqual(state['budget_bytes'],512*1024*1024)
            self.assertEqual(state['executing'],0)

    def test_execution_telemetry_is_distinct_from_submitted_tasks(self):
        paths=[self.image('%d.png'%n) for n in range(6)];states=[]
        with engine.VerificationSession(self.options,progress=lambda m:states.append(session.progress_snapshot())) as session:
            with patch.object(engine,'PROGRESS_INTERVAL',.02),patch.object(engine,'_job',slow_job):
                session.check_many([(p,None) for p in paths])
            self.assertEqual(session.stats['checked'],6)
            self.assertGreater(session.stats['executing_peak'],0)
            self.assertLessEqual(session.stats['executing_peak'],self.options['verify_cores'])
            self.assertTrue(any(s.get('submitted',0)>s['executing'] for s in states))
            self.assertGreater(session.stats['dispatch_seconds'],0)
            # Windows CPU clock granularity can report zero for tiny parent work.
            self.assertGreaterEqual(session.stats['parent_cpu_seconds'],0)
            self.assertIsNone(session._heartbeat_thread)

    def test_full_animation_frame_count_and_file_bytes_remain_identical(self):
        path=self.root/'animation.gif'
        frames=[Image.new('RGB',(20,20),color) for color in ('red','blue','green')]
        frames[0].save(path,save_all=True,append_images=frames[1:],duration=20,loop=0)
        before=path.read_bytes();baseline=integrity.inspect_image(path)
        for budget in (1,512,2048):
            with engine.VerificationSession(dict(self.options,verify_prefetch_mib=budget)) as session:
                actual=session.inspect(path)
                for key in ('frames','bytes','sha256','format','size'):self.assertEqual(actual[key],baseline[key])
                self.assertEqual(session.stats['frames_checked'],3)
        self.assertEqual(path.read_bytes(),before)

    def test_progress_callback_failure_does_not_cancel_verification(self):
        path=self.image()
        def broken(message):raise RuntimeError('display failure')
        with engine.VerificationSession(self.options,progress=broken) as session:
            with patch.object(engine,'PROGRESS_INTERVAL',.02),patch.object(engine,'_job',slow_job):
                session.inspect(path)
            self.assertEqual(session.stats['checked'],1)
            self.assertGreater(session.stats['progress_callback_errors'],0)

    def test_cancelled_batch_stops_heartbeat_before_return(self):
        path=self.image();messages=[]
        with engine.VerificationSession(self.options,progress=messages.append) as session:
            session.request_cancel()
            with self.assertRaises(InterruptedError):session.check_many([(path,None)])
            self.assertIsNone(session._heartbeat_thread)
            self.assertFalse(session._reader_phases)

    def run_interruption(self,user,force_full=False):
        from xeHentai.core import xeHentai
        from xeHentai.const import XEH_STATE_FULL_EXIT,XEH_STATE_SOFT_EXIT
        with patch.object(xeHentai,'load_session',return_value=None),patch('sys.stdout',io.StringIO()) as output:
            core=xeHentai();_,guid=core.add_task('https://e-hentai.org/g/123/abcdef1234/')
            def interrupted(guid):
                core._exit=XEH_STATE_FULL_EXIT if user or force_full else XEH_STATE_SOFT_EXIT
                core._user_cancelled=user
                raise InterruptedError('verification cancelled' if user else 'unexpected I/O interruption')
            with patch.object(core,'_do_task',side_effect=interrupted),patch.object(core,'save_session',return_value=None):
                core._task_loop()
            return core._all_tasks[guid],output.getvalue()

    def test_user_cancellation_is_unfinished_without_error_traceback(self):
        from xeHentai.const import TASK_STATE_WAITING
        task,output=self.run_interruption(True)
        self.assertEqual(task.state,TASK_STATE_WAITING)
        self.assertIn('cancelled by user',output);self.assertIn(task.url,output)
        self.assertNotIn('Traceback',output);self.assertNotIn('ERROR -',output)

    def test_critical_shutdown_is_not_mislabeled_as_user_cancellation(self):
        from xeHentai.const import TASK_STATE_FAILED
        task,output=self.run_interruption(False,force_full=True)
        self.assertEqual(task.state,TASK_STATE_FAILED)
        self.assertIn('ERROR -',output);self.assertNotIn('cancelled by user',output)

    def test_unexpected_io_interruption_is_still_an_error(self):
        from xeHentai.const import TASK_STATE_FAILED
        task,output=self.run_interruption(False)
        self.assertEqual(task.state,TASK_STATE_FAILED)
        self.assertIn('ERROR -',output);self.assertIn('unexpected I/O interruption',output)


if __name__=='__main__':unittest.main()
