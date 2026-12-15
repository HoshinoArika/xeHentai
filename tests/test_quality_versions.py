"""Regression cases for rendition selection and cooldown. No external HTTP."""
import time
import unittest
from xeHentai import configuration, quality_policy as policy


class VersionRules(unittest.TestCase):
    def test_new_path_and_same_size(self):
        html = '<a href="/fullimg/42/1/t/image.png">Download original 1044 x 1500 565.4 KiB</a>'
        p = policy.describe(html, 'https://exhentai.org/s/abcdef1234/42-1',
                            '/xres=1280/'+'a'*40+'-275362-1044-1500-wbp/x', 'x.webp', 42, 1)
        self.assertTrue(p.full)
        self.assertEqual(p.exact_bytes, 0)
        self.assertEqual(p.dimensions, (1044,1500))
        self.assertEqual(p.source_kind(), 'e')
        self.assertEqual(p.estimate, 578970)

    def test_unlimited(self):
        opts = configuration.defaults()
        for key in ('max_upgrade_images_per_run','max_upgrade_mib_per_run','max_quality_checks_per_run'):
            opts[key] = None
        configuration.validate(opts)

    def test_stale_unknown(self):
        opts = dict(configuration.defaults(), existing_image_upgrade='smart', quality_metadata_check=True)
        self.assertTrue(policy.needs_check({'source_quality':{'s':'u','t':int(time.time())}},opts))

import hashlib
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from tests import test_quality as fixture
from xeHentai import integrity, manifest, site_gate
from xeHentai.worker import HttpReq


def response(code=200, body='', retry=None):
    r = requests.Response()
    r.url = 'https://exhentai.org/s/abcdef1234/42-1'
    r.status_code = code
    r._content = body.encode()
    r.content_length = len(r.content)
    r.headers['Content-Type'] = 'text/html'
    if retry:
        r.headers['Retry-After'] = retry
    return r


class GateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 100000
        self.opts = dict(configuration.defaults(),runtime_enabled=True,runtime_dir=tmp.name,
                         run_directory=str(Path(tmp.name)/'batch'))
        self.req = HttpReq(logger=Mock(),retry=1)
        self.addCleanup(self.req.session.close)
        self.req._quality_request = True
        self.gate = self.new_gate()
        self.req.site_gate = self.gate

    def sleep(self, seconds):
        self.now += seconds

    def new_gate(self):
        return site_gate.SiteGate(self.opts,lambda:self.now,self.sleep)

    def test_adaptive_floor_backoff_and_site_wait(self):
        self.opts.update(quality_adaptive_rate=True,quality_request_interval=1.2,
                         quality_request_min_interval=1.1,quality_request_max_interval=2.)
        gate=self.new_gate()
        for _ in range(180):
            gate.enter(self.req,True)
            gate.complete(self.req,response())
        self.assertAlmostEqual(gate.interval,1.1)
        gate.enter(self.req,True)
        gate.complete(self.req,None)
        self.assertGreater(gate.interval,1.2)
        gate.enter(self.req,True)
        gate.complete(self.req,response(429,retry='100'))
        self.assertEqual(gate.interval,2.)
        prior=self.now
        gate.enter(self.req,False)
        self.assertGreaterEqual(self.now-prior,130)
        gate.complete(self.req,response())
        self.assertFalse(gate.until)
        for bad in (0,1.3,float('nan'),True):
            with self.assertRaises(ValueError):
                configuration.validate(dict(self.opts,quality_request_min_interval=bad))

    def test_same_network_ban_then_resume_before_next_html(self):
        bodies = [response(body='Your IP address has been temporarily banned for excessive requests. 4 minutes 12 seconds'),
                  response(body="""<img src="fixture" style=""><a></a></div><div>source.jpg ::a::b</div><a onclick="return nl('token')">recovered""")]
        with patch.object(self.req.session,'request',side_effect=bodies) as get:
            result = self.req.request('GET',bodies[0].url,lambda r,*a:r.text,None,None)
        self.assertEqual(result,bodies[1].text)
        self.assertTrue(result.endswith('recovered'))
        self.assertEqual(get.call_count,2)
        self.assertEqual(self.now,100282)
        self.assertEqual(self.new_gate().until,0)

    def test_retry_after_cancel_restart_preserves_remaining(self):
        self.gate.complete(self.req,response(429,retry='50'))
        self.req._exit = lambda r:True
        with self.assertRaises(InterruptedError):
            self.gate.enter(self.req,True)
        self.sleep(30)
        self.req._exit = lambda r:False
        new = self.new_gate()
        new.enter(self.req,True)
        self.assertEqual(self.now,100080)
        self.assertEqual(new.attempts,1)
        new.complete(self.req,response())
        self.assertFalse(new.until)

    def test_foreground_background_share_spacing_and_retry_ceiling(self):
        self.gate.enter(self.req,True)
        self.req._background = True
        self.gate.enter(self.req,True)
        self.assertEqual(self.now,100001.5)
        self.opts['site_limit_max_resume_attempts']=1
        self.gate.complete(self.req,response(429,retry='1'))
        self.gate.enter(self.req,True)
        self.gate.complete(self.req,response(429,retry='1'))
        with self.assertRaises(site_gate.SiteStopped):
            self.gate.enter(self.req,True)
        with self.assertRaises(site_gate.SiteStopped):
            self.new_gate().enter(self.req,True)

    def test_no_retry_or_ban_on_quota_or_images(self):
        self.assertFalse(self.gate.complete(self.req,response(509)))
        r = response(body='Too many requests')
        r.headers['Content-Type']='image/jpeg'
        self.assertFalse(self.gate.complete(self.req,r))
        self.opts['auto_resume_after_site_limit']=False
        self.gate.complete(self.req,response(429))
        with self.assertRaises(site_gate.SiteStopped):
            self.gate.enter(self.req,True)


