import io
import json
import logging
from pathlib import Path
from queue import Queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import config, integrity, verification
from xeHentai.task import Task


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.created_tasks = []

    def tearDown(self):
        for task in self.created_tasks:
            if hasattr(task, '_verifier'):
                task._verifier.close()
        self.tmp.cleanup()

    def task(self, total=2, **overrides):
        cfg = {k:v for k,v in vars(config).items() if not k.startswith('_')}
        cfg.update(dir=str(self.root), **overrides)
        task = Task('https://e-hentai.org/g/123/abcdef1234/', cfg, logging.getLogger('native'))
        task.meta = dict(title='test', total=total, finished=0, gjname='', gnname='test')
        task._monitor = SimpleNamespace(_exit=lambda unused: False)
        task.img_q = Queue(); task.page_q = Queue()
        self.created_tasks.append(task)
        task.scan_downloaded()
        return task

    def record(self, task, page, name='source.png'):
        path = Path(verification.raw_path(task, page))
        Image.new('RGBA', (20, 30), (20, 30, 40, 128)).save(path, format='PNG')
        task.renamed_map[page] = name
        task.set_fid_finished(page)

    def test_default_direct_commit_has_no_redundant_copy(self):
        task=self.task(total=1)
        self.record(task,1)
        entry=task._verification['pages']['1']
        folder=Path(task.get_fpath())
        self.assertEqual(entry['original'],entry['file'])
        self.assertFalse((folder/'.originals/000001.source').exists())
        self.assertFalse((folder/'.partials/000001.part').exists())
        (folder/entry['file']).write_bytes(b'broken')
        self.assertEqual(self.task(total=1).get_fid_unfinished(),[1])

    def test_original_bytes_and_resume_last_page(self):
        task = self.task()
        self.record(task, 1)
        item = task._verification['pages']['1']
        self.assertEqual(item['sha256'], item['original_sha256'])
        resumed = self.task()
        self.assertEqual(resumed.get_fid_unfinished(), [2])
        self.record(resumed, 2)
        resumed.rename_fname()
        done = self.task()
        self.assertEqual(done.get_fid_unfinished(), [])

    def test_original_filename_and_conversion(self):
        task = self.task(total=1, rename_ori=True, image_format='webp')
        self.record(task, 1, 'original-name.png')
        self.assertEqual(task.renamed_map[1], 'original-name.webp')
        self.assertEqual(integrity.inspect_image(Path(task.get_fpath()) / task.renamed_map[1])['format'], 'WEBP')

    def test_duplicate_pending_copy_is_verified(self):
        task = self.task()
        image_hash = 'a'*40
        image_url = 'https://example.com/' + image_hash + '-100-20-30-png'
        task.put_img_queue(image_url, 'https://e-hentai.org/s/abcdef1234/123-1', 'one.png')
        task.put_img_queue(image_url, 'https://e-hentai.org/s/abcdef1234/123-2', 'two.png')
        data = io.BytesIO(); Image.new('RGB',(20,30)).save(data,format='PNG')
        task.save_file(image_url, image_url, lambda: iter([data.getvalue()]))
        self.assertEqual(len(task._verification['pages']), 2)
        self.assertEqual(task.meta['finished'], 2)

    def test_local_original_repairs_corrupted_image(self):
        task = self.task(total=1,original_backup_policy='always')
        self.record(task,1)
        path = Path(task.get_fpath()) / task.renamed_map[1]
        path.write_bytes(b'broken')
        repaired = self.task(total=1,original_backup_policy='always')
        self.assertEqual(repaired.meta['finished'],1)
        integrity.inspect_image(path)

    def test_range_does_not_claim_full_gallery(self):
        task = self.task(download_range=[(2,2)])
        self.record(task,2)
        task.rename_fname()
        self.assertFalse(task._verification['complete'])
        self.assertTrue(task._verification['selected_complete'])
        archive=task.make_archive(remove=False)
        self.assertEqual(integrity.check_zip(Path(archive))['status'],'partial')

    def test_range_covering_all_pages_is_full_archive(self):
        task=self.task(total=1,download_range=[(1,1)]);self.record(task,1)
        archive=task.make_archive(remove=False)
        self.assertEqual(integrity.check_zip(Path(archive))['status'],'passed')

    def test_invalid_ranges_rejected(self):
        from xeHentai.cli import _parse_range
        for value in ('0','5-2'):
            with self.assertRaises(Exception):_parse_range(value)

    def test_empty_zip_manifest_not_complete(self):
        import zipfile
        archive=self.root/'empty.zip'
        with zipfile.ZipFile(archive,'w') as file:
            file.writestr(integrity.MANIFEST,json.dumps({'total':0,'pages':{}}))
        with self.assertRaises(ValueError):integrity.check_zip(archive)

    def test_folder_mode_ignores_zip_in_index_scan_check_and_delete(self):
        from xeHentai.batch_index import GalleryIndex
        import zipfile
        task = self.task(total=1, make_archive=True)
        self.record(task, 1)
        archive = Path(task.make_archive(remove=True))
        before = archive.read_bytes()
        with zipfile.ZipFile(self.root/'legacy.zip','w') as old:
            old.comment=task.url.encode()
        (self.root/'broken.zip').write_bytes(b'broken')
        opts=dict(task.config,make_archive=False)
        meta=dict(task.meta,gid=str(task.gid))
        with patch.object(zipfile,'ZipFile',side_effect=AssertionError('opened ZIP')) as opened:
            index=GalleryIndex(self.root, options=opts)
            path=index.locate(meta,opts)
            self.assertEqual(path,integrity.find_gallery(self.root,meta,opts))
            self.assertFalse(index.zips or index.legacy_zips)
            fresh=self.task(total=1,make_archive=False,delete_task_files=True)
            self.assertEqual(fresh.meta['finished'],0)
            self.assertEqual(Path(fresh.get_fpath()),path)
            self.record(fresh,1)
            fresh.rename_fname()
            self.assertEqual(self.task(total=1,make_archive=False).meta['finished'],1)
            verification.check_directory(self.root,opts)
            fresh.cleanup(before_delete=True)
            opened.assert_not_called()
        self.assertEqual(archive.read_bytes(),before)

    def test_zip_roundtrip_no_network(self):
        task=self.task(total=1)
        self.record(task,1)
        archive=task.make_archive(remove=True)
        self.assertFalse(Path(task.get_fpath()).exists())
        self.assertEqual(integrity.check_zip(Path(archive))['status'],'passed')
        restored=self.task(total=1,make_archive=True)
        self.assertEqual(restored.meta['finished'],1)

    def test_bad_files_rejected(self):
        for data in (b'',b'<html>bad</html>',b'\x89PNG\r\n\x1a\n'):
            with self.assertRaises(Exception): integrity.inspect_image(data)

    def test_native_process_lock(self):
        with integrity.output_lock(self.root):
            with self.assertRaises(RuntimeError):
                with integrity.output_lock(self.root): pass
        with integrity.output_lock(self.root): pass

    def test_cached_download_can_be_archived_without_network(self):
        from xeHentai.core import xeHentai
        task=self.task(total=1);self.record(task,1)
        task.config['make_archive']=True
        with patch.object(xeHentai,'load_session',return_value=None): engine=xeHentai()
        engine._all_tasks[task.guid]=task
        meta=dict(task.meta,thumbnail_cnt=20,use_multipage_viewer=False)
        def request(method,url,flt,suc,fail): suc(meta)
        with patch.object(engine,'_get_httpreq',return_value=SimpleNamespace(request=request)), \
             patch('requests.Session',side_effect=AssertionError('network')):
            engine._do_task(task.guid)
        self.assertTrue(Path(task.get_fpath()+'.zip').exists())
        self.assertFalse(Path(task.get_fpath()).exists())

    def test_saved_session_restarts_from_metadata_and_local_scan(self):
        import os
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_DOWNLOAD,TASK_STATE_WAITING
        task=self.task();self.record(task,1);task.state=TASK_STATE_DOWNLOAD
        task.page_q.put('stale-url')
        previous=os.getcwd()
        try:
            os.chdir(self.root)
            Path('h.json').write_text(json.dumps({'cookies':{},'tasks':{task.guid:task.to_dict()}}),encoding='utf-8')
            engine=xeHentai();restored=engine._all_tasks[task.guid]
            self.created_tasks.append(restored)
            self.assertEqual(restored.state,TASK_STATE_WAITING)
            self.assertIsNone(restored.page_q)
            restored.scan_downloaded()
            self.assertEqual(restored.get_fid_unfinished(),[2])
        finally:os.chdir(previous)

    def test_repeated_page_scan_does_not_leak_lock(self):
        import threading
        task=self.task()
        url='https://example.com/'+'a'*40+'-100-20-30-png'
        page='https://e-hentai.org/s/abcdef1234/123-1'
        task.put_img_queue(url,page,'source.png')
        task.put_img_queue(url,page,'source.png')
        acquired=[]
        def other_thread():
            ok=task._f_lock.acquire(timeout=.2);acquired.append(ok)
            if ok:task._f_lock.release()
        thread=threading.Thread(target=other_thread);thread.start();thread.join(1)
        self.assertEqual(acquired,[True])

    def test_corrupt_named_image_can_be_replaced_by_its_owner(self):
        task=self.task(total=1,rename_ori=True);self.record(task,1,'named.png')
        folder=Path(task.get_fpath());item=task._verification['pages']['1']
        (folder/item['file']).write_bytes(b'bad')
        (folder/item['original']).write_bytes(b'bad')
        repaired=self.task(total=1,rename_ori=True)
        self.record(repaired,1,'named.png')
        self.assertEqual(repaired.renamed_map[1],'named.png')
        integrity.inspect_image(folder/'named.png')

    def test_original_name_cannot_be_overwritten_by_another_page_scratch(self):
        task=self.task(rename_ori=True)
        self.record(task,1,'000002.png')
        first=task._verification['pages']['1']['sha256']
        self.record(task,2,'second.png')
        good,errors=integrity.verify_manifest(Path(task.get_fpath()),task._verification)
        self.assertEqual(errors,{})
        self.assertEqual(good['1']['sha256'],first)

    def test_archive_keeps_partial_refused_by_cleanup(self):
        task=self.task(total=1,make_archive=True)
        self.record(task,1)
        part=Path(task.get_fpath())/'.partials/000001.part'
        part.parent.mkdir(exist_ok=True)
        part.write_bytes(b'unknown partial')
        self.assertTrue(Path(task.make_archive(remove=True)).exists())
        self.assertTrue(part.exists())
        self.assertEqual(part.read_bytes(),b'unknown partial')

    def test_archive_does_not_delete_unpacked_user_notes(self):
        task=self.task(total=1);self.record(task,1)
        note=Path(task.get_fpath())/'my-notes.txt';note.write_text('keep me')
        archive=task.make_archive(remove=True)
        self.assertTrue(Path(archive).exists())
        self.assertEqual(note.read_text(),'keep me')

    def test_invalid_incoming_image_is_not_marked_finished(self):
        task=self.task(total=1)
        Path(verification.raw_path(task,1)).write_bytes(b'<html>error</html>')
        with self.assertRaises(Exception):task.set_fid_finished(1)
        self.assertEqual(task.meta['finished'],0)
        self.assertNotIn('1',task._verification['pages'])

    def test_local_repair_preserves_original_resolution_provenance(self):
        task=self.task(total=1,original_backup_policy='always',download_ori=True);self.record(task,1)
        (Path(task.get_fpath())/task.renamed_map[1]).write_bytes(b'bad')
        repaired=self.task(total=1,original_backup_policy='always',download_ori=True)
        self.assertTrue(repaired._verification['pages']['1']['download_ori'])
        self.assertEqual(self.task(total=1,original_backup_policy='always',download_ori=True).get_fid_unfinished(),[])

    def test_invalid_manifest_and_duplicate_paths_are_not_complete(self):
        with self.assertRaises(ValueError):integrity.verify_manifest(self.root,{'total':0,'pages':{}})
        image=self.root/'one.png';Image.new('RGB',(2,2)).save(image)
        good,errors=integrity.verify_manifest(self.root,{'total':2,'pages':{'1':{'file':'one.png'},'2':{'file':'one.png'}}})
        self.assertEqual(good,{})
        self.assertEqual(set(errors),{'1','2'})

    def test_report_includes_unmapped_legacy_directory(self):
        folder=self.root/'unknown-gallery';folder.mkdir()
        Image.new('RGB',(2,2)).save(folder/'name.png')
        report=verification.check_directory(self.root)
        self.assertEqual(report[0]['status'],'unmapped')

    def test_runtime_log_level_can_be_enabled_again(self):
        from xeHentai.util.logger import Logger
        logger=Logger();logger.set_level(3)
        logger.set_level(0)
        with patch.object(logger,'log') as log:
            logger.info('enabled');logger.debug('debug enabled')
        self.assertEqual(log.call_count,2)

    def test_file_log_has_error_level_for_batch_detection(self):
        from xeHentai.util.logger import Logger
        logger=Logger();file=self.root/'task.log';logger.set_logfile(str(file))
        try:logger.error('simulated failure')
        finally:logger.cleanup()
        self.assertIn('ERROR -',file.read_text(encoding='utf-8'))

    def test_duplicate_page_is_not_enqueued_twice(self):
        task=self.task()
        url='https://example.com/'+'a'*40+'-100-20-30-png'
        page='https://e-hentai.org/s/abcdef1234/123-1'
        task.put_img_queue(url,page,'source.png');task.put_img_queue(url,page,'source.png')
        self.assertEqual(task.img_q.qsize(),1)

    def test_queued_task_refreshes_cache_after_wait(self):
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_SCAN_IMG,TASK_STATE_FINISHED
        first=self.task(total=1);later=self.task(total=1);later.state=TASK_STATE_SCAN_IMG
        with patch.object(xeHentai,'load_session',return_value=None):engine=xeHentai()
        engine._all_tasks[later.guid]=later
        engine._all_threads[TASK_STATE_SCAN_IMG]=[SimpleNamespace(join=lambda:self.record(first,1))]
        with patch.object(engine,'_get_httpreq',return_value=SimpleNamespace()), \
             patch('requests.Session',side_effect=AssertionError('network')):
            engine._do_task(later.guid)
        self.assertEqual(later.state,TASK_STATE_FINISHED)

    def test_sparse_rpc_configuration_update(self):
        from xeHentai.core import xeHentai
        from xeHentai.rpc import xeHentaiRPCExtended
        with patch.object(xeHentai,'load_session',return_value=None):engine=xeHentai()
        engine.cfg['log_path']=str(self.root/'rpc-config.log')
        try:
            rpc=xeHentaiRPCExtended(engine,None)
            code,config=rpc.update_config(image_format='png')
            self.assertEqual(code,0);self.assertEqual(config['image_format'],'png')
        finally:engine.logger.cleanup()

    def test_atomic_manifest_writers_do_not_share_temporary_file(self):
        from concurrent.futures import ThreadPoolExecutor
        path=self.root/'concurrent.json'
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda n:integrity.atomic_json(path,{'value':n}),range(20)))
        self.assertIn(json.loads(path.read_text())['value'],range(20))
        self.assertEqual(list(self.root.glob('*.tmp')),[])

    def test_incompatible_update_cannot_disable_extensions(self):
        import zipfile
        from hashlib import sha256
        from xeHentai.updater.archive import stage, POINTER
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as archive:
            archive.writestr('old/xeHentai/task.py','old code')
        data=buffer.getvalue()
        info=SimpleNamespace(update_id='999.0.0',sha256=sha256(data).hexdigest())
        with self.assertRaisesRegex(ValueError,'verification extensions'):
            stage(data,info,self.root)
        self.assertFalse((self.root/POINTER).exists())
        self.assertFalse(list(self.root.glob('.xeh-update-*.zip')))

    def test_offline_mode_does_not_require_cookie_file(self):
        from xeHentai.cli import parse_opt
        with patch.object(sys,'argv',['xeH.py','--check-only','--cookie-file','missing-cookie-file.txt']):
            self.assertIsNone(parse_opt().cookie)

    def test_rpc_pause_resume_preserves_task_controls(self):
        from xeHentai.core import xeHentai
        from xeHentai.const import TASK_STATE_DOWNLOAD,TASK_STATE_PAUSED,TASK_STATE_WAITING
        task=self.task();task.state=TASK_STATE_DOWNLOAD
        with patch.object(xeHentai,'load_session',return_value=None):engine=xeHentai()
        engine._all_tasks[task.guid]=task
        self.assertEqual(engine.pause_task(task.guid)[0],0)
        self.assertEqual(task.state,TASK_STATE_PAUSED)
        self.assertEqual(engine.resume_task(task.guid)[0],0)
        self.assertEqual(task.state,TASK_STATE_WAITING)

    def test_existing_cli_options_and_false(self):
        from xeHentai.cli import parse_opt
        with patch.object(sys,'argv',['xeH.py','-i','-o','-j','False','-r','False','-a','False',
             '--rpc-port','8010','--rpc-open-browser','False','--image-format','png']):
            args=parse_opt()
        self.assertTrue(args.interactive);self.assertTrue(args.download_ori)
        self.assertFalse(args.make_archive);self.assertFalse(args.rename_ori)
        self.assertFalse(args.jpn_title);self.assertFalse(args.rpc_open_browser)
        self.assertEqual(args.rpc_port,8010)

    def test_offline_report_no_network(self):
        task=self.task(total=1);self.record(task,1)
        with patch('requests.Session',side_effect=AssertionError('network')):
            report=verification.check_directory(self.root)
        self.assertEqual(report[0]['status'],'passed')

    def test_cached_task_checks_only_its_final_files_once(self):
        task=self.task(total=2,original_backup_policy='always')
        self.record(task,1);self.record(task,2)
        for item in task._verification['pages'].values():
            (Path(task.get_fpath())/item['original']).unlink()
        other=self.root/'unrelated';other.mkdir()
        (other/'broken.png').write_bytes(b'bad')
        integrity.atomic_json(other/integrity.MANIFEST,dict(gid='999',total=1,pages={'1':{'file':'broken.png'}}))
        cached=self.task(total=2,original_backup_policy='always')
        self.assertEqual(cached._verifier.stats['checked'],2)
        self.assertEqual(cached.get_fid_unfinished(),[])
        rows=json.loads((self.root/'check_report.json').read_text(encoding='utf-8'))
        self.assertFalse(any(row.get('gid')=='999' for row in rows))

    def test_requested_original_check_is_not_silently_skipped(self):
        task=self.task(total=1,original_backup_policy='always');self.record(task,1)
        item=task._verification['pages']['1']
        (Path(task.get_fpath())/item['original']).write_bytes(b'broken backup')
        with self.assertRaisesRegex(ValueError,'originals failed validation'):
            self.task(total=1,original_backup_policy='always',verify_originals=True)

    def test_invalid_rpc_scheduling_does_not_poison_config(self):
        from xeHentai.core import xeHentai
        with patch.object(xeHentai,'load_session',return_value=None):engine=xeHentai()
        before=dict(engine.cfg)
        with self.assertRaises(ValueError):
            engine.update_config(verify_mode='serial',verify_cores=2)
        self.assertEqual(engine.cfg,before)

    def test_current_python_worker_construction(self):
        from xeHentai.worker import HttpWorker,Monitor,ArchiveWorker
        task=SimpleNamespace(guid='test'); logger=logging.getLogger('test')
        self.assertTrue(HttpWorker('test',Queue(),None,None,None,logger=logger).daemon)
        self.assertTrue(Monitor(None,None,logger,task).daemon)
        self.assertTrue(ArchiveWorker(logger,task).daemon)

    def test_original_resolution_does_not_reuse_preview(self):
        task=self.task(total=1);self.record(task,1)
        requested=self.task(total=1,download_ori=True)
        self.assertEqual(requested.get_fid_unfinished(),[1])

    def test_switch_back_to_original_without_network(self):
        task=self.task(total=1,image_format='webp');self.record(task,1)
        restored=self.task(total=1,image_format='original')
        self.assertEqual(restored._verification['pages']['1']['format'],'PNG')

    def test_interactive_original_options(self):
        from xeHentai.cli import interactive
        cfg={k:v for k,v in vars(config).items() if not k.startswith('_')}
        xe=SimpleNamespace(has_login=True,cfg=cfg)
        # URL, original resolution, proxy, directory, original filename, ZIP,
        # Japanese title, selected range.
        with patch('builtins.input',side_effect=['https://e-hentai.org/g/123/abcdef1234/',
                  'y','',str(self.root),'y','y','n','1-2']):
            result=interactive(xe)
        self.assertTrue(result['download_ori']);self.assertTrue(result['rename_ori'])
        self.assertTrue(result['make_archive']);self.assertFalse(result['jpn_title'])
        self.assertEqual(result['download_range'],[(1,2)])

    def test_rpc_server_real_local_request(self):
        import time
        import requests
        from xeHentai.core import xeHentai
        from xeHentai.rpc import RPCServer
        from xeHentai.util.logger import Logger
        # Constructor can load local session; don't print or inspect credentials.
        with patch.object(xeHentai,'load_session',return_value=None):
            engine=xeHentai()
        server=RPCServer(engine,('127.0.0.1',0),open_browser=False,logger=Logger())
        stop=[False];server._exit=lambda unused:stop[0]
        server.start()
        try:
            deadline=time.monotonic()+5
            while server.server is None and time.monotonic()<deadline: time.sleep(.01)
            self.assertIsNotNone(server.server)
            url='http://127.0.0.1:%d/jsonrpc'%server.server.server_address[1]
            response=requests.post(url,json={'jsonrpc':'2.0','id':1,'method':'xeH.getInfo','params':[[],{}]},timeout=3)
            self.assertEqual(response.status_code,200)
            self.assertIn('result',response.json())
        finally:
            stop[0]=True
            if server.server:
                try: requests.options(url,timeout=1)
                except requests.RequestException: pass
                server.join(timeout=3)
                server.server.server_close()


if __name__ == '__main__': unittest.main()
