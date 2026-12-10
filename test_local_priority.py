"""Normal-entry local reuse, title priorities and filesystem progress acceptance."""
import hashlib,json,logging,os,re,subprocess,sys,tempfile,time
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image
from xeHentai import configuration,integrity,image_names,naming,verification,local_adoption
from xeHentai.check_engine import VerificationSession
from xeHentai.task import Task
REPO=Path(__file__).parent

class LocalPriorityTests(unittest.TestCase):
    def fixture(self,root,gid='990001',total=4,raw=False,missing=(),broken=()):
        folder=root/('old custom ['+gid+']');folder.mkdir();hashes={}
        for n in range(1,total+1):
            if n in missing:continue
            name=gid+'_000001_source1.png' if n==1 else ('raw3.png' if n==3 and raw else '%06d.png'%n)
            path=folder/name;Image.new('RGB',(25+n,30),(n*40,50,70)).save(path)
            hashes[str(n)]=hashlib.sha256(path.read_bytes()).hexdigest()
            if n in broken:path.write_bytes(b'')
        return folder,hashes

    def invoke(self,root,missing=(),ambiguous=False,raw=False,thumbnail_names=True,cancel_directory=False,**extra):
        controller=tempfile.TemporaryDirectory(prefix='xeh-priority-control-')
        work=Path(controller.name);profile=work/'config.py'
        cookie=work/'cookie.txt';cookie.write_text('ipb_member_id=0; ipb_pass_hash=0; igneous=0',encoding='utf-8')
        opts=dict(paths=dict(dir=str(root),runtime_dir=str(work/'runtime'),cookie_file=str(cookie)),
            image_naming=dict(image_name_mode='id-index-original',check_image_names=True),
            verification=dict(verify_mode='parallel',verify_cores=2,verify_progress_interval_seconds=.05),
            cleanup=dict(cleanup_temp_after_success=True),advanced=dict(auto_update='off'))
        for group,values in extra.items():opts.setdefault(group,{}).update(values)
        profile.write_text('CONFIG='+repr(opts),encoding='utf-8')
        binary=work/'new4.png';Image.new('RGB',(29,30),(160,50,70)).save(binary)
        wrapper=work/'entry.py';trace=work/'trace.jsonl'
        guard=r'''import sys,os,json,re,io,runpy,time,_thread
from pathlib import Path
import requests
ROOT=Path(ROOT_PATH);CONTROL=Path(CONTROL_PATH);TRACE=Path(TRACE_PATH)
def request(self,method,url,**kw):
 with TRACE.open('a',encoding='utf-8') as f:f.write(json.dumps(dict(url=url,stream=kw.get('stream',False)))+'\n')
 r=requests.Response();r.status_code=200;r.url=url;r.encoding='utf-8'
 if re.fullmatch(r'https://exhentai.org/g/990001/abcdef1234/+(?:\?p=0)?',url):
  html='<h1 id="gn">remote title</h1><h1 id="gj">remote title</h1><td>Length:</td><td class="gdt2">4 pages</td>Showing 1 - 4 of 4 images'
  for n in range(1,5):
   name='raw3.png' if n==3 or (AMBIGUOUS and n==4) else 'source%d.png'%n
   title='Page %d'%n+(': '+name if THUMB_NAMES else '')
   html+='<a href="https://exhentai.org/s/%010x/990001-%d"><img alt="%d" title="%s">'%(n,n,n,title)
  r._content=html.encode();return r
 m=re.fullmatch(r'https://exhentai.org/s/[a-f0-9]{10}/990001-(\d+)',url)
 if m:
  n=int(m[1]);name='raw3.png' if n==3 or (AMBIGUOUS and n==4) else 'source%d.png'%n
  size=(CONTROL/'new4.png').stat().st_size
  image='https://images.example.test/%040x-%d-29-30-png.png'%(n,size)
  r._content=('<img src="'+image+'" style=""><a></a></div><div>'+name+' ::a::b</div><a onclick="return nl('+chr(39)+'token'+chr(39)+')">').encode();return r
 m=re.fullmatch(r'https://images.example.test/([a-f0-9]{40})-.*',url)
 if m:
  n=int(m[1],16)
  if n not in ALLOWED:os._exit(91)
  data=(CONTROL/'new4.png').read_bytes();r.raw=io.BytesIO(data);r.headers.update({'content-length':str(len(data)),'content-type':'image/png'});return r
 os._exit(92)
requests.sessions.Session.request=request
assert requests.sessions.Session.request is request
if CANCEL_DIRECTORY:
 from xeHentai.core import xeHentai
 original_init=xeHentai.__init__;ENGINE=None
 def init(self,*a,**kw):
  global ENGINE
  original_init(self,*a,**kw);ENGINE=self
 xeHentai.__init__=init
 original_rename=os.rename;triggered=False
 def rename(source,target):
  global triggered
  directory=Path(source).is_dir();original_rename(source,target)
  if directory and not triggered:
   triggered=True;_thread.interrupt_main();deadline=time.monotonic()+8
   while not any(getattr(t,'_verifier',None) and t._verifier._cancel.is_set() for t in ENGINE._all_tasks.values()):
    if time.monotonic()>deadline:raise RuntimeError('CLI did not cancel directory migration')
    time.sleep(.01)
   raise InterruptedError('injected after atomic gallery move')
 os.rename=rename
if __name__=='__main__':runpy.run_path(ENTRY,run_name='__main__')
'''.replace('ROOT_PATH',repr(str(root))).replace('CONTROL_PATH',repr(str(work))).replace('TRACE_PATH',repr(str(trace))).replace('CANCEL_DIRECTORY',repr(cancel_directory)).replace('AMBIGUOUS',repr(ambiguous)).replace('THUMB_NAMES',repr(thumbnail_names)).replace('ALLOWED',repr(tuple(missing))).replace('ENTRY',repr(str(REPO/'xeH.py')))
        compile(guard,'normal-entry guard','exec');wrapper.write_text(guard,encoding='utf-8')
        result=subprocess.run([sys.executable,str(wrapper),'--config',str(profile),'https://exhentai.org/g/990001/abcdef1234/'],cwd=work,capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1'),timeout=35)
        self.assertTrue(trace.exists(),result.stdout+result.stderr)
        events=[json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines()]
        controller.cleanup()
        return result,events

    def test_normal_entry_no_history_no_manifest_mixed_names_zero_images(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            result,events=self.invoke(root)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events))
            self.assertEqual(len(events),1,'reliable names need only the normal metadata request')
            data=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
            self.assertTrue(data['complete'])
            for key,item in data['pages'].items():
                self.assertTrue(item['file'].startswith('990001_%06d_'%int(key)))
                self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),hashes[key])

    def test_original_filename_can_be_matched_by_gallery_html_without_images(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root,raw=True)
            result,events=self.invoke(root,raw=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events))
            data=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
            self.assertEqual(data['pages']['3']['identity_origin'],'gallery-html')
            self.assertEqual(data['pages']['3']['sha256'],hashes['3'])

    def test_image_page_metadata_fallback_fetches_no_image_binary(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root,raw=True)
            result,events=self.invoke(root,raw=True,thumbnail_names=False)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertTrue(any('/s/' in e['url'] for e in events));self.assertFalse(any('images.example' in e['url'] for e in events))

    def test_ambiguous_raw_filename_stops_without_downloading(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root,raw=True,missing=(4,))
            result,events=self.invoke(root,ambiguous=True,raw=True)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events))
            self.assertTrue((folder/'raw3.png').exists())

    def test_only_confirmed_missing_page_is_downloaded(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root,missing=(4,))
            result,events=self.invoke(root,missing=(4,))
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            requests=[e for e in events if 'images.example' in e['url']]
            self.assertEqual(len(requests),1);self.assertEqual(int(re.search(r'/([a-f0-9]{40})-',requests[0]['url'])[1],16),4)
            data=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
            for key,digest in hashes.items():self.assertEqual(data['pages'][key]['sha256'],digest)

    def test_duplicate_page_and_foreign_id_never_get_adopted(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            Image.new('RGB',(24,25),'red').save(folder/'000001.png')
            with self.assertRaisesRegex(ValueError,'multiple local'):local_adoption.discover(folder,'990001',4)
            (folder/'000001.png').unlink();Image.new('RGB',(24,25),'red').save(folder/'999999_000009_name.png')
            with self.assertRaisesRegex(ValueError,'another gallery'):local_adoption.discover(folder,'990001',4)

    def test_stale_manifest_name_rebinds_without_content_change(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            old={'1':dict(file='000001.png',sha256=hashes['1'])}
            pages,unknown=local_adoption.discover(folder,'990001',4,old)
            self.assertFalse(unknown);self.assertEqual(pages['1']['file'],'990001_000001_source1.png');self.assertEqual(pages['1']['sha256'],hashes['1'])

    def test_rename_heartbeat_survives_blocked_move_and_stops_at_return(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root);pages,_=local_adoption.discover(folder,'990001',4)
            data=dict(gid='990001',total=4,pages=pages);opts=dict(configuration.defaults(),image_name_mode='id-index-original',check_image_names=True,verify_progress_interval_seconds=.02)
            messages=[];blocked=Event();seen=Event()
            class Log:
                def info(self,*args):
                    messages.append(args)
                    if blocked.is_set() and '进度' in args[0]:seen.set()
                warning=info
            with VerificationSession(opts) as session:
                good,errors=integrity.verify_manifest(folder,data,session);self.assertFalse(errors)
                original=image_names._move
                def move(*a):
                    original(*a);blocked.set()
                    if not seen.wait(1):raise AssertionError('missing independent rename heartbeat')
                with patch.object(image_names,'_move',move):image_names.migrate(folder,data,good,opts,session,Log())
                self.assertTrue(seen.is_set());self.assertEqual(session.stats['checked'],4)
                count=len(messages);time.sleep(.05);self.assertEqual(len(messages),count)
                self.assertFalse(hasattr(session,'_filesystem_progress'))

    def test_title_is_preserved_before_long_parody_suffix(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);title='[DemoX] Demo² (000000000) [AI Generated]'
            meta=dict(gid='9000061',title=title,total=1334,category='misc',tags=['parody:'+('long series '*40)])
            opts=dict(gallery_name='{title_enriched} {compact_meta}',name_truncate=True,name_truncate_mode='keep-id',path_max_utf16_units=240)
            path,decision=naming.gallery_path(root,meta,opts)
            self.assertTrue(path.name.startswith(title+' '));self.assertIn('[9000061] [MISC]',path.name);self.assertTrue(path.name.endswith('[1334p]'))
            self.assertIn('…',path.name);self.assertNotIn('long series '*20,path.name);self.assertTrue(decision['truncated']);self.assertEqual(decision['field_budget']['complete']['title'],title)

    def test_title_first_directory_move_keeps_identity_and_all_hashes(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            options=dict(gallery_naming=dict(gallery_name='{title_enriched} {compact_meta}'),name_limits=dict(name_truncate=True,path_max_utf16_units=1000))
            result,events=self.invoke(root,**options)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertFalse(folder.exists())
            paths=[p for p in root.iterdir() if p.is_dir() and (p/integrity.MANIFEST).is_file()]
            self.assertEqual(len(paths),1);target=paths[0]
            self.assertTrue(target.name.startswith('remote title '));self.assertFalse(any('images.example' in e['url'] for e in events))
            data=json.loads((target/integrity.MANIFEST).read_text(encoding='utf-8'))
            self.assertEqual(data['gid'],'990001');self.assertEqual({key:item['sha256'] for key,item in data['pages'].items()},hashes)
            second,events=self.invoke(root,**options)
            self.assertEqual(second.returncode,0,second.stdout+second.stderr);self.assertFalse(any('images.example' in e['url'] for e in events))

    def test_directory_move_cancel_then_new_process_recovers_without_images(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            options=dict(gallery_naming=dict(gallery_name='{title_enriched} {compact_meta}'),name_limits=dict(name_truncate=True,path_max_utf16_units=1000))
            first,events=self.invoke(root,cancel_directory=True,**options)
            self.assertEqual(first.returncode,130,first.stdout+first.stderr);self.assertFalse(any('images.example' in e['url'] for e in events))
            second,events=self.invoke(root,**options)
            self.assertEqual(second.returncode,0,second.stdout+second.stderr);self.assertFalse(any('images.example' in e['url'] for e in events))
            manifests=list(root.glob('*/'+integrity.MANIFEST));self.assertEqual(len(manifests),1)
            data=json.loads(manifests[0].read_text(encoding='utf-8'))
            for key,item in data['pages'].items():self.assertEqual(hashlib.sha256((manifests[0].parent/item['file']).read_bytes()).hexdigest(),hashes[key])

    def test_complete_local_gallery_keeps_unrelated_extra_without_download(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root);Image.new('RGB',(16,17),'blue').save(folder/'cover.png')
            result,events=self.invoke(root)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertTrue((folder/'cover.png').exists());self.assertFalse(any('images.example' in e['url'] for e in events))

    def test_interrupted_commit_full_checks_are_batched_and_cache_paths_retired(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root);pages,_=local_adoption.discover(folder,'990001',4)
            data=dict(gid='990001',total=4,pages=pages)
            good,errors=integrity.verify_manifest(folder,data);self.assertFalse(errors);data['pages']=good
            opts=dict(configuration.defaults(),verify_mode='parallel',verify_cores=2,image_name_mode='id-index-original')
            rows=[row for row in image_names.plan(folder,data,good,opts) if row['changed']]
            directory='.xeh-rename-'+'1'*32;(folder/directory).mkdir();entries=[]
            for row in rows:
                entry=dict(row,temporary=directory+'/'+row['page']+'.tmp',info=good[row['page']]);entries.append(entry)
                (folder/row['before']).rename(folder/entry['temporary'])
            (folder/entries[0]['temporary']).rename(folder/entries[0]['after'])
            integrity.atomic_json(folder/integrity.MANIFEST,data)
            integrity.atomic_json(folder/image_names.JOURNAL,dict(version=1,gid='990001',phase='commit',entries=entries))
            batches=[];original=VerificationSession._run_jobs
            def jobs(session,request,error):batches.append(len(request));return original(session,request,error)
            with VerificationSession(opts,folder/'.xeh-check-cache.json',resume=True) as session,patch.object(VerificationSession,'_run_jobs',jobs):
                image_names.recover(folder,data,session,logging.getLogger('priority-test'))
                self.assertGreaterEqual(max(batches),2)
                self.assertEqual(session.stats['checked'],3)
                valid,errors=integrity.verify_manifest(folder,data,session);self.assertFalse(errors)
                self.assertEqual(session.stats['checked'],4)
            cache=json.loads((folder/'.xeh-check-cache.json').read_text(encoding='utf-8'))
            self.assertFalse(any('.xeh-rename-' in key for key in cache['files']))
            for key,item in data['pages'].items():self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),hashes[key])

    def test_broken_manifest_stops_in_existing_folder_without_redownload(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            (folder/integrity.MANIFEST).write_text('broken manifest',encoding='utf-8')
            result,events=self.invoke(root)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events));self.assertFalse((root/'remote title').exists())
            self.assertEqual((folder/integrity.MANIFEST).read_text(encoding='utf-8'),'broken manifest')

    def test_lost_manifest_with_pending_transaction_cannot_trigger_download(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root)
            integrity.atomic_json(folder/image_names.JOURNAL,dict(version=1,gid='990001',phase='commit',entries=[]))
            result,events=self.invoke(root)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events));self.assertTrue((folder/image_names.JOURNAL).exists())

    def test_bad_mapped_page_repairs_from_extra_local_candidate_and_reuses_on_restart(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,hashes=self.fixture(root);pages,_=local_adoption.discover(folder,'990001',4)
            good,errors=integrity.verify_manifest(folder,dict(total=4,pages=pages));self.assertFalse(errors)
            integrity.atomic_json(folder/integrity.MANIFEST,dict(gid='990001',total=4,pages=good))
            duplicate=folder/'990001_000002_spare.png';duplicate.write_bytes((folder/'000002.png').read_bytes())
            (folder/'000002.png').write_bytes(b'')
            for attempt in range(2):
                result,events=self.invoke(root)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertFalse(any('images.example' in e['url'] for e in events))
                data=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
                for key,item in data['pages'].items():self.assertEqual(item['sha256'],hashes[key])
            self.assertTrue(duplicate.exists(),'unclaimed extra files must not be silently deleted')

    def test_real_smb_mixed_reuse_no_image_requests(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('SMB not configured')
        with integrity.staging_directory(Path(parent),prefix='_local-priority-') as value:
            root=Path(value);folder,hashes=self.fixture(root,raw=True)
            # Control scripts/logs stay local; SMB hosts only the gallery fixture.
            result,events=self.invoke(root,raw=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(any('images.example' in e['url'] for e in events))
            data=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
            self.assertEqual({key:item['sha256'] for key,item in data['pages'].items()},hashes)

if __name__=='__main__':unittest.main()