class Renditions(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.QualityTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.total=1
        f.opts.update(quality_request_interval=.001)
        self.orig = f.respond
        self.preview = fixture.image(1,32,'JPEG')
        self.size = 32
        self.gid = '42'
        self.full_url = '/fullimg/42/1/temporary/photo.png'
        f.respond = self.reply

    def reply(self, method, url, **kwargs):
        if self.full_url in url:
            self.f.calls.append(url)
            r = response(302)
            r.headers['Location']='https://images.example.test/raw/1'
            return r
        r = self.orig(method,url,**kwargs)
        if '/s/' in url:
            sha=hashlib.sha1(self.preview).hexdigest()
            src='https://images.example.test/keystamp/%s-%d-32-32-jpg/xres=1280/1'%(sha,len(self.preview))
            html = r.text.replace('https://images.example.test/keystamp/xres=1280/1',src)
            html=html.replace('/fullimg.php?gid=42&amp;page=1&amp;key=test',self.full_url)
            r._content=html.replace('64 x 64 1.25 MB','%d x %d 1.25 MiB'%(self.size,self.size)).encode()
        return r

    def test_modern_same_size_reencoded_and_setting_change(self):
        f=self.f
        f.seed()
        f.full[1]=fixture.image(1,32)
        f.opts['reencoded_image_policy']='accept-standard'
        result=f.execute()
        self.assertFalse(result['issues'])
        self.assertEqual(result['states']['reencoded'],1)
        f.execute()
        self.assertEqual(len(f.calls),1)
        f.opts['reencoded_image_policy']='prefer-original'
        self.assertEqual(f.execute()['counts']['upgraded'],1)
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),f.full[1])
        self.assertTrue(any(self.full_url in url for url in f.calls))
        f.opts['download_quality']='prefer-smaller'
        f.execute()
        self.assertEqual(len(f.calls),1)

    def test_new_page_smaller_chooses_only_preview(self):
        f=self.f
        self.size=64
        f.opts.update(download_quality='prefer-smaller')
        result=f.execute()
        self.assertFalse(result['issues'])
        self.assertFalse(any('/fullimg/' in u for u in f.calls))
        self.assertEqual(result['states']['resampled'],1)
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(),self.preview)
        f.execute()
        self.assertEqual(len(f.calls),1)

    def test_new_page_larger_chooses_only_endpoint(self):
        f=self.f
        self.size=64
        f.opts.update(download_quality='prefer-larger')
        result=f.execute()
        self.assertEqual(result['states']['original'],1)
        self.assertFalse(any('xres=1280' in u for u in f.calls))
        self.assertTrue(any('/fullimg/' in u for u in f.calls))

    def test_existing_manifest_is_sufficient_after_moving_gallery(self):
        f = self.f
        f.seed()
        proof = {'s':'e', 'v':2, 'd':[32,32], 'a':1000, 'u':5, 'f':'PNG'}
        data = manifest.load(f.folder)
        data['pages']['1']['source_quality'] = proof
        manifest.save(f.folder, data)
        moved = f.root / 'moved'
        moved.mkdir()
        f.folder = f.folder.rename(moved / f.folder.name)
        f.opts.update(dir=str(moved), reencoded_image_policy='accept-standard')
        for _ in range(2):
            result = f.execute()
            self.assertEqual(result['metadata_reused'], 1)
            self.assertEqual(result['states']['reencoded'], 1)
            self.assertEqual(len(f.calls), 1)
            self.assertEqual(f.pages()['1']['source_quality'], proof)
        f.opts['reencoded_image_policy'] = 'prefer-original'
        f.full[1] = fixture.image(1,32)
        self.assertEqual(f.execute()['counts']['upgraded'], 1)
        self.assertTrue(policy.confirmed(f.pages()['1']))
        self.assertEqual(integrity.inspect_image(f.folder/f.pages()['1']['file'])['sha256'],
                         hashlib.sha256(f.full[1]).hexdigest())

    def test_manifest_original_still_requires_intact_local_file(self):
        f = self.f
        f.seed()
        data = manifest.load(f.folder)
        page = data['pages']['1']
        page['source_quality'] = {'s':'o', 'v':2, 'e':'hash',
                                  'h': hashlib.sha1(self.preview).hexdigest()}
        manifest.save(f.folder, data)
        self.assertEqual(f.execute()['states']['original'], 1)
        self.assertEqual(len(f.calls), 1)
        (f.folder/page['file']).write_bytes(b'')
        self.size = 64
        counts = f.execute()['counts']
        self.assertEqual(counts['added'], 1)
        self.assertEqual((counts['repaired'], counts['filled']), (1, 0))
        self.assertEqual((f.folder/f.pages()['1']['file']).read_bytes(), f.full[1])

    def test_budget_only_caps_existing(self):
        f=self.f
        f.seed()
        f.opts.update(max_quality_checks_per_run=0)
        result=f.execute()
        self.assertEqual(len(f.calls),1)
        self.assertEqual(result['counts']['deferred'],1)
        f.opts.update(max_quality_checks_per_run=None,max_upgrade_images_per_run=None,
                      max_upgrade_mib_per_run=None)
        f.full[1]=fixture.image(1,32)
        self.assertEqual(f.execute()['counts']['upgraded'],1)

    def test_size_uncertainty_and_strict_validation(self):
        opts=dict(self.f.opts,download_quality='prefer-larger')
        self.assertEqual(policy.choose('e',opts,True,1000,1005,10),'unknown')
        opts.update(download_quality='original-only',resampled_image_policy='prefer-smaller')
        with self.assertRaises(ValueError):
            configuration.validate(opts)

    def test_expired_refresh_once_preserves_single_page_budget(self):
        f=self.f
        f.seed()
        f.full[1]=fixture.image(1,32)
        f.opts.update(max_upgrade_images_per_run=1)
        expired=[]
        def once(method,url,**kwargs):
            if self.full_url in url and not expired:
                expired.append(url)
                return response(403)
            return self.reply(method,url,**kwargs)
        f.respond=once
        result=f.execute()
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertEqual(len(expired),1)
        self.assertEqual(sum('/s/' in url for url in f.calls),2)
        self.assertEqual(len([url for url in f.calls if '/fullimg/' in url]),1)

    def test_disguised_preview_is_not_original(self):
        self.f.seed()
        self.f.full[1]=self.preview
        self.assertIn('1',self.f.execute()['issues'])
        self.assertFalse(policy.confirmed(self.f.pages()['1']))

    def test_unsafe_and_cross_page_paths(self):
        for p in ['/fullimg/42/2/t/x.jpg','/fullimg/41/1/t/x.jpg','/fullimg/42/1/../x.jpg',
                  '//other.test/fullimg/42/1/t/name.png','/fullimg/42/1/t/%2fsecret.jpg',
                  '/fullimg/42/1/t/x.jpg?page=2','http://exhentai.org/fullimg/42/1/t/x.png']:
            page = policy.describe('<a href="'+p+'">Download original 32 x 32</a>',
                                   'https://exhentai.org/s/abcdef1234/42-1','/x','x',42,1)
            self.assertFalse(page.full,p)
