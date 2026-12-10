import io
import logging
from pathlib import Path
from queue import Queue
import tempfile
from threading import Event,Thread
import time
import unittest
from unittest.mock import Mock,patch

from requests.exceptions import ConnectionError,ProxyError,ReadTimeout
from urllib3.exceptions import MaxRetryError,ReadTimeoutError
from xeHentai import proxy
from xeHentai.const import XEH_STATE_SOFT_EXIT,XEH_STATE_CLEAN
from xeHentai.util.logger import Logger
from xeHentai.worker import HttpReq,HttpWorker,speed_checker


class RuntimeLoggingTests(unittest.TestCase):
    def test_additional_launcher_captures_preserve_user_logs_without_duplicates(self):
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',io.StringIO()) as output:
            root=Path(value);primary=root/'primary.log';mirror=root/'user.log';capture=root/'capture.log';script=root/'script.log'
            logger=Logger();logger.set_logfile(primary);logger.set_mirror(mirror)
            logger.set_additional_files([primary,mirror,capture,script,script])
            try:
                logger.gallery_heading(1,1,'https://exhentai.org/g/123/abcdef1234/')
                logger.warning('retry warning');logger.error('final error')
                expected=output.getvalue()
                for path in (primary,mirror,capture,script):self.assertEqual(path.read_text(encoding='utf-8'),expected)
            finally:logger.cleanup()
            self.assertFalse(logger.additional_files)

    def test_concurrent_console_and_file_have_identical_order(self):
        entered=Event()
        class SlowConsole(io.StringIO):
            def write(self,text):
                result=super().write(text)
                if 'first message' in text:
                    entered.set();time.sleep(.03)
                return result
        with tempfile.TemporaryDirectory() as value:
            output=SlowConsole();path=Path(value)/'run.log'
            with patch('sys.stdout',output):
                logger=Logger();logger.set_logfile(path)
                first=Thread(target=lambda:logger.info('first message'))
                second=Thread(target=lambda:(entered.wait(1),logger.warning('second message')))
                first.start();second.start();first.join();second.join()
                self.assertEqual(path.read_text(encoding='utf-8').splitlines(),output.getvalue().splitlines())
                self.assertIn('first message',path.read_text(encoding='utf-8').splitlines()[0])
                logger.cleanup()

    def test_gallery_headings_keep_spacing_in_console_and_both_live_logs(self):
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',io.StringIO()) as output:
            primary=Path(value)/'task.log';mirror=Path(value)/'script.log'
            logger=Logger();logger.set_logfile(primary);logger.set_mirror(mirror)
            try:
                logger.info('previous gallery finished')
                for index in (1,2):
                    url='https://exhentai.org/g/%d/abcdef1234/'%index
                    logger.gallery_heading(index,2,url)
                    logger.warning('task warning %d',index)
                    logger.error('task error %d',index)
                console=output.getvalue()
                self.assertEqual(primary.read_text(encoding='utf-8'),console)
                self.assertEqual(mirror.read_text(encoding='utf-8'),console)
                for index in (1,2):
                    block='\n\n'+'='*60+'\n[DOWNLOAD %d/2]\n\n'%index
                    block+='https://exhentai.org/g/%d/abcdef1234/\n\n'%index+'='*60+'\n\n'
                    self.assertEqual(console.count(block),1)
                self.assertIn('WARN -',console);self.assertIn('ERROR -',console)
            finally:logger.cleanup()

    def test_gallery_heading_cannot_interleave_with_worker_records(self):
        entered=Event()
        class SlowConsole(io.StringIO):
            def write(self,text):
                result=super().write(text)
                if '[DOWNLOAD ' in text:
                    entered.set();time.sleep(.03)
                return result
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',SlowConsole()) as output:
            path=Path(value)/'task.log';logger=Logger();logger.set_logfile(path)
            try:
                heading=Thread(target=lambda:logger.gallery_heading(1,2,'https://example.test/gallery'))
                worker=Thread(target=lambda:(entered.wait(1),logger.info('worker message')))
                heading.start();worker.start();heading.join();worker.join()
                console=output.getvalue()
                self.assertEqual(path.read_text(encoding='utf-8'),console)
                self.assertTrue(console.startswith('\n\n'+'='*60+'\n[DOWNLOAD 1/2]'))
                self.assertIn('='*60+'\n\nINFO',console)
                self.assertEqual(console.count('worker message'),1)
            finally:logger.cleanup()

    def test_multiline_windows_messages_do_not_double_carriage_returns(self):
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',io.StringIO()) as output:
            path=Path(value)/'task.log';logger=Logger();logger.set_logfile(path)
            try:
                logger.error('first\r\nsecond\nthird')
                self.assertNotIn(b'\r\r\n',path.read_bytes())
                self.assertEqual(path.read_text(encoding='utf-8'),output.getvalue())
                self.assertEqual(len(output.getvalue().splitlines()),3)
            finally:logger.cleanup()

    def test_live_file_flushes_without_cleanup(self):
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',io.StringIO()):
            path=Path(value)/'run.log';logger=Logger();logger.set_logfile(path)
            try:
                logger.info('visible now')
                self.assertIn('visible now',path.read_text(encoding='utf-8'))
                self.assertRegex(path.read_text(encoding='utf-8'),r'\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]')
            finally:logger.cleanup()

    def test_percent_text_and_bad_format_never_break_file_logging(self):
        with tempfile.TemporaryDirectory() as value,patch('sys.stdout',io.StringIO()):
            path=Path(value)/'run.log';logger=Logger();logger.set_logfile(path)
            try:
                logger.info('100% done');logger.error('bad %d','not-an-int')
                self.assertIn('100% done',path.read_text(encoding='utf-8'))
                self.assertIn('not-an-int',path.read_text(encoding='utf-8'))
            finally:logger.cleanup()

    def test_completion_is_after_workers_and_final_session_write(self):
        from xeHentai.core import xeHentai
        from xeHentai.i18n import i18n
        with patch.object(xeHentai,'load_session',return_value=None),patch('sys.stdout',io.StringIO()) as output:
            engine=xeHentai();engine._exit=XEH_STATE_SOFT_EXIT
            release=Event()
            worker=Thread(target=lambda:(release.wait(1),engine.logger.info('worker drained')))
            engine._all_threads[0].append(worker);worker.start()
            def save():
                release.set();engine.logger.info('session saved')
            with patch.object(engine,'save_session',side_effect=save):
                engine._task_loop();engine._cleanup()
            lines=output.getvalue().splitlines()
            self.assertIn(i18n.XEH_LOOP_FINISHED,lines[-1])
            self.assertEqual(sum(i18n.XEH_LOOP_FINISHED in line for line in lines),1)
            self.assertTrue(any('worker drained' in line for line in lines[:-1]))
            self.assertEqual(engine._exit,XEH_STATE_CLEAN)


