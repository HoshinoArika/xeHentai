"""Repeat pages can arrive on either side of the source's atomic commit."""
import hashlib
import io
import json
import logging
import os
from pathlib import Path
from queue import Queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import configuration, integrity, manifest
from xeHentai.const import TASK_STATE_FAILED
from xeHentai.task import Task


def picture(color):
    stream = io.BytesIO()
    Image.new('RGB', (30, 20), color).save(stream, 'BMP')
    return stream.getvalue()


CONTENT = picture('blue')
DIGEST = hashlib.sha1(CONTENT).hexdigest()
URL = 'https://images.example.test/%s-%d-30-20-bmp/same.bmp' % (DIGEST, len(CONTENT))


class DuplicatePages(unittest.TestCase):
    def make_task(self, folder, total=4, **options):
        cfg = dict(configuration.defaults(), dir=str(folder.parent), verify_mode='serial',
                   cleanup_temp_after_success=True, image_name_mode='id-index-original',
                   verify_level='full', download_ori=False)
        cfg.update(options)
        task = Task('https://example.test/g/9000001/abcdef1234/', cfg, logging.getLogger('duplicates'))
        task._verified_path = str(folder)
        task.meta.update(title='test', total=total, finished=0)
        task.img_q = Queue()
        task.page_q = Queue()
        task._monitor = SimpleNamespace(_exit=lambda unused: False)
        task.scan_downloaded()
        if cfg["verify_images"]:
            self.addCleanup(task._verifier.close)
        return task

    def queue(self, task, n, url=URL):
        task.put_img_queue(url, 'https://example.test/s/%s/9000001-%d?nl=t' % (DIGEST[:10], n),
                           'page%d.bmp' % n)

    def save(self, task):
        url = task.img_q.get_nowait()
        task.save_file(url, url, lambda: iter([CONTENT]))

    def exercise(self, root, **settings):
        folder = root/'gallery'
        task = self.make_task(folder, **settings)
        self.queue(task, 1)
        self.queue(task, 2)
        self.queue(task, 3)
        self.save(task)
        self.queue(task, 4)
        self.assertEqual(task.meta['finished'], 4)
        self.assertTrue(task.img_q.empty())
        self.assertFalse(task.duplicate_map)
        task.rename_fname()
        data = manifest.load(folder)
        self.assertEqual(set(data['pages']), {'1', '2', '3', '4'})
        self.assertEqual(len({p['file'] for p in data['pages'].values()}), 4)
        for key, item in data['pages'].items():
            self.assertTrue(item['file'].startswith('9000001_%06d_' % int(key)))
            self.assertEqual(item['source_name'], 'same.bmp' if key == '1' else 'page%s.bmp' % key)
            self.assertEqual(item['original_sha256'], hashlib.sha256(CONTENT).hexdigest())
            self.assertEqual(integrity.inspect_image(folder/item['file'])['sha256'], item['sha256'])
        self.assertFalse(list((folder/'.partials').glob('*.part')))

    def test_pending_then_late_original(self):
        with tempfile.TemporaryDirectory() as value:
            self.exercise(Path(value))

    def test_conversion_and_retained_source(self):
        with tempfile.TemporaryDirectory() as value:
            self.exercise(Path(value), image_format='png', original_backup_policy='always')

    def test_late_duplicate_after_raw_was_moved(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.save(task)
            self.assertFalse((folder/'.partials/000001.part').exists())
            self.queue(task, 2)
            self.assertEqual(task._flist_done, {1, 2})

    def test_resume_requires_exact_content_and_preserves_independent_page_names(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.save(task)
            task._verifier.close()
            second = self.make_task(folder)
            self.queue(second, 2)
            self.assertTrue(second.img_q.empty())
            self.assertEqual(second._flist_done, {1, 2})
            different = URL.replace(DIGEST, DIGEST[:10] + '0'*30)
            self.queue(second, 3, different)
            self.assertEqual(second.img_q.get_nowait(), different)
            self.assertNotIn(3, second._flist_done)

    def test_duplicate_disk_error_does_not_retry_good_source(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.queue(task, 2)
            original = task.set_fid_finished
            def fail(n):
                if n == 2:
                    raise OSError('test disk failure')
                original(n)
            with patch.object(task, 'set_fid_finished', side_effect=fail):
                self.save(task)
            self.assertEqual(task.state, TASK_STATE_FAILED)
            self.assertIn('test disk failure', task._last_error)
            self.assertEqual(task._flist_done, {1})
            self.assertEqual(set(manifest.load(folder)['pages']), {'1'})
            self.assertTrue(task.img_q.empty())

    def test_retry_can_elect_another_source_without_losing_waiters(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            for n in (1, 2, 3):
                self.queue(task, n)
            task.put_page_queue_retry(task.img_q.get_nowait())
            self.assertEqual(task.page_q.qsize(), 3)
            self.assertFalse(task.duplicate_map)
            for n in (3, 1, 2):
                self.queue(task, n)
            self.save(task)
            self.assertEqual(task._flist_done, {1, 2, 3})
            self.assertTrue(task.img_q.empty())

    def test_session_with_pending_duplicates_can_be_serialized(self):
        with tempfile.TemporaryDirectory() as value:
            task = self.make_task(Path(value)/'gallery')
            self.queue(task, 1)
            self.queue(task, 2)
            saved = json.loads(json.dumps(task.to_dict()))
            restored = Task('', {}, task.logger).from_dict(saved)
            self.assertEqual(task.duplicate_map, restored.duplicate_map)

    def test_old_short_hash_and_paused_session_rebuild_queues_from_disk(self):
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_PAUSED, TASK_STATE_DOWNLOAD, TASK_STATE_WAITING
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            task = self.make_task(root/'gallery')
            self.queue(task, 1)
            self.queue(task, 2)
            session = root/'saved.json'
            for verify, state in ((False, TASK_STATE_DOWNLOAD), (True, TASK_STATE_PAUSED),
                                  (True, TASK_STATE_DOWNLOAD)):
                with self.subTest(verify=verify, state=state):
                    saved = json.loads(json.dumps(task.to_dict()))
                    saved['config']['verify_images'] = verify
                    saved['state'] = state
                    if not verify:
                        saved['reload_map'] = {DIGEST[:10]: saved['reload_map'][DIGEST]}
                    session.write_text(json.dumps(dict(tasks={task.guid: saved}, cookies={})))
                    with patch('xeHentai.core.FILEPATH', value):
                        with patch.object(xeHentai, 'load_session'):
                            engine = xeHentai()
                        engine.cfg['session_path'] = str(session)
                        engine.load_session()
                    restored = engine._all_tasks[task.guid]
                    self.assertEqual(restored.state, TASK_STATE_PAUSED if state == TASK_STATE_PAUSED
                                     else TASK_STATE_WAITING)
                    self.assertFalse(restored.reload_map)
                    self.assertFalse(restored.duplicate_map)
                    self.assertIsNone(restored.img_q)
                    self.assertIsNone(restored.page_q)
                    self.assertEqual(restored.renamed_map, task.renamed_map)
                    if state == TASK_STATE_PAUSED:
                        restored.reload_map.update(task.reload_map)
                        restored.duplicate_map.update(task.duplicate_map)
                        engine.resume_task(restored.guid)
                        self.assertEqual(restored.state, TASK_STATE_WAITING)
                        self.assertFalse(restored.reload_map)
                        self.assertFalse(restored.duplicate_map)
                    engine._verification_runtime.close()

    def test_disabled_verification_does_not_publish_partial_duplicate(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            folder.mkdir()
            task = self.make_task(folder, verify_images=False)
            self.queue(task, 1)
            self.save(task)
            source = folder/task.get_fidpad(1)
            def fail(src, dst):
                Path(dst).write_bytes(CONTENT[:20])
                raise OSError('simulated disk full')
            with patch('xeHentai.task.shutil.copyfile', side_effect=fail):
                self.queue(task, 2)
            self.assertEqual(task.state, TASK_STATE_FAILED)
            self.assertEqual(list(folder.iterdir()), [source])
            self.assertEqual(source.read_bytes(), CONTENT)
            recovered = self.make_task(folder, verify_images=False)
            self.assertEqual(recovered._flist_done, {1})
            self.queue(recovered, 2)
            self.queue(recovered, 3)
            self.save(recovered)
            self.assertEqual(recovered._flist_done, {1, 2, 3})
            self.assertEqual((folder/recovered.get_fidpad(3)).read_bytes(), CONTENT)

    def test_changed_source_never_becomes_a_good_duplicate(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.save(task)
            (folder/task.renamed_map[1]).write_bytes(picture('red'))
            self.queue(task, 2)
            self.assertEqual(task.state, TASK_STATE_FAILED)
            self.assertNotIn('2', manifest.load(folder)['pages'])

    def test_smb_duplicate_commit(self):
        parent = os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:
            self.skipTest('actual SMB not provided')
        with integrity.staging_directory(Path(parent), prefix='_duplicate-pages-') as value:
            root = Path(value)
            self.assertEqual(root.resolve().parent, Path(parent).resolve())
            self.exercise(root)

    def test_redirect_does_not_change_pending_source_identity(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.queue(task, 2)
            requested = task.img_q.get_nowait()
            final = 'https://cdn.example.test/rotated/same.bmp'
            task.save_file(requested, final, lambda: iter([CONTENT]))
            self.assertEqual(task._flist_done, {1, 2})
            self.assertEqual(manifest.load(folder)['pages']['2']['source_name'], 'page2.bmp')

    def test_two_redirects_then_stream_retry_requeues_and_finishes_both_pages(self):
        from unittest.mock import Mock
        from requests import Response
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_DOWNLOAD, ERR_IMAGE_BROKEN
        from xeHentai.worker import HttpReq

        def response(url, next_url=None, truncated=False):
            r = Response()
            r.url = url
            r.status_code = 302 if next_url else 200
            if next_url:
                r.headers['location'] = next_url
            else:
                r.headers['content-length'] = str(len(CONTENT))
                r._content = CONTENT[:-1] if truncated else CONTENT
                r._content_consumed = True
            return r

        middle = 'https://cdn.example.test/intermediate'
        final = 'https://cdn.example.test/rotated/same.bmp'
        with tempfile.TemporaryDirectory() as value, patch.object(xeHentai, 'load_session'):
            engine = xeHentai()
            folder = Path(value)/'gallery'
            task = self.make_task(folder, total=2, download_thread_cnt=1, make_archive=False)
            engine._all_tasks[task.guid] = task
            task.state = TASK_STATE_DOWNLOAD
            monitor = Mock()
            monitor._exit.return_value = False
            with patch.object(engine, '_get_httpreq', return_value=SimpleNamespace()), \
                    patch('xeHentai.core.Monitor', return_value=monitor), \
                    patch.object(engine, '_get_httpworker') as factory:
                engine._do_task(task.guid)
                flt, success, failure = factory.call_args.args[2:5]
            req = HttpReq(logger=Mock(), retry=1)
            self.addCleanup(req.session.close)

            def send(truncated):
                responses = [response(URL, middle), response(middle, final),
                             response(final, truncated=truncated)]
                with patch.object(req.session, 'request', side_effect=responses) as mocked:
                    req.request('GET', task.img_q.get_nowait(), flt, success, failure, stream_cb=Mock())
                    self.assertEqual([call.args[1] for call in mocked.call_args_list], [URL, middle, final])

            self.queue(task, 1)
            self.queue(task, 2)
            with self.assertLogs(task.logger, level='WARNING') as warnings:
                send(True)
            self.assertIn('#1', warnings.output[0])
            monitor.vote.assert_called_once_with('down-1', ERR_IMAGE_BROKEN)
            self.assertEqual(task.page_q.qsize(), 2)
            self.assertFalse(task._flist_done)
            for n in (1, 2):
                self.assertIn('/9000001-%d?' % n, task.page_q.get_nowait())
            self.queue(task, 2)
            self.queue(task, 1)
            send(False)
            monitor.vote.assert_called_with('down-1', 0)
            self.assertEqual(task._flist_done, {1, 2})
            self.assertTrue(task.img_q.empty())
            self.assertFalse(task.duplicate_map)
            pages = manifest.load(folder)['pages']
            self.assertEqual(pages['1']['source_name'], 'page1.bmp')
            self.assertEqual(pages['2']['source_name'], 'same.bmp')
            for page in pages.values():
                self.assertEqual((folder/page['file']).read_bytes(), CONTENT)

    def test_original_request_retry_uses_page_token_and_requeues_waiters(self):
        with tempfile.TemporaryDirectory() as value:
            task = self.make_task(Path(value)/'gallery')
            task.config['download_ori'] = True
            link = 'https://example.test/fullimg.php?gid=9000001&page=1&key=abcdef1234'
            for n in (1, 2):
                page = 'https://example.test/s/%s/9000001-%d' % (DIGEST[:10], n)
                task.put_img_queue(link+'&redirect='+page, page+'?nl=t&redirect='+page, 'page%d.bmp'%n)
            requested = task.img_q.get_nowait()
            self.assertEqual(task.get_imgfid(requested), 1)
            task.put_page_queue_retry(requested)
            self.assertFalse(task.duplicate_map)
            self.assertEqual(task.page_q.qsize(), 2)

    def test_duplicate_copy_cancellation_stops_before_publishing(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.save(task)
            original = folder/task.renamed_map[1]
            before = original.read_bytes()
            task._verification_cancel_requested = True
            self.queue(task, 2)
            self.assertEqual(task._flist_done, {1})
            self.assertNotIn(2,task.renamed_map)
            self.assertFalse((folder/'.partials/000002.part').exists())
            self.assertEqual(original.read_bytes(),before)
            self.assertFalse(task.duplicate_map)

    def test_range_zip_and_same_size_different_source(self):
        with tempfile.TemporaryDirectory() as value:
            folder = Path(value)/'gallery'
            task = self.make_task(folder, download_range=[(2, 4)])
            red = picture('red')
            self.assertEqual(len(red),len(CONTENT))
            other = URL.replace(DIGEST, hashlib.sha1(red).hexdigest())
            self.queue(task, 2)
            self.queue(task, 3, other)
            self.queue(task, 4)
            a, b = task.img_q.get_nowait(), task.img_q.get_nowait()
            task.save_file(b, b, lambda: iter([red]))
            task.save_file(a, a, lambda: iter([CONTENT]))
            archive = Path(task.make_archive(remove=False))
            self.assertEqual(integrity.check_zip(archive)['status'], 'partial')
            data = manifest.load(folder)
            self.assertEqual(set(data['pages']), {'2','3','4'})
            self.assertFalse(data['complete'])
            for n, raw in ((2,CONTENT),(3,red),(4,CONTENT)):
                self.assertEqual((folder/data['pages'][str(n)]['file']).read_bytes(),raw)


    def test_local_cancel_during_copy_then_resume(self):
        with tempfile.TemporaryDirectory() as value:
            self.cli_reuse(Path(value)/'downloads', 'copy', 'local')

    def test_local_cancel_after_move_then_resume(self):
        with tempfile.TemporaryDirectory() as value:
            self.cli_reuse(Path(value)/'downloads', 'move', 'local')

    def test_smb_cancel_then_resume(self):
        parent = os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:
            self.skipTest('actual SMB not provided')
        for point in ('copy','move'):
            with self.subTest(point=point), integrity.staging_directory(Path(parent),prefix='_dup-restart-') as stage:
                self.assertEqual(Path(stage).resolve().parent, Path(parent).resolve())
                self.cli_reuse(Path(stage)/'downloads', point, 'SMB')

    def test_real_cli_reuses_verified_local_source_without_image_requests(self):
        with tempfile.TemporaryDirectory() as value:
            self.cli_reuse(Path(value)/'downloads')

    def cli_reuse(self, root, point=None, storage='local'):

        import subprocess
        import sys
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as value:
            work = Path(value)
            root.mkdir()
            folder = root/'example [9000001]'
            task = self.make_task(folder)
            self.queue(task, 1)
            self.save(task)
            task._verifier.close()
            first = folder/task.renamed_map[1]
            before = (first.read_bytes(), first.stat().st_mtime_ns)
            runtime = work/'runtime'
            opts = dict(paths=dict(dir=str(root), runtime_dir=str(runtime)),
                        verification=dict(verify_level='full', verify_mode='serial'),
                        image_naming=dict(image_name_mode='id-index-original'),
                        cleanup=dict(cleanup_temp_after_success=True),
                        download=dict(scan_thread_cnt=3),
                        advanced=dict(auto_update='off'))
            profile = work/'config.py'
            profile.write_text('CONFIG='+repr(opts), encoding='utf-8')
            guard = r"""import os, requests, runpy, socket, re
from pathlib import Path
def denied(*args, **kw):
    os._exit(91)
socket.socket.connect = denied
def request(self, method, url, **kw):
    r = requests.Response()
    r.url = url
    r.status_code = 200
    r.encoding = 'utf-8'
    if re.fullmatch(r'https://e-hentai.org/g/9000001/abcdef1234/+(?:\?p=0)?', url):
        html = '<h1 id="gn">test</h1><h1 id="gj">test</h1><td>Length:</td><td class="gdt2">4 pages</td>Showing 1 - 4 of 4 images'
        for n in range(1,5):
            html += '<a href="https://e-hentai.org/s/abcdef1234/9000001-%d"><img alt="%d" title="Page %d">' % (n,n,n)
    elif re.fullmatch(r'https://e-hentai.org/s/abcdef1234/9000001-[234]', url):
        n = int(url[-1])
        Path('page%d'%n).touch()
        html = '<img src="'+IMAGE_URL+'" style=""><a></a></div><div>page%d.bmp ::a::b</div><a onclick="return nl(' % n+chr(39)+'token'+chr(39)+')">'
    else:
        denied()
    r._content = html.encode()
    return r
requests.sessions.Session.request = request
assert requests.sessions.Session.request is request and socket.socket.connect is denied
if os.environ.get('DUP_CANCEL'):
    import time, _thread
    from xeHentai import image_names, verification
    from xeHentai.core import xeHentai
    real_init = xeHentai.__init__
    def capture(self, *args, **kwargs):
        global engine
        real_init(self, *args, **kwargs)
        engine = self
    xeHentai.__init__ = capture
    def interrupt():
        Path('cancelled').touch()
        _thread.interrupt_main()
        deadline = time.monotonic()+6
        while not engine._user_cancelled or not all(getattr(t, '_verification_cancel_requested', False)
                                                    for t in engine._all_tasks.values()):
            if time.monotonic()>deadline:
                os._exit(92)
            time.sleep(.01)
        raise InterruptedError('test cancellation')
    if os.environ['DUP_CANCEL']=='move':
        real_move = image_names._move
        def move(source, target, *args):
            result = real_move(source,target,*args)
            if source.parent.name=='.partials':
                interrupt()
            return result
        image_names._move = move
    else:
        real_copy = verification.shutil.copyfileobj
        def copy(src, dst, *args, **kw):
            if str(getattr(dst,'name','')).endswith('.part'):
                dst.write(src.read(31))
                interrupt()
            return real_copy(src,dst,*args,**kw)
        verification.shutil.copyfileobj = copy

if __name__=='__main__':
    runpy.run_path(ENTRY,run_name='__main__')
""".replace('IMAGE_URL', repr(URL)).replace('ENTRY', repr(str(repo/'xeH.py')))
            compile(guard, 'offline duplicate CLI guard', 'exec')
            wrapper = work/'entry.py'
            wrapper.write_text(guard, encoding='utf-8')
            artifact = os.environ.get('XEH_DUP_ARTIFACT_DIR')
            def run(mode):
                env = dict(os.environ, PYTHONPATH=str(repo), PYTHONUTF8='1', DUP_CANCEL=mode or '')
                result = subprocess.run([sys.executable, str(wrapper), '--config', str(profile),
                                         'https://e-hentai.org/g/9000001/abcdef1234/'],
                                        cwd=work, env=env, capture_output=True, text=True,
                                        encoding='utf-8', timeout=25)
                if artifact:
                    target = Path(artifact)/(storage+'-'+str(point))
                    target.mkdir(parents=True, exist_ok=True)
                    (target/((mode or 'complete')+'.log')).write_text(result.stdout+result.stderr, encoding='utf-8')
                    import shutil
                    shutil.copytree(runtime/'runs',target/'runs',dirs_exist_ok=True)
                return result
            if point:
                cancelled = run(point)
                self.assertEqual(cancelled.returncode,130,cancelled.stdout+cancelled.stderr)
                self.assertTrue((work/'cancelled').exists())
                self.assertNotIn('Traceback',cancelled.stdout+cancelled.stderr)
                self.assertEqual((first.read_bytes(),first.stat().st_mtime_ns),before)
                interrupted = json.loads(next(runtime.glob('runs/*/check_report.json')).read_text(encoding='utf-8'))
                self.assertEqual(interrupted[0]['status'],'interrupted')
                self.assertEqual((folder/'.xeh-original-commit.json').exists(),point=='move')
                self.assertEqual(set(manifest.load(folder)['pages']),{'1'})
            result = run(None)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('Local validation: %d/4' % (2 if point=='move' else 1), result.stdout)
            self.assertIn('Verified 9000001: 4/4', result.stdout)
            self.assertNotIn('Traceback', result.stdout+result.stderr)
            self.assertEqual(len(list(work.glob('page*'))), 3)
            self.assertEqual((first.read_bytes(), first.stat().st_mtime_ns), before)
            data = manifest.load(folder)
            for n in (2,3,4):
                item = data['pages'][str(n)]
                self.assertEqual(item['file'], '9000001_%06d_page%d.bmp' % (n,n))
                self.assertEqual((folder/item['file']).read_bytes(), CONTENT)
            self.assertFalse((folder/'.xeh-original-commit.json').exists())
            self.assertFalse(list((folder/'.partials').glob('*.part')))
            report = json.loads(sorted(runtime.glob('runs/*/check_report.json'))[-1].read_text(encoding='utf-8'))
            self.assertEqual((report[0]['status'], report[0]['valid']), ('passed', 4))
