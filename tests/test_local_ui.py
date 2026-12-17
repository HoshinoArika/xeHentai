"""Exercise the real loopback server without a live gallery or user profile."""
from http.client import HTTPConnection
import json
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from xeHentai.rpc import RPCServer


class LocalUiTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.ready = Event()
        self.stop = Event()
        self.log.info.side_effect = lambda *_: self.ready.set()
        self.engine = SimpleNamespace(logger=self.log, verstr='local',
                                      _all_tasks={}, add_task=Mock(return_value=(0,'job')))
        self.rpc = RPCServer(self.engine, ('127.0.0.1',0), secret='test+secret',
                             logger=self.log, open_browser=False, exit_check=lambda _:self.stop.is_set())
        self.rpc.start()
        self.assertTrue(self.ready.wait(5))
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.stop.set()
        self.rpc.join(3)
        self.assertFalse(self.rpc.is_alive())
        self.assertEqual(self.rpc.server.fileno(), -1)

    def request(self, method, path, data=None):
        conn = HTTPConnection(*self.rpc.server.server_address, timeout=3)
        try:
            conn.request(method, path, data)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_ui_only_uses_local_assets_and_never_logs_token(self):
        with patch('requests.sessions.Session.request', side_effect=AssertionError('external HTTP')):
            code, body = self.request('GET','/ui/')
            self.assertEqual(code,200)
            self.assertIn(b'/ui/app.js',body)
            self.assertNotIn(b'test+secret',body)
            code, js = self.request('GET','/ui/app.js')
            self.assertEqual(code,200)
            self.assertIn(b'/jsonrpc',js)
            self.assertNotIn(b'https://',body+js)
            self.assertEqual(self.request('GET','/static/old.js')[0],404)
            self.assertNotIn('test+secret', str(self.log.mock_calls))
            self.assertIn(str(self.rpc.server.server_port), str(self.log.mock_calls))

    def test_tasks_and_token(self):
        def call(command, args):
            payload = json.dumps(dict(jsonrpc='2.0',id=0,method='xeH.'+command,params=[args,{}]))
            status, body = self.request('POST','/jsonrpc',payload)
            return status, json.loads(body)
        self.assertEqual(call('getInfo',[])[0],403)
        self.assertEqual(call('getInfo',['token:testsecret'])[0],403)
        auth = ['token:test+secret']
        self.assertEqual(call('getInfo',auth)[1]['result']['version'],'local')
        task = SimpleNamespace(guid='job', state=10, meta={'title':'<test>','total':2,'finished':1},
                               config={'cookie':'private'},gid=15)
        self.engine._all_tasks['job'] = task
        status, result = call('taskSummary',auth)
        self.assertEqual((status,result['id']),(200,0))
        self.assertEqual(result['result'][0]['title'],'<test>')
        self.assertNotIn('private',str(result))
        self.assertEqual(call('addTask',auth+['example'])[1]['result'],'job')
        self.engine.add_task.assert_called_once_with('example')
        self.assertEqual(self.request('POST','/jsonrpc',b'{')[0],400)

    def test_browser_gets_plain_loopback_address(self):
        opened = Event()
        server = RPCServer(self.engine, ('127.0.0.1', 0), secret='do-not-embed',
                           logger=self.log, open_browser=True, exit_check=lambda _: True)
        with patch('webbrowser.open', side_effect=lambda _:opened.set()) as launch:
            server.start()
            server.join(3)
            self.assertTrue(opened.is_set())
            self.addCleanup(server.server.server_close)
            launch.assert_called_once_with('http://127.0.0.1:%d/ui/' % server.server.server_port)

    def test_site_session_uses_system_resolution_and_no_adapter_retries(self):
        from xeHentai.worker import HttpReq
        with HttpReq().session as session:
            for url in ('https://e-hentai.org/', 'https://exhentai.org/'):
                self.assertIs(session.get_adapter(url), session.adapters['https://'])
                self.assertEqual(session.get_adapter(url).max_retries.total, 0)

    def test_compatible_routes_still_require_token(self):
        body = json.dumps(dict(jsonrpc='2.0',id=1,method='xeH.getInfo',params=[[],{}]))
        for path in ('/jsonrpc/', '/jsonrpc?client=test', '/jsonrpc/?client=test'):
            self.assertEqual(self.request('POST',path,body)[0],403)
            self.assertEqual(self.request('POST',path,body.replace('[]','["token:test+secret"]'))[0],200)
        self.assertEqual(self.request('POST','/jsonrpc/other',body)[0],404)
        self.assertEqual(self.request('GET','/ui/app.js?v=2')[0],200)

    def test_idle_client_cannot_block_shutdown(self):
        import socket
        connected = Event()
        server = self.rpc.server
        handler = server.finish_request
        def accept(*args):
            connected.set()
            return handler(*args)
        with patch.object(server,'finish_request',side_effect=accept):
            with socket.create_connection(server.server_address,timeout=3):
                self.assertTrue(connected.wait(2))
                self.stop.set()
                self.rpc.join(2)
                self.assertFalse(self.rpc.is_alive())

    def test_rpc_page_range_folder_thumbnail_and_zip(self):
        import io
        from pathlib import Path
        import tempfile
        import zipfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/'fixture'
            folder.mkdir()
            names = {i:'42_%06d_fixture.png' % i for i in range(1,4)}
            task = SimpleNamespace(guid='job',meta={'total':3},renamed_map=names,
                                   config={'make_archive':False},get_fpath=lambda:str(folder))
            self.engine._all_tasks['job'] = task
            for fid, name in names.items():
                Image.new('RGB',(16,8),(fid*32,50,100)).save(folder/name)
            payload = json.dumps(dict(jsonrpc='2.0',id=1,method='xeH.getImage',
                                      params=[['token:test+secret','job','1,3'],{}]))
            code, body = self.request('POST','/jsonrpc',payload)
            self.assertEqual(code,200)
            links = json.loads(body)['result']
            self.assertEqual(len(links),3)
            for fid, link in enumerate(links,1):
                self.assertEqual(self.request('GET',link),(200,(folder/names[fid]).read_bytes()))
            code, thumb = self.request('GET',links[1]+'?w=8')
            self.assertEqual(code,200)
            with Image.open(io.BytesIO(thumb)) as img:
                self.assertEqual(img.size,(8,4))
            name = names[2]
            data = (folder/name).read_bytes()
            with zipfile.ZipFile(folder.with_suffix('.zip'),'w') as z:
                z.writestr(name,data)
            (folder/name).unlink()
            self.assertEqual(self.request('GET',links[1])[0],404)
            task.config['make_archive'] = True
            self.assertEqual(self.request('GET',links[1]),(200,data))
