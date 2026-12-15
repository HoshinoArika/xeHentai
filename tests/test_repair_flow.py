"""Offline fault injection. All picture requests use fixture data."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
from tests import test_quality as fixture
from tests.test_quality_versions import response
from xeHentai import configuration, site_gate
from xeHentai.partial import Partial


class Repair(unittest.TestCase):
    def fixture(self, parent=None, total=2):
        f = fixture.QualityTests()
        self.addCleanup(f.doCleanups)
        if parent:
            f.prepare(parent)
        else:
            f.setUp()
        f.opts.update(request_rate_limit_enabled=False, max_upgrade_images_per_run=None)
        f.total=total
        f.seed(range(1,total+1))
        return f

    def orphan(self, f):
        d = f.folder/'.partials'
        d.mkdir()
        raw = d/'quality-000001.part'
        raw.write_bytes(b'x'*786432)
        (d/'foreign.part').write_bytes(b'keep')
        result = f.execute()
        self.assertEqual(result['counts']['upgraded'],2)
        self.assertEqual((d/'foreign.part').read_bytes(),b'keep')
        self.assertFalse(raw.exists())
        self.assertFalse(list(d.glob('quality-*')))
        for n in (1,2):
            self.assertEqual((f.folder/f.pages()[str(n)]['file']).read_bytes(),f.full[n])

    def test_orphan(self):
        self.orphan(self.fixture())

    @unittest.skipUnless(os.getenv('XEH_TEST_SMB_PARENT'),'requires isolated SMB parent')
    def test_smb_orphan(self):
        from xeHentai.integrity import staging_directory
        with staging_directory(Path(os.environ['XEH_TEST_SMB_PARENT']),prefix='xeh-repair-') as root:
            self.orphan(self.fixture(Path(root)))

    def test_complete_with_source_hash(self):
        f = self.fixture()
        f.mode[1]='hash'
        d = f.folder/'.partials'
        d.mkdir()
        (d/'quality-000001.part').write_bytes(f.full[1])
        f.execute()
        self.assertFalse(any('images.example.test' in u and u.endswith('/1') for u in f.calls))
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),f.full[1])

    def test_foreign_marker_isolated(self):
        f = self.fixture()
        d = f.folder/'.partials'
        d.mkdir()
        raw = d/'quality-000001.part'
        raw.write_bytes(b'foreign')
        raw.with_suffix('.resume').write_text('{"version":1,"identity":["99",1]}')
        result=f.execute()
        self.assertIn('1',result['issues'])
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertEqual(raw.read_bytes(),b'foreign')
        self.assertFalse(any('/raw/1' in u for u in f.calls))

    def test_gallery_retries_only_failed(self):
        f=self.fixture()
        original=f.respond
        bad=[]
        def send(method,url,**kw):
            if '/raw/1' in url:
                bad.append(url)
                if len(bad)==1:
                    raise requests.exceptions.SSLError()
            return original(method,url,**kw)
        f.respond=send
        result=f.execute()
        self.assertEqual(len(bad),2)
        self.assertEqual(result['counts']['upgraded'],2)
        self.assertEqual(result['issues'],{})
        self.assertEqual(sum('/raw/2' in u for u in f.calls),1)

    def test_batch_only_repairs_outstanding_pages(self):
        f=self.fixture()
        from xeHentai.cli import _run_tasks
        from types import SimpleNamespace
        f.opts.update(urls=['https://exhentai.org/g/42/abcdef1234/'],manifest_auto_compact=False,
                      background_precheck_enabled=False,run_directory=str(f.root/'run'))
        (f.root/'run').mkdir()
        calls=[]
        def send(method,url,**kw):
            if '/raw/' in url:
                calls.append(url[-1])
                if url.endswith('/1') and calls.count('1')<3:
                    raise requests.exceptions.ReadTimeout('private')
            return f.respond(method,url,**kw)
        with patch.object(requests.sessions.Session,'request',side_effect=send), self.assertRaises(SystemExit) as end:
            engine=fixture.xeHentai(f.opts)
            engine.has_login=True
            _run_tasks(engine,SimpleNamespace(**f.opts))
        self.assertEqual(end.exception.code,0)
        self.assertEqual(calls.count('1'),3)
        self.assertEqual(calls.count('2'),1)
        self.assertEqual(calls[-1],'1')
        row=json.loads((f.root/'run'/'check_report.json').read_text('utf8'))[0]
        self.assertEqual(row['status'],'passed')
        self.assertEqual(row['quality']['counts']['batch_rescues'],1)
        self.assertEqual(row['quality']['counts']['upgraded'],2)

    def test_interrupted_checkpoint_with_uncommitted_tail(self):
        f=self.fixture()
        from xeHentai.quality_policy import Page
        page=Page('preview','file.png',full='endpoint',dimensions=(64,64))
        def open_partial():
            return Partial(f.folder,42,1,page,'endpoint',f.opts,lambda:None,Mock())
        part=open_partial()
        part.total=2048
        part.tag='"0123456789"'
        with part.raw.open('xb') as stream:
            part.begin(stream)
            stream.write(b'a'*512)
            part.hash.update(b'a'*512)
            part.checkpoint(stream,True)
            stream.write(b'b'*256)
        fresh=open_partial()
        self.assertEqual(fresh.offset,512)
        with fresh.raw.open('r+b') as stream:
            fresh.begin(stream)
            self.assertEqual(stream.tell(),512)
        self.assertEqual(fresh.raw.read_bytes(),b'a'*512)
        fresh.raw.write_bytes(b'c'*512)
        broken=open_partial()
        self.assertEqual(broken.offset,0)
        self.assertFalse(broken.raw.exists())

    def test_orphan_recovery_disabled(self):
        f=self.fixture()
        f.opts['recover_existing_partials']=False
        d=f.folder/'.partials'
        d.mkdir()
        raw=d/'quality-000001.part'
        raw.write_bytes(b'manual')
        result=f.execute()
        self.assertIn('1',result['issues'])
        self.assertEqual(raw.read_bytes(),b'manual')
        self.assertEqual(result['counts']['upgraded'],1)

    def test_unrecognized_response_privacy_and_restart(self):
        from xeHentai.worker import HttpReq
        with tempfile.TemporaryDirectory() as tmp:
            opts=dict(configuration.defaults(),runtime_enabled=True,runtime_dir=tmp,run_directory=tmp,
                      site_anomaly_threshold=1,request_rate_limit_enabled=False,
                      diagnostic_sanitized_response_text=True)
            now=[10000]
            def gate():
                return site_gate.SiteGate(opts,lambda:now[0],lambda s:now.__setitem__(0,now[0]+s))
            g=gate()
            req=HttpReq(logger=Mock())
            self.addCleanup(req.session.close)
            req._site_kind='page'
            req._page=3
            req._gid='42'
            g.enter(req,True)
            r=response(body='gateway IP 192.0.2.2 cookie=private https://example.invalid/token')
            r._real_url=r.url
            g.complete(req,r)
            now[0]+=12
            g=gate()
            g.enter(req,True)
            self.assertEqual(now[0],10030)
            g.complete(req,r)
            self.assertEqual(g.until,10090)
            lines=(Path(tmp)/'diagnostic.log').read_text('utf8')
            self.assertNotRegex(lines,'private|192[.]0|example[.]invalid')
            row=json.loads(lines.splitlines()[0])
            self.assertEqual((row['gid'],row['page'],row['summary']),('42',3,'gateway'))

    def test_abrupt_worker_exit_reuses_valid_prefix(self):
        import subprocess
        import sys
        from xeHentai.quality_policy import Page
        program="""
