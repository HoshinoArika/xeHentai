"""Offline regression for a batch receiving near-identical small HTTP 200 pages."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from xeHentai import configuration, filters
from xeHentai.site_gate import SiteGate, SiteStopped
from xeHentai.worker import HttpReq
from tests.test_quality_versions import response

HTML = ('<h1 id="gn">fixture</h1><td>Length:</td><td class="gdt2">1 pages</td>'
        'Showing 1 - 1 of 1 images')
BAD = 'opaque ipb_pass_hash=private_value '


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.opts = dict(configuration.defaults(), runtime_enabled=True, runtime_dir=tmp.name,
                         run_directory=str(self.path/'run'), quality_request_interval=.5,
                         site_limit_default_wait_seconds=10, site_limit_extra_wait_seconds=0)
        self.now = 10000
        self.gate = SiteGate(self.opts, lambda:self.now, self.sleep)
        self.calls = []

    def sleep(self, seconds):
        self.now += seconds

    def request(self):
        req = HttpReq(logger=Mock(), retry=1)
        req.site_gate = self.gate
        self.addCleanup(req.session.close)
        return req

    def batch(self, recover):
        req = self.request()
        completed = []
        def send(method, url, **kwargs):
            gid = int(url.split('/')[4])
            self.calls.append((gid, self.now))
            n = len(self.calls)
            bad = gid >= 34 and (not recover or n <= 36)
            r = response(body=BAD.ljust(242+n%2,'x') if bad else HTML)
            r.url = url
            return r
        with patch.object(req.session,'request',side_effect=send):
            for gid in range(1,142):
                try:
                    req.request('GET', 'https://exhentai.org/g/%d/abcdef1234/'%gid,
                                filters.flt_metadata,lambda m:completed.append(gid),self.fail)
                except SiteStopped:
                    break
                except ValueError:
                    continue  # old task loop proceeds to the next gallery
        return completed

    def test_short_site_expiry_without_old_intro(self):
        from xeHentai.site_gate import _limit_info
        body='<html><body>Temporary restriction.<br>The ban expires in 2 minutes and 3 seconds.</body></html>'
        r=response(body=body)
        self.assertEqual(_limit_info(r,self.now,10)[0],123)
        r.url='https://example.invalid/'
        self.assertIsNone(_limit_info(r,self.now,10)[0])
        self.assertIsNone(_limit_info(response(body=HTML+body),self.now,10)[0])

    def test_public_ip_notice_and_expiry_variants(self):
        from xeHentai.site_gate import cooldown
        prefix = 'Your IP address has been temporarily banned for excessive pageloads.'
        for code, body, expected in [
                (200, prefix+' The ban expires in 1 days', 86400),
                (403, prefix+' Last check 9 hours ago. The ban expires in 2 hours and 34 minutes. Retry policy 8 days.', 9240),
                (200, '<html><body>Your IP<br>address has been temporarily <b>banned</b>. '
                      'The ban expires in&nbsp;1 minute and 3 seconds.</body></html>', 63),
                (429, prefix+' The ban expires in 2 minutes', 120),
                (503, prefix+' The ban expires in 1 day, 2 hours, 3 minutes and 4 seconds.', 93784),
                (200, prefix+' The ban expires in unknown. Other policy 60 minutes.', 10),
                (200, 'Viewing quota exceeded. Check in 4 minutes.', None),
                (200, 'The ban expires in 1 hour', None),
                (200, BAD.ljust(242,'x'), None),
                (200, HTML+'<p>'+prefix+' The ban expires in 5 minutes.</p>', None)]:
            with self.subTest(code=code, body=body):
                self.assertEqual(cooldown(response(code,body),self.now,10), expected)
        for retry, expected in [('20',60),('90',90)]:
            r = response(429,prefix+' The ban expires in 1 minute',retry)
            self.assertEqual(cooldown(r,self.now,10),expected)
        image = response(body=prefix)
        image.headers['Content-Type'] = 'image/webp'
        self.assertIsNone(cooldown(image,self.now,10))

    def test_ban_without_expiry_in_metadata(self):
        from xeHentai.const import ERR_IP_BANNED
        errors = []
        notice = 'Your IP address has been temporarily banned'
        result = filters.flt_metadata(response(body=notice),self.fail,errors.append)
        self.assertEqual(errors,[ERR_IP_BANNED])
        self.assertTrue(result)

    def test_stream_notice_does_not_read_images_or_unbounded_text(self):
        import io
        import requests
        from xeHentai.worker import _buffer_stream_notice
        r = requests.Response()
        r.status_code = 200
        r.headers['Content-Type'] = 'image/jpeg'
        r.raw = io.BytesIO(b'x'*50000)
        _buffer_stream_notice(r)
        self.assertEqual(r.raw.tell(),0)
        r.headers['Content-Type'] = 'text/plain'
        with patch.object(r,'close') as close:
            _buffer_stream_notice(r)
            close.assert_called_once()
            self.assertLessEqual(r.raw.tell(),16384+4096)

    def test_streamed_notice_without_length_retries_same_image(self):
        import io
        import requests
        req = self.request()
        url = 'https://example.invalid/fixture.jpg'
        notice = requests.Response()
        notice.status_code = 200
        notice.headers['Content-Type'] = 'text/plain'
        notice.raw = io.BytesIO(b'Your IP address has been temporarily banned. The ban expires in 3 minutes.')
        image = response(body='fixture')
        image.headers['Content-Type'] = 'image/jpeg'
        def verified(r, *args):
            r._payload_complete = True
            return r.content
        with patch.object(req.session,'request',side_effect=[notice,image]) as get:
            result = req.request('GET',url,verified,None,None,stream_cb=Mock())
        self.assertEqual(result,b'fixture')
        self.assertEqual([c.args[1] for c in get.call_args_list],[url,url])
        self.assertEqual(self.now,10180)
        self.assertEqual(self.gate.stats['site_limit_events'],1)
        self.assertFalse(self.gate.until)

    def test_ip_notice_controls_probe_and_wait_log(self):
        req = self.request()
        req._site_kind = 'image'
        self.opts['site_limit_extra_wait_seconds'] = 30
        r = response(body='Your IP address has been temporarily banned. '+BAD+'The ban expires in 2 minutes.')
        r.headers['Content-Type'] = 'text/plain'
        self.gate.enter(req,True)
        self.assertTrue(self.gate.complete(req,r))
        self.assertEqual(self.gate.until-self.now,150)
        self.assertIn('IP',self.gate.reason)
        self.assertIn('120',self.gate.reason)
        self.assertNotIn('private_value',str(req.logger.mock_calls))
        restored = SiteGate(self.opts,lambda:self.now,self.sleep)
        req._site_kind = 'gallery'
        restored.enter(req,True)
        self.assertEqual(self.now,10150)
        self.assertTrue(restored.complete(req,response(body='Your IP address has been temporarily banned. The ban expires in 7 seconds.')))
        self.assertEqual(restored.until-self.now,37)
        restored.enter(req,True)
        self.assertFalse(restored.complete(req,response(body=HTML)))
        self.assertFalse(restored.until)

    def test_141_stops_before_35(self):
        self.opts['auto_resume_after_site_limit'] = False
        self.assertEqual(self.batch(False),list(range(1,34)))
        self.assertEqual([n for n,_ in self.calls[33:]], [34]*3)
        self.assertTrue(self.gate.until)
        self.assertFalse(any('private_value' in p.read_text('utf8') for p in self.path.rglob('*') if p.is_file()))

    def test_141_resumes_same_request(self):
        self.assertEqual(self.batch(True),list(range(1,142)))
        self.assertEqual(len(self.calls),144)
        self.assertGreaterEqual(self.calls[36][1]-self.calls[35][1],10)
        self.assertEqual(self.gate.attempts,1)
        self.assertFalse(self.gate.until)

    def test_concurrent_cooldown_redirect_and_single_probe(self):
        import time
        opts=dict(self.opts,request_rate_limit_enabled=False,site_limit_default_wait_seconds=1)
        gate=SiteGate(opts)
        requests=[self.request() for _ in range(6)]
        started=threading.Event()
        proceed=threading.Event()
        hits=[]
        def send(method,url,**kw):
            hits.append(time.monotonic())
            if len(hits)==1:
                started.set()
                if not proceed.wait(5):raise AssertionError('probe not released')
            return response(body=HTML)
        for i,req in enumerate(requests):
            req._background=bool(i%2)
            req.site_gate=gate
            req.session.request=send
        t0=time.monotonic()
        gate.complete(requests[0], response(429,retry='1'))
        def run(req):
            accepted=[]
            req.request('GET','https://exhentai.org/g/1/abcdef1234/',filters.flt_metadata,
                        lambda meta:accepted.append(meta['total']),self.fail)
            return accepted[0]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures=[pool.submit(run,r) for r in requests]
            self.assertTrue(started.wait(5))
            time.sleep(.25)
            self.assertEqual(len(hits),1)
            self.assertGreaterEqual(hits[0]-t0,.98)
            proceed.set()
            self.assertEqual([f.result(timeout=6) for f in futures],[1]*6)
        self.assertEqual(gate.attempts,1)
        self.assertFalse(gate.until)

    def test_invalid_probe_does_not_release_waiters(self):
        req=self.request()
        self.opts['site_limit_max_resume_attempts']=2
        self.gate.complete(req,response(429,retry='1'))
        times=[]
        def send(*a,**kw):
            times.append(self.now)
            return response(body=BAD if len(times)==1 else HTML)
        req.session.request=send
        req.request('GET','https://exhentai.org/g/34/abcdef1234/',filters.flt_metadata,lambda m:None,self.fail)
        self.assertGreaterEqual(times[1]-times[0],10)
        self.assertEqual(self.gate.attempts,2)
        self.assertEqual(self.gate.stats['resume_count'],1)

    def test_login_stops_without_retry_and_quota_is_separate(self):
        req=self.request()
        with patch.object(req.session,'request',return_value=response(body='<form id="captcha">')) as get:
            with self.assertRaises(SiteStopped):
                req.request('GET','https://exhentai.org/g/1/abcdef1234/',filters.flt_metadata,None,None)
            self.assertEqual(get.call_count,1)
        self.assertTrue(self.gate.stopped)
        self.assertFalse(self.gate.until)

    def test_legacy_japanese_title_roundtrip_and_conflict(self):
        from xeHentai import manifest
        record=dict(gid='123',total=1,pages={},title='English',japanese_title='日本語')
        result=manifest.unpack(manifest.pack(record))
        self.assertEqual(result['metadata']['title_jpn'],'日本語')
        self.assertEqual(result['title'],'English')
        with self.assertRaises(ValueError):
            manifest.pack(dict(record,metadata={'title_jpn':'別名'}))
        with self.assertRaises(ValueError):
            manifest.pack(dict(record,unknown=1))

    def test_existing_full_quality_range_cancel_and_resume(self):
        self._range_cancel_resume()

    def test_smb_range_cancel_and_resume(self):
        import os
        from xeHentai.integrity import staging_directory
        parent=os.getenv('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('requires isolated SMB parent')
        with staging_directory(Path(parent),prefix='_xeh-range-') as root:
            self._range_cancel_resume(Path(root))

    def test_finished_range_cancel_resume(self):
        self._range_cancel_resume(multi=True)

    def test_smb_finished_range_cancel_resume(self):
        import os
        from xeHentai.integrity import staging_directory
        parent=os.getenv('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('requires isolated SMB parent')
        with staging_directory(Path(parent),prefix='_xeh-multi-range-') as root:
            self._range_cancel_resume(Path(root),multi=True)

    def _range_cancel_resume(self,parent=None,*,multi=False):
        from tests.test_quality import QualityTests
        import io
        fixture=QualityTests()
        self.addCleanup(fixture.doCleanups)
        if parent:fixture.prepare(parent)
        else:fixture.setUp()
        fixture.total=1
        fixture.opts.update(request_rate_limit_enabled=False)
        fixture.seed()
        if multi:
            finished=fixture.root/'_read'
            pending=fixture.root/'_discard'
            finished.mkdir()
            pending.mkdir()
            fixture.opts.update(finished_dir=str(finished),pending_delete_dir=str(pending))
            fixture.folder=fixture.folder.rename(finished/'_Already [42]')
        original=fixture.respond
        raw=fixture.full[1]
        pos=len(raw)//2
        old=(fixture.folder/fixture.pages()['1']['file']).read_bytes()
        class Interrupted(io.BytesIO):
            def read(self,amount=-1):
                if self.tell():raise InterruptedError('cancel')
                return super().read(pos)
        first=True
        requests_seen=[]
        def respond(method,url,**kw):
            r=original(method,url,**kw)
            if '/raw/' in url:
                r.headers['ETag']='"1122334455667788"'
                if first:
                    r.raw=Interrupted(raw)
                else:
                    r.raw=io.BytesIO(raw[pos:])
                    r.status_code=206
                    r.headers.update({'Content-Range':'bytes %d-%d/%d'%(pos,len(raw)-1,len(raw)),
                                      'Content-Length':str(len(raw)-pos)})
            return r
        fixture.respond=respond
        with self.assertRaises(InterruptedError):
            fixture.execute()
        self.assertEqual(old,(fixture.folder/fixture.pages()['1']['file']).read_bytes())
        self.assertTrue(list(fixture.folder.glob('.partials/*.resume')))
        # Run real complete-mode cleanup between two independent transfer
        # attempts. Neither the range bytes nor their validator may change.
        from xeHentai.gallery_cleanup import cleanup_existing
        import logging
        scratch=fixture.folder/'.partials'
        saved={path.name:path.read_bytes() for path in scratch.iterdir()}
        self.assertEqual(saved['quality-000001.part'],raw[:pos])
        self.assertEqual(fixture.opts['legacy_cleanup_policy'],'complete')
        with patch('requests.sessions.Session.request',side_effect=AssertionError('cleanup HTTP')):
            rows=cleanup_existing(fixture.root,fixture.opts,logging.getLogger('range-test'))
        self.assertEqual(rows[0]['cleanup']['removed_files'],0)
        self.assertEqual(saved,{path.name:path.read_bytes() for path in scratch.iterdir()})
        first=False
        # execute() installs its own HTTP guard. Inspect outgoing headers before dispatch.
        from xeHentai.partial import Partial
        prepare=Partial.prepare
        def check(part,headers):
            prepare(part,headers)
            requests_seen.append(headers.get('Range'))
        with patch.object(Partial,'prepare',check):
            result=fixture.execute()
        self.assertEqual(requests_seen,['bytes=%d-'%pos])
        self.assertEqual((fixture.folder/fixture.pages()['1']['file']).read_bytes(),raw)
        self.assertEqual(result['states']['original'],1)
        self.assertFalse(list(fixture.folder.glob('.partials/*.resume')))
        if multi:
            self.assertEqual(Path(fixture.task.get_fpath()),fixture.folder)
            self.assertEqual({p for p in fixture.root.iterdir() if p.is_dir()},{finished,pending})
            moved=fixture.folder.rename(pending/'.done')
            snapshot={p.relative_to(moved):p.read_bytes() for p in moved.rglob('*') if p.is_file()}
            from xeHentai.core import xeHentai
            with patch('requests.sessions.Session.request',side_effect=AssertionError('pending HTTP')):
                engine=xeHentai(fixture.opts)
                self.addCleanup(engine._verification_runtime.close)
                _,guid=engine.add_task('https://exhentai.org/g/42/abcdef1234/')
                self.assertTrue(engine._all_tasks[guid].skipped)
                self.assertTrue(engine.tasks.empty())
                cleanup_existing(fixture.root,fixture.opts,logging.getLogger('pending-test'))
            self.assertEqual(snapshot,{p.relative_to(moved):p.read_bytes() for p in moved.rglob('*') if p.is_file()})
            self.assertEqual({p for p in fixture.root.iterdir() if p.is_dir()},{finished,pending})

    def test_cli_cancel_in_cooldown_then_restart_uses_only_one_metadata_request(self):
        import os
        import subprocess
        import sys
        from PIL import Image
        from xeHentai import integrity
        root=self.path
        project=Path(__file__).resolve().parents[1]
        folder=root/'out'/'fixture'
        folder.mkdir(parents=True)
        image=folder/'000001.jpg'
        Image.new('RGB',(12,12),'blue').save(image)
        info=integrity.inspect_image(image)
        info.update(file=image.name,source_name=image.name,source_quality={'s':'o','e':'endpoint'})
        integrity.atomic_json(folder/integrity.MANIFEST,dict(gid='123',total=1,title='fixture',
                              pages={'1':info},complete=True))
        config=dict(paths=dict(dir=str(root/'out'),runtime_dir=str(root/'runtime')),
                    request_control=dict(site_limit_extra_wait_seconds=0,quality_request_interval=.02),
                    verification=dict(verify_mode='serial',verify_level='full'),
                    advanced=dict(runtime_enabled=True,auto_update='off'))
        profile=root/'settings.py'
        profile.write_text('CONFIG='+repr(config),encoding='utf8')
        guard="""import requests,os,socket,_thread,time,json
