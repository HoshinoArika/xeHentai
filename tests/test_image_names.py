from tests.manifest_test_support import read_manifest_json
import hashlib
import json
import logging
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import config, integrity, verification, image_names as names
from xeHentai.check_engine import VerificationSession
from xeHentai.task import Task

REPO=Path(__file__).resolve().parents[1]


class ImageNameTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.tasks=[]
        self.log=logging.getLogger('image-names-tests')

    def tearDown(self):
        for task in self.tasks:
            if hasattr(task,'_verifier'):task._verifier.close()
        self.tmp.cleanup()

    def task(self,total=12,**overrides):
        opts={k:v for k,v in vars(config).items() if not k.startswith('_')}
        opts.update(dir=str(self.root),**overrides)
        task=Task('https://exhentai.org/g/9000050/abcdef1234/',opts,self.log)
        task.meta=dict(title='gallery',total=total,finished=0,gjname='',gnname='gallery')
        task._monitor=SimpleNamespace(_exit=lambda unused:False)
        task.img_q=Queue();task.page_q=Queue()
        self.tasks.append(task)
        task.scan_downloaded()
        return task

    def record(self,task,page,source,fmt='PNG'):
        path=Path(verification.raw_path(task,page))
        Image.new('RGB',(21+page,30),(page*13%256,30,70)).save(path,format=fmt)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        task.renamed_map[page]=source
        task.set_fid_finished(page)
        return digest

    def fixture(self,folder=None,total=3):
        folder=folder or self.root/'fixture';folder.mkdir(parents=True)
        pages={}
        for page in range(1,total+1):
            p=folder/('%06d.png'%page)
            Image.new('RGB',(page+16,19),(20,page*30,50)).save(p)
            pages[str(page)]=dict(integrity.inspect_image(p),file=p.name,source_name='cover.png' if page==1 else str(page)+'.png')
        data=dict(gid='9000050',total=total,pages=pages)
        integrity.atomic_json(folder/integrity.MANIFEST,data)
        return folder,data

    def opts(self,**kw):
        return dict(image_name_mode='id-index-original',check_image_names=True,rename_existing_images=True,
                    image_index_width=6,name_truncate=True,path_max_utf16_units=1000,**kw)

    def test_defaults_and_explicit_mode_overrides_legacy(self):
        self.assertFalse(config.check_image_names)
        self.assertTrue(config.rename_existing_images)
        self.assertIsNone(config.image_name_mode)
        self.assertEqual(names.settings({'rename_ori':True})[0],'original')
        self.assertEqual(names.settings(dict(rename_ori=True,image_name_mode='page'))[0],'page')
        for opts in ({'image_index_width':0},{'image_index_width':19},{'check_image_names':'True'},
                     {'image_name_mode':'bad'},{'verify_images':False,'image_name_mode':'id-index-original'}):
            with self.assertRaises(ValueError):names.settings(opts)

    def test_page_identity_order_mixed_formats_out_of_order_and_range(self):
        task=self.task(image_name_mode='id-index-original',download_range=[(1,2),(9,12)])
        expected={}
        for page,source,fmt in ((10,'1.jpg','JPEG'),(2,'010.webp','WEBP'),(1,'封面.png','PNG'),(12,'duplicate.png','PNG'),(9,'1.png','PNG'),(11,'duplicate.png','PNG')):
            expected[page]=self.record(task,page,source,fmt)
        task.rename_fname()
        pages=task._verification['pages'];folder=Path(task.get_fpath())
        self.assertEqual([int(key) for key in sorted(pages,key=lambda key:pages[key]['file'])],[1,2,9,10,11,12])
        for key,item in pages.items():
            self.assertTrue(item['file'].startswith('9000050_%06d_'%int(key)))
            self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),expected[int(key)])
        self.assertTrue(pages['2']['file'].endswith('010.webp'))
        self.assertFalse(task._verification['complete'])
        archive=task.make_archive(remove=False)
        self.assertEqual(integrity.check_zip(Path(archive))['status'],'partial')

    def test_existing_inspection_disabled_still_reuses_numbered_images(self):
        first=self.task(total=1);digest=self.record(first,1,'remote.png')
        with patch('xeHentai.image_names.migrate',side_effect=AssertionError('filename inspection must be off')):
            second=self.task(total=1,image_name_mode='id-index-original')
        self.assertEqual(second.get_fid_unfinished(),[])
        self.assertEqual(second.renamed_map[1],'000001.png')
        self.assertEqual(second._verification['pages']['1']['sha256'],digest)

    def test_existing_audit_only_then_migrate_then_idempotent(self):
        first=self.task(total=2)
        hashes=[self.record(first,n,'file%d.png'%n) for n in (1,2)]
        second=self.task(total=2,image_name_mode='id-index-original',check_image_names=True,rename_existing_images=False)
        self.assertEqual(second._verification['image_naming']['pending'],2)
        self.assertEqual(second.renamed_map[1],'000001.png')
        third=self.task(total=2,image_name_mode='id-index-original',check_image_names=True)
        self.assertEqual(third._verification['image_naming']['renamed'],2)
        fourth=self.task(total=2,image_name_mode='id-index-original',check_image_names=True)
        self.assertEqual(fourth._verification['image_naming']['matched'],2)
        self.assertEqual(fourth._verification['image_naming']['renamed'],0)
        self.assertEqual(fourth._verifier.stats['checked'],2)
        for n in (1,2):
            self.assertEqual(fourth.renamed_map[n],'9000050_%06d_file%d.png'%(n,n))
            self.assertEqual(fourth._verification['pages'][str(n)]['sha256'],hashes[n-1])

    def test_legacy_numbered_adoption_and_unmapped_refusal(self):
        folder=self.root/'gallery';folder.mkdir()
        Image.new('RGB',(20,20)).save(folder/'01.png')
        task=self.task(total=1,image_name_mode='id-index-original',check_image_names=True)
        item=task._verification['pages']['1']
        self.assertEqual(item['file'],'9000050_000001_01.png')
        self.assertEqual(item['source_name_origin'],'local-fallback')
        self.assertEqual(item['source_name'],'01.png')
        other=self.root/'ambiguous';other.mkdir()
        Image.new('RGB',(20,20)).save(other/'unknown.png')
        self.assertEqual(integrity.legacy_pages(other,1),{})

    def test_unknown_original_filename_without_manifest_is_not_guessed(self):
        folder=self.root/'gallery';folder.mkdir()
        Image.new('RGB',(20,20)).save(folder/'some-original.png')
        before=(folder/'some-original.png').read_bytes()
        with self.assertRaisesRegex(ValueError,'explicit page mapping'):
            self.task(total=1,image_name_mode='id-index-original',check_image_names=True)
        self.assertEqual((folder/'some-original.png').read_bytes(),before)
        self.assertEqual(list(folder.glob('9000050_*')),[])

    def test_long_utf8_name_protects_prefix_extension_and_full_original(self):
        original='日本語😀'*100+'.webp'
        result=names.render(self.root,'9000050',10,100,original,'.webp',self.opts())
        self.assertTrue(result.startswith('9000050_000010_'))
        self.assertTrue(result.endswith('….webp'))
        self.assertLessEqual(len(result.encode('utf-8')),240)
        self.assertNotIn('/',names.render(self.root,'9000050',1,1,'../../CON.png','.png',self.opts()))
        with self.assertRaises(ValueError):names.render(self.root,'9000050',1,1,original,'.webp',{'image_name_mode':'id-index-original'})

    def test_width_never_smaller_than_total_digits(self):
        opts=self.opts();opts['image_index_width']=1
        values=[names.render(self.root,'9000050',p,100,'x.png','.png',opts) for p in (1,2,10,100)]
        self.assertEqual(values,sorted(values))
        self.assertIn('_001_',values[0]);self.assertIn('_100_',values[-1])

    def test_no_double_prefix_without_historic_source_name(self):
        item={'file':'9000050_000001_cover.png'}
        original,origin=names.source_name(item,'9000050',1)
        self.assertEqual((original,origin),('cover.png','local-fallback'))
        self.assertEqual(names.render(self.root,'9000050',1,1,original,'.png',self.opts()),item['file'])

    def test_external_target_conflict_is_preflighted_without_any_move(self):
        folder,data=self.fixture()
        target=folder/'9000050_000002_2.png';target.write_bytes(b'not-owned')
        before={p.name:p.read_bytes() for p in folder.glob('*.png')}
        with VerificationSession(self.opts()) as session:
            good,_=integrity.verify_manifest(folder,data,session)
            with self.assertRaises(FileExistsError):names.migrate(folder,data,good,self.opts(),session,self.log)
        self.assertEqual(before,{p.name:p.read_bytes() for p in folder.glob('*.png')})
        self.assertFalse((folder/names.JOURNAL).exists())

    def test_cancellation_in_stage_and_commit_then_resume_even_with_switch_off(self):
        for stop in (1,4,6):
            with self.subTest(after_move=stop):
                folder,data=self.fixture(self.root/str(stop))
                # Force a real naming cycle to retain both legacy transaction phases.
                for key,item in data['pages'].items():item['source_name']='%06d.png'%(int(key)%3+1)
                cyclic=self.opts();cyclic['image_name_mode']='original'
                expected={key:item['sha256'] for key,item in data['pages'].items()}
                with VerificationSession(self.opts()) as session:
                    good,_=integrity.verify_manifest(folder,data,session)
                    real=names._move;count=0
                    def interrupted(*args):
                        nonlocal count
                        real(*args);count+=1
                        if count==stop:
                            session.request_cancel()
                            raise InterruptedError('injected migration cancel')
                    with patch.object(names,'_move',interrupted):
                        with self.assertRaises(InterruptedError):names.migrate(folder,data,good,cyclic,session,self.log)
                self.assertTrue((folder/names.JOURNAL).exists())
                saved=read_manifest_json(folder/integrity.MANIFEST)
                with VerificationSession(self.opts()) as restarted:
                    self.assertTrue(names.recover(folder,saved,restarted,self.log))
                    good,errors=integrity.verify_manifest(folder,saved,restarted)
                self.assertEqual(errors,{})
                self.assertEqual({key:item['sha256'] for key,item in good.items()},expected)
                self.assertFalse((folder/names.JOURNAL).exists())
                self.assertEqual(list(folder.glob('.xeh-rename-*')),[])

    def test_cancel_after_manifest_commit_before_journal_cleanup_is_repeatable(self):
        folder,data=self.fixture(total=1)
        with VerificationSession(self.opts()) as session:
            good,_=integrity.verify_manifest(folder,data,session)
            real=Path.unlink
            def fail(path,*a,**kw):
                if path.name==names.JOURNAL:raise InterruptedError('after directory cleanup')
                return real(path,*a,**kw)
            with patch.object(Path,'unlink',fail):
                with self.assertRaises(InterruptedError):names.migrate(folder,data,good,self.opts(),session,self.log)
        saved=read_manifest_json(folder/integrity.MANIFEST)
        with VerificationSession(self.opts()) as session:names.recover(folder,saved,session,self.log)
        self.assertFalse((folder/names.JOURNAL).exists())

    def test_swapped_original_names_are_staged_without_overwrite(self):
        folder,data=self.fixture(total=2)
        data['pages']['1']['source_name']='000002.png'
        data['pages']['2']['source_name']='000001.png'
        opts=self.opts();opts['image_name_mode']='original'
        with VerificationSession(opts) as session:
            good,_=integrity.verify_manifest(folder,data,session)
            names.migrate(folder,data,good,opts,session,self.log)
        for key,item in data['pages'].items():
            self.assertEqual(integrity.inspect_image(folder/item['file'])['sha256'],item['sha256'])
        self.assertEqual(data['pages']['1']['file'],'000002.png')

    def test_corrupt_page_not_renamed_and_no_network(self):
        folder,data=self.fixture()
        (folder/data['pages']['2']['file']).write_bytes(b'broken')
        with patch('requests.sessions.Session.request',side_effect=AssertionError('network')):
            rows=names.migrate_directory(self.root,self.opts(),self.log)
        self.assertEqual(rows[0]['status'],'failed')
        self.assertEqual(rows[0]['naming']['renamed'],2)
        saved=read_manifest_json(folder/integrity.MANIFEST)
        self.assertEqual(saved['pages']['2']['file'],'000002.png')
        self.assertEqual((folder/'000002.png').read_bytes(),b'broken')

    def test_preview_reads_no_images_and_migration_explicit_original_entry(self):
        folder,data=self.fixture()
        # Never let a child CLI rotate the user's runtime/runs or load their profile.
        profile=self.root/'isolated.py'
        profile.write_text("CONFIG={'advanced':{'runtime_enabled':False}}",encoding='utf-8')
        def invoke(*extra):
            return subprocess.run([sys.executable,str(REPO/'xeH.py'),'--config',str(profile),'-d',str(self.root),'--image-name-mode','id-index-original',
                '--auto-update','off','--cookie-file',str(self.root/'MISSING_COOKIE'),'--urls-file',str(self.root/'MISSING_URLS'),
                '--path-max-utf16-units','1000',*extra],capture_output=True,text=True,encoding='utf-8',cwd=self.root,
                env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1'),timeout=20)
        with patch('PIL.Image.open',side_effect=AssertionError('preview cannot decode')):
            rows=names.preview_directory(self.root,self.opts())
        self.assertFalse(rows[0]['validated'])
        preview=invoke('--preview-image-names')
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertIn('9000050_000001_cover.png',preview.stdout)
        denied=invoke('--rename-existing')
        self.assertEqual(denied.returncode,2)
        migrated=invoke('--rename-existing','--check-image-names','True')
        self.assertEqual(migrated.returncode,0,migrated.stdout+migrated.stderr)
        self.assertTrue((folder/'9000050_000001_cover.png').exists())
        checked=read_manifest_json(folder/integrity.MANIFEST)
        self.assertEqual(checked['pages']['1']['sha256'],data['pages']['1']['sha256'])

    def test_conversion_and_repair_keep_naming_and_source_name(self):
        first=self.task(total=1,image_name_mode='id-index-original',image_format='webp')
        self.record(first,1,'remote.png')
        p=Path(first.get_fpath())/first.renamed_map[1]
        self.assertEqual(p.name,'9000050_000001_remote.webp')
        p.write_bytes(b'broken')
        recovered=self.task(total=1,image_name_mode='id-index-original',image_format='original',check_image_names=True)
        self.assertEqual(recovered.renamed_map[1],'9000050_000001_remote.png')
        self.assertEqual(recovered._verification['pages']['1']['source_name'],'remote.png')


    def test_real_original_entry_cancel_during_rename_then_restart_without_image_requests(self):
        folder,data=self.fixture()
        # Start a real CLI process; only the gallery metadata response is synthetic.
        # All image/unrecognized HTTP fails closed, including on the restarted run.
        wrapper=self.root/'guarded_entry.py'
        source=r'''import os,sys,time,json,re,runpy,_thread
from pathlib import Path
import requests
TRACE=Path(__file__).with_name('http_trace.txt')
def request(self,method,url,**kw):
    with TRACE.open('a',encoding='utf-8') as log:log.write(url+'\n')
    if not re.fullmatch(r'https://exhentai.org/g/9000050/abcdef1234/+',url):raise AssertionError('forbidden HTTP: '+url)
    r=requests.Response();r.status_code=200;r.url=url;r.encoding='utf-8'
    r._content=b'<h1 id="gn">fixture</h1><h1 id="gj">fixture</h1><td>Length:</td><td class="gdt2">3 pages</td>Showing 1 - 3 of 3 images'
    return r
requests.sessions.Session.request=request
from xeHentai.core import xeHentai
xeHentai.load_session=lambda self:(0,None)
from xeHentai import image_names
real=image_names._move
triggered=False
def move(*a,**kw):
    global triggered
    real(*a,**kw)
    if os.environ.get('INJECT_NAME_CANCEL')=='1' and not triggered:
        triggered=True;_thread.interrupt_main();deadline=time.monotonic()+8
        while not a[3]._cancel.is_set():
            if time.monotonic()>deadline:raise RuntimeError('CLI failed to cancel rename')
            time.sleep(.01)
        raise InterruptedError('injected after real rename')
image_names._move=move
assert requests.sessions.Session.request is request
if __name__=='__main__':runpy.run_path(ENTRY,run_name='__main__')
'''.replace('ENTRY',repr(str(REPO/'xeH.py')))
        compile(source,'guarded rename entry','exec');wrapper.write_text(source,encoding='utf-8')
        profile=self.root/'isolated.py'
        profile.write_text("CONFIG={'advanced':{'runtime_enabled':False}}",encoding='utf-8')
        args=[sys.executable,str(wrapper),'--config',str(profile),'-d',str(self.root),'--auto-update','off','--cookie','ipb_member_id=0; ipb_pass_hash=0; igneous=0','--image-name-mode','id-index-original',
              '--check-image-names','True','--path-max-utf16-units','1000','--logpath',str(self.root/'task.log'),
              'https://exhentai.org/g/9000050/abcdef1234/']
        def invoke(cancel):
            return subprocess.run(args,cwd=self.root,capture_output=True,text=True,encoding='utf-8',timeout=25,
                    env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1',INJECT_NAME_CANCEL=str(cancel)))
        cancelled=invoke(1)
        self.assertEqual(cancelled.returncode,130,cancelled.stdout+cancelled.stderr)
        self.assertTrue((folder/names.JOURNAL).exists())
        self.assertNotIn('Traceback',cancelled.stdout+cancelled.stderr)
        report=json.loads((self.root/'check_report.json').read_text(encoding='utf-8'))
        self.assertEqual(report[0]['status'],'interrupted')
        # Turn normal filename inspection off on restart: a pending transaction still recovers.
        args[args.index('--check-image-names')+1]='False'
        restarted=invoke(0)
        self.assertEqual(restarted.returncode,0,restarted.stdout+restarted.stderr)
        self.assertFalse((folder/names.JOURNAL).exists())
        saved=read_manifest_json(folder/integrity.MANIFEST)
        for key,item in saved['pages'].items():
            self.assertEqual(item['sha256'],data['pages'][key]['sha256'])
            self.assertTrue(item['file'].startswith('9000050_%06d_'%int(key)))
        self.assertEqual([url.rstrip('/') for url in (self.root/'http_trace.txt').read_text().splitlines()],['https://exhentai.org/g/9000050/abcdef1234']*2)
        self.assertEqual((self.root/'failed_urls.txt').read_text(),'')
        self.assertIn('程序循环已完成',restarted.stdout)
        self.assertNotIn('Traceback',restarted.stdout+restarted.stderr)
        artifact=os.environ.get('XEH_TEST_LOG_ARTIFACT_DIR')
        if artifact:
            dest=Path(artifact)/'cli_rename_cancel';dest.mkdir(parents=True,exist_ok=True)
            (dest/'cancel.console.log').write_text(cancelled.stdout+cancelled.stderr,encoding='utf-8')
            (dest/'restart.console.log').write_text(restarted.stdout+restarted.stderr,encoding='utf-8')
            (dest/'manifest.json').write_text(json.dumps(saved,ensure_ascii=False,indent=2),encoding='utf-8')
            (dest/'http_trace.txt').write_text((self.root/'http_trace.txt').read_text(),encoding='utf-8')

    def test_hash_mode_rename_does_not_claim_full_decode_on_resume(self):
        folder,data=self.fixture(total=1)
        opts=self.opts();opts['verify_level']='hash'
        with VerificationSession(opts) as session:
            good,_=integrity.verify_manifest(folder,data,session)
            names.migrate(folder,data,good,opts,session,self.log)
            moved=session.result(folder/data['pages']['1']['file'])
            self.assertFalse(moved['validation']['full'])

    def test_new_download_does_not_overwrite_unknown_prefixed_file(self):
        task=self.task(total=1,image_name_mode='id-index-original')
        target=Path(task.get_fpath())/'9000050_000001_remote.png'
        target.write_bytes(b'unknown external file')
        with self.assertRaises(FileExistsError):self.record(task,1,'remote.png')
        self.assertEqual(target.read_bytes(),b'unknown external file')

    def test_offline_unmapped_directory_reports_without_guessing(self):
        folder=self.root/'unmapped';folder.mkdir()
        p=folder/'original.png';Image.new('RGB',(20,20)).save(p)
        before=p.read_bytes()
        with patch('PIL.Image.open',side_effect=AssertionError('unmapped images cannot be decoded for guessed mapping')):
            rows=names.migrate_directory(self.root,self.opts(),self.log)
        self.assertEqual(rows[0]['status'],'unmapped')
        self.assertEqual(p.read_bytes(),before)

    def test_fallback_original_name_conversion_does_not_stack_prefix(self):
        first=self.task(total=1,image_name_mode='id-index-original')
        self.record(first,1,'remote.png')
        folder=Path(first.get_fpath());data=first._verification
        del data['pages']['1']['source_name']
        integrity.atomic_json(folder/integrity.MANIFEST,data)
        converted=self.task(total=1,image_name_mode='id-index-original',image_format='webp',check_image_names=True)
        self.assertEqual(converted.renamed_map[1],'9000050_000001_remote.webp')
        self.assertEqual(converted._verification['pages']['1']['source_name'],'remote.png')

    def test_completed_gallery_width_change_migrates_all_pages_consistently(self):
        first=self.task(total=2,image_name_mode='id-index-original',image_index_width=1)
        for n in (1,2):self.record(first,n,'original.png')
        second=self.task(total=2,image_name_mode='id-index-original',image_index_width=6,check_image_names=True)
        self.assertEqual(second.get_fid_unfinished(),[])
        self.assertEqual(second._verification['image_naming']['renamed'],2)
        self.assertEqual(sorted(second.renamed_map.values()),['9000050_000001_original.png','9000050_000002_original.png'])


class RealSMBNameTests(unittest.TestCase):
    def test_real_smb_original_cli_direct_rename_cancel_new_process(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('actual SMB not configured')
        fixture=ImageNameTests('test_real_original_entry_cancel_during_rename_then_restart_without_image_requests')
        with integrity.staging_directory(Path(parent),prefix='_direct-cli-restart-') as root:
            fixture.setUp()
            try:
                fixture.root=Path(root)
                fixture.test_real_original_entry_cancel_during_rename_then_restart_without_image_requests()
            finally:fixture.tearDown()

    def test_real_smb_migration_cancel_resume(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('real SMB not configured')
        fixture=ImageNameTests('test_cancellation_in_stage_and_commit_then_resume_even_with_switch_off')
        with integrity.staging_directory(Path(parent),prefix='_image-names-') as root:
            fixture.setUp()
            try:
                fixture.root=Path(root)
                fixture.test_cancellation_in_stage_and_commit_then_resume_even_with_switch_off()
            finally:fixture.tearDown()


if __name__=='__main__':unittest.main()
