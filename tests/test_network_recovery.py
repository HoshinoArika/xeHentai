"""Deterministic transport and gallery recovery without external HTTP."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from tests import test_quality as fixture
from tests.test_quality_versions import response
from xeHentai import configuration, site_gate
from xeHentai.worker import HttpReq


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.opts = dict(configuration.defaults(), runtime_dir=self.tmp.name, runtime_enabled=False,
                         run_directory=str(Path(self.tmp.name)/'run'), quality_adaptive_rate=True,
                         quality_request_interval=.5, quality_request_min_interval=.5)
        self.gate = site_gate.SiteGate(self.opts, lambda: self.now, self.sleep)
        self.req = HttpReq(logger=Mock(), retry=1)
        self.req.site_gate = self.gate
        self.req._site_kind = 'image'
        self.addCleanup(self.req.session.close)

    def sleep(self, seconds):
        self.now += seconds

    def image(self, success):
        gate = self.gate
        gate.enter(self.req, True)
        if success:
            r = response()
            r.headers['Content-Type'] = 'image/jpeg'
            gate.complete(self.req, r)
            gate.release(self.req, verified=True)
        else:
            gate.complete(self.req, None)
            gate.release(self.req)

    def test_recovery_resets_slot_with_one_verified_image(self):
        self.gate.interval = 8.54296875
        self.image(True)
        self.assertEqual(self.gate.interval,.5)
        self.assertEqual(self.gate.next['main'], self.now+.5)
        self.image(True)
        self.assertEqual(self.now,1000.5)

    def test_expired_wait_excludes_closed_hours_and_releases_slot(self):
        self.gate.interval = 8.54296875
        self.gate.until = self.now+20
        self.gate.save()
        self.now += 28013
        self.gate = site_gate.SiteGate(self.opts, lambda:self.now,self.sleep)
        self.image(True)
        self.assertEqual(self.gate.stats['waiting_seconds'],0)
        self.assertEqual(self.gate.interval,.5)
        self.assertFalse(self.gate.until)
        self.assertEqual(json.loads(self.gate.batch.read_text())['interval'],.5)

    def test_unknown_retry_starts_a_new_episode_after_success(self):
        self.req._site_kind='gallery'
        from tests.test_site_recovery import HTML
        for _ in range(2):
            for n in range(self.opts['site_anomaly_threshold']):
                self.gate.enter(self.req,True)
                self.gate.complete(self.req,response(body='unknown'))
            self.assertEqual(self.gate.until-self.now,self.opts['unknown_response_initial_wait_seconds'])
            self.assertEqual(self.gate.interval,.75)
            self.gate.enter(self.req,True)
            self.gate.complete(self.req,response(body=HTML))
            self.assertEqual(self.gate.interval,.5)

    def test_reset_preserves_floor_and_gradual_is_opt_in(self):
        self.opts['image_request_interval']=1.25
        self.gate.interval=8.54296875
        self.image(True)
        self.assertEqual(self.gate.next['main'],self.now+1.25)
        self.opts['adaptive_recovery_mode']='gradual'
        self.gate.interval=8
        self.image(True)
        self.assertEqual(self.gate.interval,8)
        self.image(True)
        self.now+=60
        self.image(True)
        self.assertAlmostEqual(self.gate.interval,5.2)
        with self.assertRaises(ValueError):
            configuration.validate(dict(self.opts,adaptive_recovery_mode='bogus'))

    def test_late_response_and_incomplete_image_cannot_restore_rate(self):
        self.gate.enter(self.req,True)
        r=response()
        r.headers['Content-Type']='image/png'
        self.gate.complete(self.req,r)
        self.gate._adjust(True)
        self.gate.release(self.req,verified=True)
        self.assertEqual(self.gate.interval,.75)
        self.gate.enter(self.req,True)
        self.assertTrue(self.gate.needs_image_validation(self.req))
        self.gate.complete(self.req,r)
        self.gate.release(self.req,verified=False)
        self.assertEqual(self.gate.interval,.75)
        self.image(True)
        self.assertEqual(self.gate.interval,.5)

    def test_multiple_inflight_notices_extend_one_deadline(self):
        self.opts['site_limit_extra_wait_seconds']=0
        self.gate.enter(self.req,True)
        other=HttpReq(logger=Mock(),retry=1)
        self.addCleanup(other.session.close)
        self.gate.enter(other,True)
        self.gate.complete(self.req,response(429,retry='60'))
        self.gate.complete(other,response(429,retry='120'))
        self.assertEqual(self.gate.interval,.75)
        self.assertEqual(self.gate.stats['pause_count'],1)
        self.assertEqual(self.gate.until-self.now,120)
        self.image(True)
        self.assertEqual(self.gate.interval,.5)
        self.assertEqual(self.gate.stats['waiting_seconds'],120)
        self.assertEqual(self.gate.stats['request_site_wait_seconds'],120)

    def test_interleaved_image_successes_are_not_consecutive_failures(self):
        for ok in (False, True, False, True, False):
            self.image(ok)
            self.assertFalse(self.gate.until)
        self.assertEqual(self.gate.interval, .5)

    def test_slow_image_does_not_pause_web(self):
        for _ in range(5):
            self.image(False)
            self.assertFalse(self.gate.until)
        self.assertFalse(self.gate.stopped)
        self.assertEqual(self.gate.interval, .5)

    def test_verified_images_recover_from_previous_global_backoff(self):
        self.gate.interval = 10
        for _ in range(120):
            self.image(True)
        self.assertLess(self.gate.interval, 10)
        self.assertGreaterEqual(self.gate.interval, .5)


    def test_success_cannot_unlock_explicit_cooldown(self):
        self.gate.enter(self.req, True)
        r = response()
        r.headers['Content-Type'] = 'image/png'
        self.gate.complete(self.req,r)
        self.gate.complete(Mock(), response(429,retry='95'))
        deadline = self.gate.until
        self.gate.release(self.req, verified=True)
        self.assertEqual(self.gate.until,deadline)
        self.assertGreaterEqual(deadline-self.now,95)
        self.assertFalse(self.gate.stats['image_successes'])

    def test_proxy_outage_is_not_a_site_ban(self):
        self.req._failure_kind = 'proxy'
        for _ in range(3):
            self.image(False)
        self.assertFalse(self.gate.until)
        self.assertGreater(self.gate.network_until,self.now)
        self.assertFalse((Path(self.tmp.name)/'site-wait.json').exists())
        self.image(True)
        self.assertEqual(self.gate.stats['network_recoveries'],1)

    def test_redirect_is_not_retry_and_report_contains_no_url(self):
        self.req._quality_request = True
        r = response(302)
        r.headers['Location'] = 'https://private.example.test/blob?token=private_value'
        payload = response()
        payload.headers['Content-Type'] = 'image/png'
        payload._payload_complete = True
        def receive(r,*a):
            self.assertEqual(r.status_code,200)
        with patch.object(self.req.session, 'request', side_effect=[r,payload]):
            self.req.request('GET','https://exhentai.org/fullimg/42/1/token/name',
                             receive, None, None, stream_cb=lambda chunk:None)
        self.assertEqual(self.gate.stats['redirects'],1)
        self.assertEqual(self.gate.stats['retry_requests'],0)
        self.assertEqual(self.gate.stats['image_requests'],2)
        self.gate.write_stats()
        raw=(Path(self.opts['run_directory'])/'network_summary.json').read_text('utf8')
        self.assertNotIn('private',raw)
        self.assertNotIn('exhentai',raw)
        self.assertEqual(json.loads(raw)['image_successes'],1)

    def test_live_network_wait_can_be_cancelled(self):
        self.gate.network_until = self.now+60
        self.req._exit = lambda r:self.now>1000
        with self.assertRaises(InterruptedError):
            self.gate.enter(self.req, True)
        self.assertFalse(self.gate.waiters)
        self.assertFalse(self.gate.until)

    def test_bad_settings(self):
        for settings in (dict(network_retry_wait_seconds=0),dict(network_retry_max_wait_seconds=1),
                         dict(max_image_url_refreshes=-1),dict(keep_progressing_downloads=1),
                         dict(low_speed_grace_seconds=0),dict(adaptive_recovery_window_seconds=0)):
            with self.subTest(settings=settings),self.assertRaises(ValueError):
                configuration.validate(dict(self.opts,**settings))

    def test_progressing_stream_and_slow_policy(self):
        from xeHentai.worker import speed_checker
        speed = speed_checker()
        with patch.object(speed,'calc',return_value=1), patch('time.monotonic',side_effect=[1,10,32]):
            self.assertFalse(speed.too_slow(10240,self.opts))
            strict = dict(self.opts,keep_progressing_downloads=False)
            self.assertFalse(speed.too_slow(10240,strict))
            self.assertTrue(speed.too_slow(10240,strict))


class AddressTests(unittest.TestCase):
    def prepare(self, existing=True):
        f = fixture.QualityTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.total = 1
        f.opts.update(quality_request_interval=.001, worker_request_retries=3,
                      network_retry_wait_seconds=1, site_limit_extra_wait_seconds=0,
                      max_upgrade_images_per_run=1)
        if existing:
            f.seed()
        return f

    def test_refresh_after_two_broken_streams_preserves_budget(self):
        f = self.prepare()
        real = f.respond
        pages, transfers = [], []

        def broken(*args):
            raise requests.exceptions.ChunkedEncodingError()

        def send(method, url, **kwargs):
            r = real(method, url, **kwargs)
            if '/s/' in url:
                pages.append(url)
            if '/raw/' in url:
                transfers.append(url)
                if len(pages) == 1:
                    r.iter_content = broken
            return r

        f.respond = send
        result = f.execute()
        self.assertEqual(len(pages), 2)
        self.assertIn('nl=token', pages[-1])
        self.assertEqual(len(transfers), 3)
        self.assertEqual(result['counts']['upgraded'], 1)
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(), f.full[1])

    def test_bounded_timeouts_and_legacy_refresh_disabled(self):
        f=self.prepare()
        original=f.respond
        f.opts.update(refresh_image_url_on_failure=False,network_retry_max_wait_seconds=1)
        attempts=[]
        before=(f.folder/f.pages()['1']['file']).read_bytes()
        def send(method,url,**kwargs):
            if '/raw/' in url:
                attempts.append(url)
                raise requests.exceptions.ReadTimeout('secret URL')
            return original(method,url,**kwargs)
        f.respond=send
        result=f.execute()
        self.assertEqual(len(attempts),3)
        self.assertEqual(sum('/s/' in url for url in f.calls),1)
        self.assertIn('读取响应超时',result['issues']['1'])
        self.assertNotIn('600',result['issues']['1'])
        self.assertNotIn('secret',result['issues']['1'])
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),before)

    def test_cancel_during_delayed_retry_restarts_without_losing_existing(self):
        f=self.prepare()
        original=f.respond
        before=(f.folder/f.pages()['1']['file']).read_bytes()
        from xeHentai.quality import Pipeline
        def send(method,url,**kw):
            if '/raw/' in url:
                raise requests.exceptions.SSLError()
            return original(method,url,**kw)
        check=Pipeline.check
        def cancel(p):
            if p.delayed:
                raise InterruptedError()
            check(p)
        f.respond=send
        with patch.object(Pipeline,'check',cancel),self.assertRaises(InterruptedError):
            f.execute()
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),before)
        f.respond=original
        self.assertEqual(f.execute()['counts']['upgraded'],1)

    def test_modern_refresh_keeps_range_and_uses_one_upgrade(self):
        f=self.prepare()
        real=f.respond
        data=f.full[1]
        seen=[]
        from xeHentai.partial import Partial
        prepare=Partial.prepare
        ranges=[]
        def record(part,headers):
            prepare(part,headers)
            ranges.append(headers.get('Range'))
        def send(method,url,**kwargs):
            if '/fullimg/' in url:
                seen.append('modern')
                url='https://exhentai.org/fullimg.php?gid=42&page=1&key=test'
            r=real(method,url,**kwargs)
            if '/s/' in url and 'nl=' in url:
                r._content=r.text.replace('/fullimg.php?gid=42&amp;page=1&amp;key=test',
                                          '/fullimg/42/1/newtoken/photo.png').encode()
            if '/raw/' in url:
                r.headers['ETag']='"1122334455667788"'
                if len(ranges)==1:
                    def interrupted(size):
                        yield data[:32]
                        raise requests.exceptions.ConnectionError()
                    r.iter_content=interrupted
                elif len(ranges)==2:
                    raise requests.exceptions.ReadTimeout()
                else:
                    r.status_code=206
                    r.headers.update({'Content-Range':'bytes 32-%d/%d'%(len(data)-1,len(data)),
                                      'Content-Length':str(len(data)-32)})
                    r.raw=io.BytesIO(data[32:])
            return r
        f.respond=send
        with patch.object(Partial,'prepare',record):
            result=f.execute()
        self.assertEqual(ranges,[None,'bytes=32-','bytes=32-'])
        self.assertEqual(seen,['modern'])
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),data)
