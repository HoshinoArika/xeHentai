import io
from unittest.mock import Mock,patch
import unittest

from xeHentai.core import xeHentai
from xeHentai.task import Task
from xeHentai.util.logger import Logger
from xeHentai.const import ERR_GALLERY_REMOVED,TASK_STATE_FAILED,TASK_STATE_WAITING


class TaskErrorURLTests(unittest.TestCase):
    EX='https://exhentai.org/g/9000051/abcdef1234/'
    EH='https://e-hentai.org/g/9000051/abcdef1234/'

    def engine(self):
        with patch.object(xeHentai,'load_session',return_value=None):return xeHentai()

    def test_multiline_exception_has_url_on_first_error_line(self):
        with patch('sys.stdout',io.StringIO()) as output:
            task=Task(self.EX,{},Logger());task.log_error('Traceback: simulated\nsecond line')
            self.assertIn(self.EX,output.getvalue().splitlines()[0])
            self.assertIn(task.guid,output.getvalue().splitlines()[0])

    def test_exhentai_404_does_not_suggest_switching_to_exhentai(self):
        with patch('sys.stdout',io.StringIO()) as output:
            task=Task(self.EX,{},Logger());task.set_fail(ERR_GALLERY_REMOVED);task.log_error()
            self.assertIn('404',output.getvalue());self.assertIn(self.EX,output.getvalue())
            self.assertNotIn('大概里站能看到',output.getvalue())
            from xeHentai.i18n import i18n
            self.assertIn(i18n.EXH_GALLERY_UNAVAILABLE,output.getvalue())

    def test_invalid_input_error_keeps_input_url(self):
        with patch('sys.stdout',io.StringIO()) as output:
            engine=self.engine();code,guid=engine.add_task('invalid-gallery-url')
            self.assertNotEqual(code,0);self.assertIn('URL: invalid-gallery-url',output.getvalue())

    def test_authenticated_exhentai_url_is_queued_without_public_site_rewrite(self):
        engine=self.engine();engine.has_login=True
        code,guid=engine.add_task(self.EX)
        self.assertEqual(code,0);self.assertEqual(engine._all_tasks[guid].url,self.EX)
        self.assertEqual(engine._all_tasks[guid].base_url(),'https://exhentai.org')

    def test_unauthenticated_exhentai_error_also_shows_url(self):
        with patch('sys.stdout',io.StringIO()) as output:
            engine=self.engine();code,guid=engine.add_task(self.EX)
            self.assertNotEqual(code,0);self.assertIn(self.EX,output.getvalue())

    @staticmethod
    def removed(method,url,filter_,success,failure):failure(ERR_GALLERY_REMOVED)

    def test_public_404_still_migrates_to_private_site(self):
        with patch('sys.stdout',io.StringIO()) as output:
            engine=self.engine();engine.has_login=True;code,guid=engine.add_task(self.EH)
            request=Mock();request.request.side_effect=self.removed
            with patch.object(engine,'_get_httpreq',return_value=request):engine._do_task(guid)
            task=engine._all_tasks[guid]
            self.assertEqual(task.url,self.EX);self.assertEqual(task.state,TASK_STATE_WAITING)
            self.assertEqual(task.failcode,0);self.assertIn(self.EX,output.getvalue())

    def test_private_404_fails_once_with_actual_private_url(self):
        with patch('sys.stdout',io.StringIO()) as output:
            engine=self.engine();engine.has_login=True;code,guid=engine.add_task(self.EX)
            request=Mock();request.request.side_effect=self.removed
            with patch.object(engine,'_get_httpreq',return_value=request):engine._do_task(guid)
            self.assertEqual(engine._all_tasks[guid].state,TASK_STATE_FAILED)
            request.request.assert_called_once()
            self.assertIn('404',output.getvalue());self.assertIn('URL: '+self.EX,output.getvalue())


if __name__=='__main__':unittest.main()