class ProxyRuntimeTests(unittest.TestCase):
    def pool(self):
        pool=proxy.Pool();pool.add_proxy('socks5h://127.0.0.1:1080');return pool

    def test_wrapped_target_read_timeout_does_not_disable_proxy(self):
        pool=self.pool();error=ConnectionError(MaxRetryError(None,'https://example.test/',ReadTimeoutError(None,'/','read timeout')))
        session=Mock();session.request.side_effect=error
        request,_=pool.proxied_request(session)
        for unused in range(8):
            with self.assertRaises(ConnectionError):request('GET','https://example.test/')
        self.assertTrue(pool.has_available_proxies())
        self.assertEqual(pool.proxies['socks5h://127.0.0.1:1080'][2],0)

    def test_direct_read_timeout_also_keeps_proxy(self):
        pool=self.pool();session=Mock();session.request.side_effect=ReadTimeout('target stalled')
        request,_=pool.proxied_request(session)
        with self.assertRaises(ReadTimeout):request('GET','https://example.test/')
        self.assertTrue(pool.has_available_proxies())

    def test_real_proxy_errors_disable_then_expire(self):
        pool=self.pool();session=Mock();session.request.side_effect=ProxyError('connection refused')
        request,_=pool.proxied_request(session)
        with patch.object(proxy.time,'time',return_value=100):
            for unused in range(5):
                with self.assertRaises(ProxyError):request('GET','https://example.test/')
            self.assertFalse(pool.has_available_proxies())
            with self.assertRaises(proxy.PoolException):pool.proxied_request(session)
        with patch.object(proxy.time,'time',return_value=131):
            self.assertTrue(pool.has_available_proxies())

    def test_success_resets_consecutive_proxy_failure_count(self):
        pool=self.pool();session=Mock();session.request.side_effect=[ProxyError('refused')]*4+[object()]+[ProxyError('refused')]*4
        request,_=pool.proxied_request(session)
        for unused in range(4):
            with self.assertRaises(ProxyError):request('GET','https://example.test/')
        request('GET','https://example.test/')
        for unused in range(4):
            with self.assertRaises(ProxyError):request('GET','https://example.test/')
        self.assertTrue(pool.has_available_proxies())

    def test_explicit_ban_is_not_overridden_by_cooldown(self):
        pool=self.pool();address='socks5h://127.0.0.1:1080'
        with patch.object(proxy.time,'time',return_value=100):pool.not_good(address)(expire=120)
        with patch.object(proxy.time,'time',return_value=131):self.assertFalse(pool.has_available_proxies())
        with patch.object(proxy.time,'time',return_value=221):self.assertTrue(pool.has_available_proxies())

    def test_multiple_expired_entries_refresh_without_mutation_error(self):
        pool=self.pool();pool.add_proxy('http://127.0.0.1:8888')
        pool.disabled={address:1 for address in pool.proxies}
        self.assertTrue(pool.has_available_proxies());self.assertFalse(pool.disabled)


