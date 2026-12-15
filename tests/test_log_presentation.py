import io
import logging
from pathlib import Path
from queue import Queue
import tempfile
from threading import Event,Thread,Timer
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from PIL import Image
from requests.exceptions import ReadTimeout
from xeHentai import config,integrity
from xeHentai.core import xeHentai
from xeHentai.const import *
from xeHentai.task import Task
from xeHentai.util.logger import Logger
from xeHentai.worker import HttpReq


class LogPresentationTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()

    def test_compact_console_retains_all_details_in_both_files(self):
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();primary=self.root/'run.log';mirror=self.root/'script.log'
            logger.set_logfile(primary);logger.set_mirror(mirror)
            try:
                logger.detail('performance detail');logger.debug_detail('page saved')
                logger.info('gallery result')
                self.assertNotIn('performance detail',console.getvalue());self.assertNotIn('page saved',console.getvalue())
                text=primary.read_text(encoding='utf-8')
                self.assertIn('performance detail',text);self.assertIn('page saved',text)
                self.assertIn('gallery result',console.getvalue());self.assertEqual(primary.read_bytes(),mirror.read_bytes())
                logger.set_console_details(True);logger.detail('detail enabled');logger.debug_detail('page enabled')
                self.assertIn('detail enabled',console.getvalue());self.assertIn('page enabled',console.getvalue())
            finally:logger.cleanup()

    def test_compact_warning_keeps_original_url_and_exception_in_file(self):
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();path=self.root/'run.log';logger.set_logfile(path)
            try:
                logger.compact_warning('GET https://example.test/very-long-url: SSL details',console_message='connection interrupted')
                self.assertIn('WARN -',console.getvalue());self.assertIn('connection interrupted',console.getvalue())
                self.assertNotIn('very-long-url',console.getvalue());self.assertIn('very-long-url',path.read_text())
            finally:logger.cleanup()

    def test_scoped_events_keep_gallery_context_and_literal_percent(self):
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();task=SimpleNamespace(gid='147',guid='test');scoped=logger.bind_task(task)
            scoped.warning('100% complete');scoped.error('page %d failed',3)
            text=console.getvalue();self.assertEqual(text.count('[GID:147]'),2)
            self.assertIn('100% complete',text);self.assertIn('page 3 failed',text)

    def test_stage_headers_are_deduplicated_and_scoped(self):
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();task=Task('https://e-hentai.org/g/123/abcdef1234/',{},logger)
            task.logger=logger.bind_task(task)
            task.log_stage('local','local');task.log_stage('local','local');task.log_stage('final','final')
            text=console.getvalue();self.assertEqual(text.count('[阶段：local]'),1)
            self.assertEqual(text.count('[阶段：final]'),1);self.assertEqual(text.count('[GID:123]'),2)

    def test_replay_preserves_old_timestamps_uses_warn_error_colors_and_omits_info(self):
        path=self.root/'history.log';source='INFO - [2000-01-01 01:00:00] info\nWARN - [2000-01-01 01:00:01] warning\nERROR - [2000-01-01 01:00:02] error\n  exception body\n';path.write_text(source)
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();events=[]
            with patch.object(logger,'_Logger__set_warning_color',side_effect=lambda:events.append('yellow')),patch.object(logger,'_Logger__set_error_color',side_effect=lambda:events.append('red')):
                logger.replay_diagnostics(path)
            text=console.getvalue();self.assertNotIn('] info',text)
            self.assertIn('[历史] WARN - [2000-01-01 01:00:01]',text);self.assertIn('非当前事件',text)
            self.assertEqual(events,['yellow','red','red']);self.assertEqual(path.read_text(),source)

    def test_replay_original_cli_never_initializes_downloader_or_network(self):
        from xeHentai.cli import start
        path=self.root/'history.log';path.write_text('ERROR - [2000-01-01 00:00:00] old failure\n')
        with patch('sys.argv',['xeH','--replay-log',str(path),'--cookie-file',str(self.root/'missing-cookie'),'--urls-file',str(self.root/'missing-urls')]),patch('sys.stdout',io.StringIO()),patch('xeHentai.cli.xeHentai') as engine,patch('requests.sessions.Session.request',side_effect=AssertionError('network')):
            start();engine.assert_not_called()

    def test_page_numbers_preserve_order_across_formats_and_out_of_order_arrival(self):
        out=self.root/'images';out.mkdir();names={}
        for page,fmt in ((147,'PNG'),(2,'WEBP'),(10,'JPEG'),(1,'PNG')):
            source=self.root/(str(page)+'.bin');Image.new('RGB',(10,10),(page,0,0)).save(source,format=fmt)
            item=integrity.store_image(source,out,page,target='original');names[page]=item['file']
            self.assertTrue(item['file'].startswith('%06d.'%page))
            self.assertEqual((out/item['file']).read_bytes(),source.read_bytes())
        ordered=sorted(names,key=lambda page:names[page]);self.assertEqual(ordered,[1,2,10,147])

    def test_ordered_gallery_header_waits_for_previous_workers_without_changing_native_default(self):
        self.assertFalse(config.sequential_galleries)
        for sequential in (True,False):
            with self.subTest(sequential=sequential),patch.object(xeHentai,'load_session',return_value=None),patch('sys.stdout',io.StringIO()) as console:
                engine=xeHentai();engine.cfg.update(sequential_galleries=sequential,batch_progress=True)
                _,first=engine.add_task('https://e-hentai.org/g/1/abcdef1234/');_,second=engine.add_task('https://e-hentai.org/g/2/abcdef1234/')
                release=Event();timer=Timer(.08,release.set);timer.start()
                def work(guid):
                    task=engine._all_tasks[guid]
                    if guid==first:
                        task.state=TASK_STATE_DOWNLOAD
                        def finish():
                            release.wait();task.logger.warning('earlier worker finished');task.state=TASK_STATE_FINISHED
                        thread=Thread(target=finish);engine._all_threads[TASK_STATE_DOWNLOAD].append(thread);thread.start()
                    else:task.state=TASK_STATE_FINISHED;engine._exit=XEH_STATE_SOFT_EXIT
                with patch.object(engine,'_do_task',side_effect=work),patch.object(engine,'save_session'):
                    engine._task_loop()
                timer.join();text=console.getvalue()
                a=text.index('earlier worker finished');b=text.index('[DOWNLOAD 2/2]')
                self.assertEqual(a<b,sequential)

    def test_download_retry_is_warn_with_page_and_gallery_not_debug(self):
        with patch.object(xeHentai,'load_session',return_value=None),patch('sys.stdout',io.StringIO()) as console:
            engine=xeHentai();_,guid=engine.add_task('https://e-hentai.org/g/123/abcdef1234/')
            task=engine._all_tasks[guid];task.state=TASK_STATE_DOWNLOAD;task.config['download_thread_cnt']=1
            task.meta=dict(title='fixture',total=200,finished=0);task.get_imgfid=Mock(return_value=147);task.put_page_queue_retry=Mock()
            worker=Mock();monitor=Mock()
            with patch.object(engine,'_get_httpreq',return_value=SimpleNamespace()),patch('xeHentai.core.Monitor',return_value=monitor),patch.object(engine,'_get_httpworker',return_value=worker) as factory:
                engine._do_task(guid);failure=factory.call_args.args[4]
                failure((ERR_IMAGE_BROKEN,'page','image'))
            text=console.getvalue();self.assertIn('WARN -',text);self.assertIn('[GID:123]',text);self.assertIn('#147',text)
            self.assertNotIn('DEBG -',text);task.put_page_queue_retry.assert_called_once_with('image')

    def test_low_level_retry_console_is_compact_and_file_preserves_exception(self):
        with patch('sys.stdout',io.StringIO()) as console:
            logger=Logger();path=self.root/'run.log';logger.set_logfile(path)
            request=HttpReq(logger=logger,retry=1)
            try:
                with patch.object(request.session,'request',side_effect=ReadTimeout('full connection details')),patch('xeHentai.worker.time.sleep'):
                    request.request('GET','https://example.test/long-address',lambda r,s,f:None,None,None)
                self.assertIn('ReadTimeout',console.getvalue());self.assertNotIn('long-address',console.getvalue())
                self.assertIn('long-address',path.read_text());self.assertIn('full connection details',path.read_text())
            finally:logger.cleanup()


if __name__=='__main__':unittest.main()
