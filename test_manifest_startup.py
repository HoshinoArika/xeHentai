"""Original startup automatically compacts only metadata, once per launcher run."""
import hashlib,json,os,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from xeHentai import manifest as m,integrity,configuration,run_history
import test_compact_manifest as manifest_fixtures

REPO=Path(__file__).parent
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
