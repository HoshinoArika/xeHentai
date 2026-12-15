"""Original startup automatically compacts only metadata, once per launcher run."""
import copy,hashlib,json,lzma,os,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from xeHentai import manifest as m,integrity,configuration,run_history
from tests import test_compact_manifest as manifest_fixtures

REPO=Path(__file__).resolve().parents[1]
class Log:
    def __init__(self):self.messages=[]
    def info(self,text,*args):self.messages.append(text%args if args else text)
    warning=info
    def stage(self,text):self.messages.append(text)

class StartupManifestTests(unittest.TestCase):
    def legacy(self,folder,gid='123'):
        folder.mkdir();data=manifest_fixtures.ManifestTests().fixture(folder,1);data['gid']=gid;data['metadata']['gid']=gid
        data['url']='https://example.test/g/'+gid+'/abcdef1234/';data['metadata']['url']=data['url']
        (folder/m.LEGACY).write_text(json.dumps(data),encoding='utf-8');return data
    def options(self,root,**extra):return dict(configuration.defaults(),dir=str(root),runtime_dir=str(root/'runtime'),**extra)

    def test_metadata_only_unlisted_compaction_and_zero_rewrite_for_current(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);legacy=root/'unlisted';self.legacy(legacy);current=root/'current';data=self.legacy(current,'124');m.save(current,data)
            new=current/m.NAME;before=(new.read_bytes(),new.stat().st_mtime_ns)
            with integrity.output_lock(root),patch('PIL.Image.open',side_effect=AssertionError('image read')),patch('requests.sessions.Session.request',side_effect=AssertionError('HTTP')),patch.object(m,'encode',wraps=m.encode) as encoder:
                result=m.automatic(root,self.options(root),Log())
            self.assertEqual(result['passed'],1);self.assertEqual(result['unchanged'],1);self.assertEqual(encoder.call_count,1)
            self.assertFalse((legacy/m.LEGACY).exists());self.assertEqual(before,(new.read_bytes(),new.stat().st_mtime_ns))

    def test_disabled_has_no_scan_or_writes(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder=root/'gallery';self.legacy(folder);before=(folder/m.LEGACY).read_bytes();log=Log()
            with patch.object(m,'_automatic_folders',side_effect=AssertionError('unwanted scan')):
                self.assertEqual(m.automatic(root,self.options(root,manifest_auto_compact=False),log)['status'],'disabled')
            self.assertEqual(before,(folder/m.LEGACY).read_bytes());self.assertFalse(log.messages)

    def test_pending_and_unknown_records_remain_unchanged(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);pending=root/'pending';data=self.legacy(pending);data['cleanup']={'pending':[{'page':'1'}]};(pending/m.LEGACY).write_text(json.dumps(data))
            unknown=root/'unknown';data=self.legacy(unknown,'124');data['custom_note']='keep';(unknown/m.LEGACY).write_text(json.dumps(data))
            before={p:p.read_bytes() for p in (pending/m.LEGACY,unknown/m.LEGACY)}
            with integrity.output_lock(root):result=m.automatic(root,self.options(root),Log())
            self.assertEqual(result['deferred'],1);self.assertEqual(result['failed'],1)
            for path,raw in before.items():self.assertEqual(path.read_bytes(),raw);self.assertFalse((path.parent/m.NAME).exists())

    def test_once_per_run_marker_is_temporary_and_new_run_scans_again(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);self.legacy(root/'first');base=self.options(root);options=dict(base)
            with run_history.operation(options,'download') as run:
                with integrity.output_lock(root),patch.object(m,'_automatic_folders',wraps=m._automatic_folders) as scan:
                    m.automatic(root,options,Log());self.legacy(root/'later','124')
                    self.assertEqual(m.automatic(root,options,Log())['status'],'already-checked');self.assertEqual(scan.call_count,1)
                self.assertTrue((run.path/'work'/m.AUTO_MARKER).exists());work=run.path/'work'
            self.assertFalse(work.exists());self.assertTrue((root/'later'/m.LEGACY).exists())
            with run_history.operation(dict(base),'download') as run:
                with integrity.output_lock(root):m.automatic(root,run.options,Log())
            self.assertFalse((root/'later'/m.LEGACY).exists())

    def test_cancel_after_publication_does_not_mark_run_done_and_restarts(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);self.legacy(root/'gallery');options=self.options(root);real=m.atomic_bytes;interrupted=False
            with run_history.operation(options,'download') as run:
                def cancel(path,raw):
                    nonlocal interrupted
                    real(path,raw)
                    if path.name==m.NAME and not interrupted:interrupted=True;raise KeyboardInterrupt()
                with integrity.output_lock(root),patch.object(m,'atomic_bytes',side_effect=cancel):
                    with self.assertRaises(KeyboardInterrupt):m.automatic(root,options,Log())
                self.assertFalse((run.path/'work'/m.AUTO_MARKER).exists())
                with integrity.output_lock(root):result=m.automatic(root,options,Log())
                self.assertEqual(result['passed'],1);self.assertFalse((root/'gallery'/m.MIGRATION).exists())

    def test_heartbeat_during_directory_wait_stops_before_return(self):
        from xeHentai.filesystem_progress import StageProgress
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);event=threading.Event();log=Log();real=StageProgress.emit
            def emit(progress):real(progress);event.set()
            def waiting(*args):self.assertTrue(event.wait(2));return [],[]
            with integrity.output_lock(root),patch.object(StageProgress,'emit',emit),patch.object(m,'_automatic_folders',side_effect=waiting):
                m.automatic(root,self.options(root,verify_progress_interval_seconds=.01),log)
            self.assertTrue(any('进度' in text for text in log.messages));count=len(log.messages);time.sleep(.03);self.assertEqual(count,len(log.messages))

    def test_runtime_history_is_not_scanned(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);self.legacy(root/'gallery');runtime=root/'runtime';runtime.mkdir();self.legacy(runtime/'history','124')
            with integrity.output_lock(root):result=m.automatic(root,self.options(root),Log())
            self.assertEqual(result['passed'],1);self.assertTrue((runtime/'history'/m.LEGACY).exists())

    def native(self,root):
        folder=root/'not-in-url-list';data=self.legacy(folder);images={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.glob('*.png')}
        with tempfile.TemporaryDirectory(prefix='startup-control-') as value:
            control=Path(value);profile=control/'config.py';profile.write_text('CONFIG='+repr(dict(paths=dict(dir=str(root),runtime_dir=str(control/'runtime')),advanced=dict(auto_update='off'))))
            wrapper=control/'entry.py';guard="""import runpy,requests,socket
from PIL import Image

def denied(*a,**kw):raise AssertionError('HTTP/image access forbidden')
requests.sessions.Session.request=denied
socket.socket.connect=denied
Image.open=denied
AUDIT_HTTP_BLOCKED=True
assert AUDIT_HTTP_BLOCKED
if __name__=='__main__':runpy.run_path(ENTRY,run_name='__main__')
""".replace('ENTRY',repr(str(REPO/'xeH.py')))
            compile(guard,'metadata-only startup guard','exec');wrapper.write_text(guard,encoding='utf-8')
            result=subprocess.run([sys.executable,str(wrapper),'--config',str(profile),'invalid-gallery-url'],cwd=control,env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1'),capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr);self.assertIn('启动清单检查完成',result.stdout)
            self.assertTrue((folder/m.NAME).exists());self.assertFalse((folder/m.LEGACY).exists());self.assertFalse(any((control/'runtime').glob('runs/*/work')))
            for name,sha in images.items():self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),sha)
    def test_original_cli_unlisted_manifest_without_manual_command_or_image_reads(self):
        with tempfile.TemporaryDirectory() as value:self.native(Path(value))
    def test_smb_original_cli_auto_compacts_without_images_or_http(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('actual SMB not provided')
        with integrity.staging_directory(Path(parent),prefix='_startup-contract-') as value:
            root=Path(value);self.assertEqual(root.resolve().parent,Path(parent).resolve());self.native(root)

    def test_malformed_records_warn_and_continue_without_writes(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);source=self.legacy(root/'source');payload=m.pack(source)
            bad=[]
            for n,mutate in enumerate((lambda d:d.update(m='broken'),lambda d:d.update(p=[]),lambda d:d.update(d=[]))):
                folder=root/('bad%d'%n);folder.mkdir();data=copy.deepcopy(payload);mutate(data)
                file=folder/m.NAME;file.write_bytes(lzma.compress(json.dumps(data).encode()));bad.append((file,file.read_bytes(),file.stat().st_mtime_ns))
            folder=root/'bad-legacy';data=self.legacy(folder,'124');data['pages']=[];file=folder/m.LEGACY;file.write_text(json.dumps(data));bad.append((file,file.read_bytes(),file.stat().st_mtime_ns))
            folders=[p.parent for p,_,_ in bad]+[root/'source'];log=Log()
            with integrity.output_lock(root),patch.object(m,'_automatic_folders',return_value=(folders,[])),patch('PIL.Image.open',side_effect=AssertionError('image read')),patch('requests.sessions.Session.request',side_effect=AssertionError('HTTP')):
                result=m.automatic(root,self.options(root),log)
            self.assertEqual(result['failed'],len(bad));self.assertEqual(result['passed'],1)
            for file,raw,mtime in bad:self.assertEqual((file.read_bytes(),file.stat().st_mtime_ns),(raw,mtime))
            self.assertTrue((root/'source'/m.NAME).exists());self.assertEqual(sum('原文件保留' in text for text in log.messages),len(bad))

    def test_published_migration_recovers_without_rewriting_or_encoding(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder=root/'gallery';self.legacy(folder);real=m.atomic_bytes
            def cancel(path,raw):
                real(path,raw)
                if path.name==m.NAME:raise KeyboardInterrupt()
            with integrity.output_lock(root),patch.object(m,'atomic_bytes',side_effect=cancel):
                with self.assertRaises(KeyboardInterrupt):m.automatic(root,self.options(root),Log())
            file=folder/m.NAME;before=(file.read_bytes(),file.stat().st_mtime_ns)
            with integrity.output_lock(root),patch.object(m,'encode',side_effect=AssertionError('published snapshot must not be recompressed')),patch.object(m,'atomic_bytes',side_effect=AssertionError('published snapshot must not be rewritten')):
                result=m.automatic(root,self.options(root),Log())
            self.assertEqual(result['passed'],1);self.assertEqual((file.read_bytes(),file.stat().st_mtime_ns),before)
            self.assertFalse((folder/m.LEGACY).exists());self.assertFalse((folder/m.MIGRATION).exists())

    def native_cancel_recovery(self,root,boundary,storage):
        folder=root/'gallery';folder.mkdir();data=manifest_fixtures.ManifestTests().fixture(folder,3)
        (folder/m.LEGACY).write_text(json.dumps(data),encoding='utf-8')
        expected={row['file']:row['sha256'] for row in data['pages'].values()}
        with tempfile.TemporaryDirectory(prefix='startup-recovery-control-') as value:
            control=Path(value);runtime=control/'runtime';profile=control/'config.py'
            profile.write_text('CONFIG='+repr(dict(paths=dict(dir=str(root),runtime_dir=str(runtime)),verification=dict(verify_level='full',verify_mode='parallel',verify_cores=2),advanced=dict(auto_update='off'))),encoding='utf-8')
            rows=[]
            def invoke(mode):
                guard=r"""import runpy,requests,socket
from pathlib import Path
from PIL import Image

def denied(*a,**kw):raise AssertionError('website access forbidden')
requests.sessions.Session.request=denied
socket.socket.connect=denied
if MODE.startswith('startup'):Image.open=denied
AUDIT_HTTP_BLOCKED=True
assert requests.sessions.Session.request is denied and socket.socket.connect is denied
if MODE=='startup-cancel':
 from xeHentai import manifest as m
 original=m.atomic_bytes
 def interrupted(path,raw):
  if path.name==m.NAME and BOUNDARY=='before-new':raise KeyboardInterrupt()
  original(path,raw)
  if path.name==m.NAME and BOUNDARY=='after-new':raise KeyboardInterrupt()
 m.atomic_bytes=interrupted
if MODE=='check-cancel':
 from xeHentai.check_engine import VerificationSession
 original_jobs=VerificationSession._run_jobs
 def interrupted(self,jobs,error):
  original_jobs(self,dict(list(jobs.items())[:1]),error)
  raise KeyboardInterrupt()
 VerificationSession._run_jobs=interrupted
if __name__=='__main__':runpy.run_path(ENTRY,run_name='__main__')
""".replace('MODE',repr(mode)).replace('BOUNDARY',repr(boundary)).replace('ENTRY',repr(str(REPO/'xeH.py')))
                compile(guard,'startup and full guarded recovery','exec');wrapper=control/'entry.py';wrapper.write_text(guard,encoding='utf-8')
                args=['invalid-gallery-url'] if mode.startswith('startup') else ['--check-only']
                result=subprocess.run([sys.executable,str(wrapper),'--config',str(profile),*args],cwd=control,env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1'),capture_output=True,text=True,encoding='utf-8',timeout=35)
                text=result.stdout+result.stderr;self.assertNotIn('Traceback',text,text);rows.append(dict(mode=mode,exit=result.returncode,console=text))
                self.assertFalse(list(runtime.glob('runs/*/work')))
                return result
            def timing():
                file=max(runtime.glob('runs/*/check_timing.json'),key=lambda p:p.stat().st_mtime_ns)
                return json.loads(file.read_text())
            self.assertEqual(invoke('startup-cancel').returncode,130)
            self.assertTrue((folder/m.MIGRATION).exists());self.assertTrue((folder/m.LEGACY).exists())
            self.assertNotIn('启动清单检查完成',rows[-1]['console'])
            published=folder/m.NAME;before=(published.read_bytes(),published.stat().st_mtime_ns) if published.exists() else None
            self.assertEqual(invoke('startup-recover').returncode,1)
            self.assertFalse((folder/m.LEGACY).exists());self.assertFalse((folder/m.MIGRATION).exists())
            if before:self.assertEqual((published.read_bytes(),published.stat().st_mtime_ns),before)
            before=(published.read_bytes(),published.stat().st_mtime_ns)
            self.assertEqual(invoke('startup-again').returncode,1)
            self.assertEqual((published.read_bytes(),published.stat().st_mtime_ns),before)
            text=rows[-1]['console'];end=text.index('启动清单检查完成')
            self.assertLess(end,text.index('invalid-gallery-url'));self.assertNotIn('启动清单检查进度',text[end:])
            self.assertEqual(invoke('check-cancel').returncode,130)
            checkpoint=folder/'.xeh-check-cache.json';cached=(checkpoint.read_bytes(),checkpoint.stat().st_mtime_ns)
            self.assertEqual(len(json.loads(cached[0])['interrupted']['files']),1)
            before=(published.read_bytes(),published.stat().st_mtime_ns)
            self.assertEqual(invoke('startup-with-checkpoint').returncode,1)
            self.assertEqual((published.read_bytes(),published.stat().st_mtime_ns),before)
            self.assertEqual((checkpoint.read_bytes(),checkpoint.stat().st_mtime_ns),cached)
            self.assertEqual(invoke('check-resume').returncode,0);resumed=timing()
            self.assertEqual((resumed['resumed'],resumed['checked']),(1,2))
            self.assertEqual(invoke('check-next-full').returncode,0);again=timing()
            self.assertEqual((again['resumed'],again['checked']),(0,3))
            for name,digest in expected.items():self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest)
            artifact=os.environ.get('XEH_TEST_MANIFEST_ARTIFACT_DIR')
            if artifact:
                target=Path(artifact)/(storage+'-'+boundary);target.mkdir(parents=True,exist_ok=True)
                for n,row in enumerate(rows):
                    (target/('%02d-%s.log'%(n,row['mode']))).write_text(row.pop('console'),encoding='utf-8')
                (target/'result.json').write_text(json.dumps(dict(storage=storage,boundary=boundary,steps=rows,full_after_resume=resumed,full_next_run=again,hashes_unchanged=True,real_http=0),indent=2),encoding='utf-8')

    def test_original_startup_cancel_new_process_and_full_resume(self):
        for boundary in ('before-new','after-new'):
            with tempfile.TemporaryDirectory() as value:self.native_cancel_recovery(Path(value),boundary,'local')

    def test_smb_original_startup_cancel_new_process_and_full_resume(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('actual SMB not provided')
        for boundary in ('before-new','after-new'):
            with integrity.staging_directory(Path(parent),prefix='_startup-recovery-') as value:
                root=Path(value);self.assertEqual(root.resolve().parent,Path(parent).resolve());self.native_cancel_recovery(root,boundary,'SMB')

    def test_corrupt_unrelated_compact_manifest_does_not_block_normal_local_reuse(self):
        from tests.test_local_priority import LocalPriorityTests
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);helper=LocalPriorityTests();folder,hashes=helper.fixture(root)
            corrupt=root/'unrelated';corrupt.mkdir();payload={'v':1,'g':'124','n':0,'p':{},'m':{'tags':'broken'}}
            raw=lzma.compress(json.dumps(payload).encode());file=corrupt/m.NAME;file.write_bytes(raw);before=file.stat().st_mtime_ns
            result,events=helper.invoke(root)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in item['url'] for item in events))
            self.assertIn('自动精简未完成，原文件保留',result.stdout)
            self.assertEqual((file.read_bytes(),file.stat().st_mtime_ns),(raw,before))
            loaded=m.load(folder)
            self.assertEqual({key:item['sha256'] for key,item in loaded['pages'].items()},hashes)