import os,sys
from pathlib import Path
from unittest.mock import Mock
from xeHentai.partial import Partial
from xeHentai import configuration
from xeHentai.quality_policy import Page
p=Partial(Path(sys.argv[1]),42,674,Page('preview','file.png',full='endpoint'),'endpoint',
          configuration.defaults(),lambda:None,Mock())
p.total=2097152
p.tag='"1122334455667788"'
with p.raw.open('xb') as out:
    p.begin(out)
    block=b'x'*786432
    out.write(block)
    p.hash.update(block)
    p.checkpoint(out,True)
    out.write(b'y'*4096)
    out.flush()
    os._exit(77)
"""
        with tempfile.TemporaryDirectory() as root:
            env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            run=subprocess.run([sys.executable,'-B','-c',program,root],env=env,timeout=15)
            self.assertEqual(run.returncode,77)
            part=Partial(Path(root),42,674,Page('preview','file.png',full='endpoint'),'endpoint',
                         configuration.defaults(),lambda:None,Mock())
            self.assertEqual(part.offset,786432)
            headers={}
            part.prepare(headers)
            self.assertEqual(headers['Range'],'bytes=786432-')

    def test_complete_cancel_before_commit(self):
        from xeHentai.quality import Pipeline
        f=self.fixture(total=1)
        with patch.object(Pipeline,'accept',side_effect=InterruptedError()),self.assertRaises(InterruptedError):
            f.execute()
        self.assertTrue((f.folder/'.partials'/'quality-000001.resume').exists())
        result=f.execute()
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertFalse(any('/raw/' in url or '/fullimg' in url for url in f.calls))
        self.assertFalse(list(f.folder.glob('.partials/quality-*')))

    def test_no_duplicate_writes_after_storage_failure(self):
        from xeHentai.quality import Pipeline
        f=self.fixture()
        with patch.object(Pipeline,'transfer',side_effect=OSError(28,'fixture')),self.assertRaises(OSError):
            f.execute()
        self.assertFalse(any('/raw/' in u for u in f.calls))
        self.assertEqual(f.pages()['1']['size'],[32,32])

    def test_zero_length_and_damaged_sidecar(self):
        f=self.fixture()
        d=f.folder/'.partials'
        d.mkdir()
        (d/'quality-000001.part').touch()
        (d/'quality-000002.part').write_bytes(b'preserve')
        (d/'quality-000002.resume').write_text('{')
        result=f.execute()
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertIn('2',result['issues'])
        self.assertEqual((d/'quality-000002.part').read_bytes(),b'preserve')

    def test_disabled_rescue_respects_single_attempt(self):
        f=self.fixture()
        f.opts.update(retry_failed_pages_after_gallery=False,retry_failed_pages_after_batch=False)
        calls=[]
        real=f.respond
        def send(method,url,**kw):
            if '/raw/1' in url:
                calls.append(1)
                raise requests.exceptions.SSLError()
            return real(method,url,**kw)
        f.respond=send
        self.assertIn('1',f.execute()['issues'])
        self.assertEqual(calls,[1])

    def test_retry_metadata_after_timeout(self):
        f=self.fixture()
        original=f.respond
        hits=[]
        def send(method,url,**kw):
            if '/s/' in url and url.endswith('-1'):
                hits.append(1)
                if len(hits)==1:
                    raise requests.exceptions.ReadTimeout()
            return original(method,url,**kw)
        f.respond=send
        result=f.execute()
        self.assertEqual(hits,[1,1])
        self.assertEqual(result['counts']['upgraded'],2)
        self.assertEqual(sum('/raw/2' in u for u in f.calls),1)

    def test_invalid_config(self):
        for key,value in [('unknown_response_initial_wait_seconds',301),('unknown_response_max_resume_attempts',-1),
                          ('partial_checkpoint_mib',0),('partial_checkpoint_seconds',False),
                          ('gallery_retry_rounds',-1),('batch_retry_rounds',False),
                          ('diagnostic_sanitized_response_text','true')]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                configuration.validate(dict(configuration.defaults(),**{key:value}))

    def test_two_independent_incidents(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts=dict(configuration.defaults(),runtime_enabled=True,runtime_dir=tmp,
                      site_anomaly_threshold=1,request_rate_limit_enabled=False)
            now=[0]
            gate=site_gate.SiteGate(opts,lambda:now[0],lambda s:now.__setitem__(0,now[0]+s))
            from xeHentai.worker import HttpReq
            req=HttpReq(logger=Mock())
            self.addCleanup(req.session.close)
            req._site_kind='gallery'
            gate.enter(req,True)
            self.assertTrue(gate.complete(req,response(body='x'*242)))
            self.assertEqual(gate.until-now[0],30)
            gate.enter(req,True)
            gate.complete(req,response(body='x'*242))
            self.assertEqual(gate.until-now[0],60)
            gate.enter(req,True)
            from tests.test_site_recovery import HTML
            gate.complete(req,response(body=HTML))
            self.assertFalse(gate.until)
            self.assertEqual(gate.attempts,2)
            now[0]+=180
            gate.enter(req,True)
            gate.complete(req,response(429))
            self.assertEqual(gate.until-now[0],630)