class MetadataFailureTests(unittest.TestCase):
    def test_proxy_exhaustion_is_reported_without_traceback(self):
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_FAILED
        with patch.object(xeHentai,'load_session',return_value=None),patch('sys.stdout',io.StringIO()) as output:
            engine=xeHentai()
            code,guid=engine.add_task('https://e-hentai.org/g/123/abcdef1234/')
            request=Mock();request.request.side_effect=proxy.PoolException('No proxies currently available')
            with patch.object(engine,'_get_httpreq',return_value=request):engine._do_task(guid)
            self.assertEqual(engine._all_tasks[guid].state,TASK_STATE_FAILED)
            self.assertIn('Proxy unavailable',output.getvalue())
            self.assertNotIn('Traceback',output.getvalue())


class WorkerTimingTests(unittest.TestCase):
    def test_keepalive_between_retries_and_cancel_before_next_request(self):
        worker=HttpWorker('scan',Queue(),None,None,None,logger=logging.getLogger('test'),retry=3)
        worker._keepalive=Mock(side_effect=[False,True])
        worker.session.request=Mock(side_effect=ReadTimeout('timeout'))
        with patch('xeHentai.worker.time.sleep',return_value=None):
            result=worker.request('GET','https://example.test/',Mock(),Mock(),Mock())
        self.assertIsNone(result);self.assertEqual(worker.session.request.call_count,1)
        self.assertEqual(worker._keepalive.call_count,2)

    def test_cancelled_metadata_request_does_no_http(self):
        request=HttpReq();request._exit=lambda unused:True;request.session.request=Mock()
        self.assertIsNone(request.request('GET','https://example.test/',Mock(),Mock(),Mock()))
        request.session.request.assert_not_called()

    def test_stale_speed_is_zero(self):
        speed=speed_checker();speed.current_tm=100;speed.speed_buffer=[100,200]
        with patch('xeHentai.worker.time.time',return_value=101):self.assertEqual(speed.calc(),150)
        with patch('xeHentai.worker.time.time',return_value=103):self.assertEqual(speed.calc(),0)

    def test_zombie_threshold_allows_adapter_retry_time(self):
        worker=HttpWorker('scan',Queue(),None,None,None,timeout=10,retry=3)
        self.assertGreaterEqual(worker.zombie_threshold,80)


if __name__=='__main__':unittest.main()
