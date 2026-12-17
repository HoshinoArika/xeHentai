"""Quality mode regressions. No gallery requests or live credentials."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from xeHentai import configuration, manifest


class PolicyTests(unittest.TestCase):
    def test_legacy_switch_is_intent_not_evidence(self):
        from xeHentai.quality_policy import state
        self.assertEqual(state(dict(download_ori=True)), 'unknown')
        self.assertEqual(state(dict(download_ori=False)), 'unknown')
        self.assertEqual(state(dict(size=[1280,1600],format='WEBP')), 'unknown')

    def test_defaults_aliases_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'profile.py'
            p.write_text("download_ori=True")
            self.assertEqual(configuration.load(p)[0]['download_quality'], 'prefer-original')
            p.write_text("download_ori=True\ndownload_quality='standard'")
            with self.assertRaises(ValueError):
                configuration.load(p)
            p.write_text("max_upgrade_mib_per_run=-1")
            with self.assertRaises(ValueError):
                configuration.load(p)
            self.assertEqual(configuration.defaults()['download_quality'], 'standard')

import hashlib
import io
import re
import requests
from unittest.mock import patch
from PIL import Image
from xeHentai import integrity, quality_policy as policy, quality_upgrade as upgrade
from xeHentai.core import xeHentai
from xeHentai.const import TASK_STATE_FINISHED


def image(n, side, fmt='PNG'):
    buf = io.BytesIO()
    Image.new('RGB', (side,side), (n*23, n, 129)).save(buf, format=fmt)
    return buf.getvalue()


class QualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prepare(Path(tmp.name))

    def prepare(self, root):
        self.root = root
        self.folder = root/'fixture'
        self.folder.mkdir()
        self.opts = dict(configuration.defaults(), dir=str(root), session_path=str(root/'session.json'),
                         download_quality='prefer-original', download_ori=True, existing_image_upgrade='smart',
                         quality_metadata_check=True, verify_mode='serial', verify_level='full',
                         auto_update='off', cleanup_temp_after_success=True, runtime_enabled=False,
                         worker_request_retries=1, download_thread_cnt=1, image_name_mode='id-index-original')
        self.mode = {}
        self.calls = []
        self.full = {n:image(n,64) for n in range(1,5)}
        self.total = 2

    def seed(self, ids=(1,), size=32):
        pages = {}
        for n in ids:
            p = self.folder/('42_%06d_source.jpg'%n)
            p.write_bytes(image(n,size,'JPEG'))
            pages[str(n)] = dict(integrity.inspect_image(p), file=p.name, source_name='source.jpg', download_ori=True)
        integrity.atomic_json(self.folder/integrity.MANIFEST,
                              dict(gid='42', title='fixture', total=self.total, pages=pages))

    def respond(self, method, url, **kwargs):
        self.calls.append(url)
        r = requests.Response()
        r.status_code, r.url, r.encoding = 200, url, 'utf-8'
        if url.endswith('/g/42/abcdef1234/') or url.endswith('/g/42/abcdef1234/?p=0'):
            html = '<h1 id="gn">fixture</h1><h1 id="gj">fixture</h1><td>Length:</td><td class="gdt2">%d pages</td>Showing 1 - %d of %d images'%((self.total,)*3)
            for n in range(1,self.total+1):
                html += '<a href="https://exhentai.org/s/%010x/42-%d"><img alt="%d" title="Page %d">'%(n,n,n,n)
            if getattr(self,'no_login',False):
                html=html.replace('exhentai.org','e-hentai.org')
            r._content = html.encode()
            return r
        if '/s/' in url:
            n = int(url.partition('?')[0].rsplit('-',1)[1])  # nl= on page reload
            mode = self.mode.get(n, 'endpoint')
            img = 'https://images.example.test/keystamp/xres=1280/%d'%n
            if mode=='hash':
                raw = self.full[n]
                img = 'https://images.example.test/keystamp/%s-%d-64-64-png/xres=org/%d'%(hashlib.sha1(raw).hexdigest(),len(raw),n)
            html = '<img src="'+img+'" style=""><a></a></div><div>source.jpg ::a::b</div><a onclick="return nl(\'token\')"></a>'
            if mode not in ('preview','hash'):
                html += '<a href="/fullimg.php?gid=42&amp;page=%d&amp;key=test">\nDownload original 64 x 64 1.25 MB source</a>'%n
            r._content = html.encode()
            return r
        if '/fullimg.php?' in url:
            n = int(re.search('page=([0-9]+)',url)[1])
            if self.mode.get(n)=='quota':
                r.status_code=509
                r._content=b'quota'
                return r
            r.status_code=302
            r.headers['Location']='https://images.example.test/raw/%d'%n
            return r
        if url.startswith('https://images.example.test/'):
            n=int(url.split('/')[-1])
            data = image(n,32,'JPEG') if '1280' in url else self.full[n]
            r.raw = io.BytesIO(data)
            r.headers.update({'content-length':str(len(data)),'content-type':'image/png'})
            return r
        raise AssertionError('real HTTP forbidden')

    def execute(self, *, request=None):
        self.calls.clear()
        def simulated(session, method, url, **kwargs):
            return self.respond(method, url, **kwargs)
        with patch.object(requests.sessions.Session, 'request', new=request or simulated):
            engine = xeHentai(self.opts)
            engine.has_login=not getattr(self,'no_login',False)
            self.addCleanup(engine._verification_runtime.close)
            host='exhentai.org' if engine.has_login else 'e-hentai.org'
            _,guid=engine.add_task('https://'+host+'/g/42/abcdef1234/')
            task=engine._all_tasks[guid]
            self.task=task
            try:
                engine._do_task(guid)
            finally:
                if hasattr(task,'_verifier'):
                    task._verifier.close()
            self.assertEqual(task.state,TASK_STATE_FINISHED)
            return task._quality_result

    def pages(self):
        return manifest.load(self.folder/integrity.MANIFEST)['pages']

    def test_concurrent_scratch_paths_created_before_validation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier=Barrier(5)
        original=upgrade._private
        def check(folder,relative):
            self.assertTrue((folder/'.partials').is_dir())
            return original(folder,relative)
        def create(fid):
            barrier.wait(timeout=5)
            return upgrade.scratch(self.folder,fid)
        with patch.object(upgrade,'_private',side_effect=check), ThreadPoolExecutor(5) as pool:
            paths=list(pool.map(create,range(1,6)))
        self.assertEqual(len(set(paths)),5)

    def test_cancel_preserves_journal_page_but_releases_other_inflight_files(self):
        from xeHentai.quality import Pipeline
        pipeline=object.__new__(Pipeline)
        pipeline.folder,pipeline.touched,pipeline.opts=self.folder,{1,2},self.opts
        for n in (1,2,3):
            upgrade.scratch(self.folder,n).write_bytes(bytes([n]))
        (self.folder/upgrade.JOURNAL).write_text('{"page":1}')
        pipeline.clear_scratch()
        self.assertEqual(upgrade.scratch(self.folder,1).read_bytes(),b'\x01')
        self.assertFalse(upgrade.scratch(self.folder,2).exists())
        self.assertEqual(upgrade.scratch(self.folder,3).read_bytes(),b'\x03')

    def test_download_overlaps_next_query_without_batch_barrier(self):
        from threading import Event
        self.opts.update(download_thread_cnt=2,request_rate_limit_enabled=False)
        self.seed((1,2))
        started,second=Event(),Event()
        respond=self.respond
        def delayed(method,url,**kwargs):
            if '/s/' in url and url.endswith('-2'):
                second.set()
                if not started.wait(4):raise AssertionError('still waiting for the batch')
            if '/fullimg.php?' in url and 'page=1' in url:
                started.set()
                if not second.wait(4):raise AssertionError('blocked metadata')
            return respond(method,url,**kwargs)
        self.respond=delayed
        result=self.execute()
        self.assertEqual(result['counts']['upgraded'],2)
        self.assertTrue(started.is_set() and second.is_set())
        for key,item in self.pages().items():
            self.assertEqual((self.folder/item['file']).read_bytes(),self.full[int(key)])

    def test_existing_finished_gallery_upgrade_and_repair(self):
        self.seed()
        with tempfile.TemporaryDirectory(dir=self.root.parent) as tmp:
            finished = Path(tmp)
            self.opts['finished_dir'] = str(finished)
            original = self.folder
            self.folder = self.folder.rename(finished/'moved')
            result = self.execute()
            self.assertEqual(result['counts']['upgraded'],1)
            self.assertEqual(result['counts']['added'],1)
            for key,item in self.pages().items():
                self.assertEqual((self.folder/item['file']).read_bytes(),self.full[int(key)])
            self.assertFalse(original.exists())
            self.execute()
            self.assertEqual(len(self.calls),1)
            self.assertFalse(original.exists())

    def test_upgrade_add_and_repeat_no_page_fetch(self):
        self.seed()
        result=self.execute()
        self.assertEqual(result['counts']['upgraded'],1)
        self.assertEqual(result['counts']['added'],1)
        for key,item in self.pages().items():
            self.assertEqual(policy.state(item),'original')
            self.assertEqual((self.folder/item['file']).read_bytes(),self.full[int(key)])
        self.assertFalse(list(self.folder.glob('*.jpg')))
        self.execute()
        self.assertEqual(len(self.calls),1)

    def test_same_dimensions_no_blind_download(self):
        self.seed((1,2),64)
        self.execute()
        self.assertFalse(any('/fullimg' in u for u in self.calls))
        self.assertEqual(len(self.execute()['issues']),2)
        self.assertEqual(len(self.calls),1)

    def test_fallback_and_strict(self):
        self.mode={1:'preview',2:'preview'}
        self.seed()
        result=self.execute()
        self.assertEqual(result['counts']['fallback'],1)
        self.assertNotEqual(policy.state(self.pages()['2']),'original')
        self.opts['download_quality']='original-only'
        with self.assertRaisesRegex(ValueError,'严格原图'):
            self.execute()
        self.assertEqual(len(self.pages()),2)

    def test_budget_does_not_block_missing_page(self):
        self.seed()
        self.opts['max_upgrade_images_per_run']=0
        self.execute()
        self.assertEqual(policy.state(self.pages()['2']),'original')
        self.assertNotEqual(policy.state(self.pages()['1']),'original')
        self.assertFalse(any('page=1' in u for u in self.calls))

    def test_quota_and_corrupt_never_replace(self):
        self.seed((1,2))
        self.full[1]=b'not an image'
        self.mode[2]='quota'
        old={x:x.read_bytes() for x in self.folder.glob('*.jpg')}
        self.assertEqual(len(self.execute()['issues']),2)
        self.assertEqual({x:x.read_bytes() for x in old},old)

    def test_only_full_digest_deduplicates_independent_files(self):
        self.mode={1:'hash',2:'hash'}
        self.full[2]=self.full[1]
        self.execute()
        self.assertEqual(len([x for x in self.calls if 'images.example.test' in x]),1)
        files=[self.folder/x['file'] for x in self.pages().values()]
        self.assertEqual(len(files),2)
        self.assertFalse(files[0].samefile(files[1]))

    def test_selected_range_and_existing_off(self):
        self.seed()
        self.opts.update(download_range=[(2,2)],existing_image_upgrade='off')
        self.execute()
        self.assertEqual(self.task._quality_result['total'],1)
        self.assertNotEqual(policy.state(self.pages()['1']),'original')
        self.assertFalse(any('/42-1' in u for u in self.calls))

    def test_force_equal_dimensions_and_keep_previous(self):
        self.seed((1,2),64)
        self.opts.update(existing_image_upgrade='force',keep_previous_image=True)
        self.assertEqual(self.execute()['counts']['upgraded'],2)
        self.assertEqual(len(list((self.folder/'.previous').glob('*.jpg'))),2)
        self.assertEqual(len(list(self.folder.glob('*.png'))),2)

    def test_larger_local_is_never_downgraded(self):
        self.seed((1,2),96)
        self.opts.update(existing_image_upgrade='force')
        self.execute()
        self.assertFalse(any('/fullimg' in u for u in self.calls))
        self.assertEqual(len(list(self.folder.glob('*.jpg'))),2)

    def test_no_metadata_no_upgrade(self):
        self.seed((1,2))
        self.opts['quality_metadata_check']=False
        self.execute()
        self.assertEqual(len(self.calls),1)

    def test_converted_file_retains_source_evidence(self):
        self.opts['image_format']='jpg'
        self.execute()
        for item in self.pages().values():
            self.assertEqual(policy.state(item),'converted')
            self.assertEqual(policy.source_state(item),'original')
            self.assertEqual(item['format'],'JPEG')
            self.assertTrue((self.folder/item['original']).is_file())

    def test_authenticated_metadata_only_and_no_binaries(self):
        self.seed((1,2))
        self.opts['max_upgrade_mib_per_run']=0
        self.execute()
        self.assertEqual(len(self.calls),3)
        self.assertEqual(len(self.task._quality_result['issues']),2)
        self.assertFalse(any('images.example' in url for url in self.calls))

    def test_batch_budget_survives_per_url_child(self):
        from xeHentai.quality import Budget, Limit
        self.opts.update(run_directory=str(self.root),max_upgrade_images_per_run=1,max_upgrade_mib_per_run=1)
        first=Budget(self.opts)
        first.reserve(page=True)
        first.reserve(1000000)
        next_child=Budget(self.opts)
        with self.assertRaises(Limit):next_child.reserve(page=True)
        with self.assertRaises(Limit):next_child.reserve(50000)
        self.assertEqual(next_child.used,1000000)

    def test_corrupt_endpoint_rejects_smaller_response(self):
        self.seed((1,2))
        self.full[1]=image(1,16)
        self.full[2]=image(2,32)
        result=self.execute()
        self.assertEqual(len(result['issues']),2)
        self.assertEqual(len(list(self.folder.glob('*.jpg'))),2)

    def test_only_accept_page_bound_endpoint(self):
        for href in ('/fullimg.php?gid=42&page=2&key=t','https://outside.invalid/fullimg.php?gid=42&page=1&key=t'):
            page=policy.describe('<a href="'+href+'">Download original 120 x 120 12 KB source</a>',
                                 'https://exhentai.org/s/0123456789/42-1','/test','p.jpg',42,1)
            self.assertFalse(page.full)

    def test_metadata_cache_reuse_and_duplicate_digest(self):
        self.total=1
        self.seed(size=64)
        self.full[1]=(self.folder/'42_000001_source.jpg').read_bytes()
        self.mode[1]='hash'
        self.assertEqual(self.execute()['states']['original'],1)
        self.assertEqual(len(self.calls),2)

    def test_partial_range_preserves_animated_source(self):
        self.total=1
        buf=io.BytesIO()
        frames=[Image.new('RGB',(64,64),color) for color in ('blue','red','green')]
        frames[0].save(buf,format='GIF',save_all=True,append_images=frames[1:],duration=100)
        self.full[1]=buf.getvalue()
        self.execute()
        item=self.pages()['1']
        self.assertEqual(item['frames'],3)
        self.assertEqual((self.folder/item['file']).read_bytes(),buf.getvalue())

    def test_no_login_no_replacement(self):
        self.seed()
        self.no_login=True
        result=self.execute()
        self.assertFalse(any('fullimg' in u for u in self.calls))
        self.assertEqual(result['states']['original'],0)
        self.assertEqual(result['counts']['fallback'],1)

    def test_missing_or_invalid_page_metadata_does_not_claim_original(self):
        self.mode={1:'preview',2:'preview'}
        self.opts.update(download_quality='original-only')
        with self.assertRaisesRegex(ValueError,'未完成页'):
            self.execute()
        self.assertFalse(any('images.example.test' in u for u in self.calls))
        self.assertEqual(self.task._quality_result['missing'],[1,2])

    def test_known_full_evidence_works_across_batches(self):
        self.total=1
        self.execute()
        with patch.object(self,'respond',side_effect=self.respond) as check:
            self.execute()
            self.assertEqual(check.call_count,1)

    def interrupt(self, step):
        self.total=1
        self.seed()
        move=upgrade._move
        def wrapped(*args):
            move(*args)
            if wrapped.count==step:
                raise InterruptedError('injected')
            wrapped.count+=1
        wrapped.count=1
        with patch.object(upgrade,'_move',side_effect=wrapped):
            with self.assertRaisesRegex(InterruptedError,'injected'):
                self.execute()
        self.assertTrue((self.folder/upgrade.JOURNAL).exists())
        self.execute()
        self.assertEqual(len(self.calls),1)
        self.assertEqual((self.folder/self.pages()['1']['file']).read_bytes(),self.full[1])
        self.assertFalse((self.folder/upgrade.JOURNAL).exists())

    def test_resume_after_backup(self):
        self.interrupt(1)

    def test_resume_after_promotion(self):
        self.interrupt(2)

    def test_smb_resume(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('SMB not specified')
        with integrity.staging_directory(Path(parent),prefix='_quality-test-') as tmp:
            self.prepare(Path(tmp))
            self.interrupt(2)