from pathlib import Path
from xeHentai.site_gate import SiteGate
def deny(*a,**kw):raise RuntimeError('real HTTP forbidden')
socket.socket.connect=deny
def send(self,method,url,**kw):
    assert '/g/123/' in url, 'no image requests'
    with Path('attempts').open('a') as out:out.write(str(time.time())+chr(10))
    r=requests.Response()
    r.url=url
    r.status_code=429 if os.environ['CANCEL']=='1' else 200
    r._content=HTML.encode()
    if r.status_code==429:r.headers['Retry-After']='4'
    return r
requests.sessions.Session.request=send
original=SiteGate._status
def wait(self,req,now):
    original(self,req,now)
    if os.environ['CANCEL']=='1' and not getattr(self,'cancelled',False):
        self.cancelled=True
        _thread.interrupt_main()
SiteGate._status=wait
BLOCKED=True
""".replace('HTML.encode()',repr(HTML)+'.encode()')
        (root/'sitecustomize.py').write_text(guard,encoding='utf8')
        code="import sitecustomize,runpy,sys;assert sitecustomize.BLOCKED;sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')"
        def run(flag):
            env=dict(os.environ,PYTHONUTF8='1',CANCEL=flag,XEH_CONFIG_FILE=str(profile),
                     PYTHONPATH=str(root)+os.pathsep+str(project))
            return subprocess.run([sys.executable,'-c',code,str(project/'xeH.py'),'--config',str(profile),
                                  '--no-urls-file','https://e-hentai.org/g/123/abcdef1234/'],
                                  env=env,cwd=root,timeout=18,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  text=True,encoding='utf8')
        first=run('1')
        self.assertEqual(first.returncode,130,first.stdout[-1000:])
        self.assertNotIn('Traceback',first.stdout)
        wait=root/'runtime'/'site-wait.json'
        until=json.loads(wait.read_text())['until']
        second=run('0')
        self.assertEqual(second.returncode,0,second.stdout[-1000:])
        hits=(root/'attempts').read_text().splitlines()
        self.assertEqual(len(hits),2)
        self.assertGreaterEqual(float(hits[1]),until-.01)
        self.assertEqual(json.loads(wait.read_text())['until'],0)
        self.assertEqual(integrity.inspect_image(next(folder.glob('*.jpg')))['sha256'],info['sha256'])
