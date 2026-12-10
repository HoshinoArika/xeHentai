"""Offline acceptance tests for the actual full Windows launcher; no real HTTP."""
import hashlib,json,os,re,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path

from PIL import Image
from xeHentai import integrity
from xeHentai.check_engine import allowed_cpus

REPO=Path(__file__).parent


@unittest.skipUnless(os.name=='nt','Windows full launcher acceptance')
class FullLauncherLoggingTests(unittest.TestCase):
    def run_case(self,parent,reuse=True,details=False,replay=False,label='case',cancel=False,cancel_background=False):
        native_tty=os.environ.get('XEH_LOG_NATIVE_TTY')=='1'
        if native_tty:self.assertTrue(sys.stdout.isatty(),'Native color acceptance requires an actual terminal')
        with tempfile.TemporaryDirectory(prefix='xeh-log-launcher-') as local_value,integrity.staging_directory(parent,prefix='_log-contract-') as output_value:
            local=Path(local_value);root=Path(output_value)
            assert root.resolve().parent==parent.resolve()
            source=local/'response.jpg'
            data=bytes((i*17+(i//37)*13)%256 for i in range(96*96*3))
            Image.frombytes('RGB',(96,96),data).save(source,format='JPEG',quality=90)
            self.assertGreater(source.stat().st_size,1024)
            expected={}
            for gid,total in (('0',5),('1',6)):
                folder=root/('fixture'+gid);folder.mkdir();pages={}
                for n in range(1,total+1):
                    target=folder/('%06d.jpg'%n)
                    unique=bytes((value+n*3+int(gid))%256 for value in data)
                    Image.frombytes('RGB',(96,96),unique).save(target,format='JPEG',quality=90)
                    pages[str(n)]=dict(integrity.inspect_image(target),file=target.name,conversion=dict(target='original',quality=95))
                    expected[(gid,n)]=hashlib.sha256(target.read_bytes()).hexdigest()
                integrity.atomic_json(folder/integrity.MANIFEST,dict(gid=gid,title='fixture'+gid,total=6,pages=pages,complete=total==6))
            self.assertEqual(len(set(expected.values())),11)
            urls=['https://exhentai.org/g/%s/abcdef1234/'%gid for gid in ('0','1')]+['invalid-gallery-url']
            (local/'urls.txt').write_text('\n'.join(urls)+'\n',encoding='utf-8')
            (local/'cookie.txt').write_text('ipb_member_id=0; ipb_pass_hash=0; igneous=0',encoding='utf-8')
            shutil.copyfile(REPO/'naming_aliases.json',local/'naming_aliases.json')
            custom='''import io,json,re,time,requests,os,sys,ctypes,_thread,threading
from pathlib import Path
count=1 if os.environ.get('XEH_SKIP_FAULT')=='1' else 0
CORE=None
if os.environ.get('XEH_LOG_NATIVE_TTY')=='1':
    real_color=ctypes.windll.kernel32.SetConsoleTextAttribute
    def color(handle,value):
        result=real_color(handle,value)
        with Path(COLORS).open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(color=value,result=result,isatty=sys.stdout.isatty()))+'\\n')
        return result
    ctypes.windll.kernel32.SetConsoleTextAttribute=color
def request(self,method,url,**kw):
    global count
    r=requests.Response();r.status_code=200;r.url=url;r.encoding='utf-8'
    meta=re.fullmatch(r'https://exhentai.org/g/([01])/abcdef1234/+(?:\\?p=0)?',url)
    if meta:
        gid=meta[1]
        html='<h1 id="gn">fixture'+gid+'</h1><h1 id="gj">fixture'+gid+'</h1><td>Length:</td><td class="gdt2">6 pages</td>Showing 1 - 6 of 6 images'
        for n in range(1,7):html+='<a href="https://exhentai.org/s/%010x/%s-%d"><img alt="%d" title="Page %d">'%(n,gid,n,n,n)
        r._content=html.encode();return r
    if re.fullmatch(r'https://exhentai.org/s/[a-f0-9]{10}/0-6(?:\\?nl=token)?',url):
        binary=Path(IMAGE).read_bytes();img='https://images.example.test/'+'a'*40+'-%d-96-96-jpg.jpg'%len(binary)
        r._content=('<img src="'+img+'" style=""><a></a></div><div>source.jpg ::a::b</div><a onclick="return nl('+chr(39)+'token'+chr(39)+')">').encode();return r
    if url.startswith('https://images.example.test/'):
        count+=1
        with Path(TRACE).open('a',encoding='utf-8') as stream:stream.write(str(count)+'\\n')
        if count==1:r.status_code=404;r._content=b'bad';return r
        class Slow(io.BytesIO):
            def read(self,amount=-1):
                if os.environ.get('XEH_LOG_INJECT_CANCEL')=='1' and not getattr(self,'interrupted',False):
                    self.interrupted=True;_thread.interrupt_main();deadline=time.monotonic()+5
                    while not (CORE._user_cancelled and CORE._exit>=2):
                        if time.monotonic()>deadline:raise RuntimeError('CLI did not cancel')
                        time.sleep(.01)
                time.sleep(.1);return super().read(amount)
        binary=Path(IMAGE).read_bytes();r.raw=Slow(binary);r.headers.update({'content-length':str(len(binary)),'content-type':'image/jpeg'});return r
    raise RuntimeError('Forbidden real HTTP: '+url)
requests.sessions.Session.request=request
from xeHentai.core import xeHentai
real_init=xeHentai.__init__
def init(self,*a,**kw):
    global CORE
    real_init(self,*a,**kw);CORE=self
xeHentai.__init__=init
from xeHentai import precheck,verification,check_engine
def event(kind,gid):
    with Path(EVENTS).open('a',encoding='utf-8') as output:output.write(json.dumps(dict(kind=kind,gid=str(gid),time=time.monotonic()))+'\\n')
real_inspect=precheck.inspect_local
def inspect(*args,**kw):
    event('background_start',args[1]['gid'])
    result=real_inspect(*args,**kw)
    event('background_done',args[1]['gid'])
    return result
precheck.inspect_local=inspect
real_finish=verification.finish
def finish(task):
    result=real_finish(task);event('foreground_finished',task.gid);return result
verification.finish=finish
real_jobs=check_engine.VerificationSession._run_jobs
bg_cancelled=False
def jobs(self,*args,**kw):
    global bg_cancelled
    result=real_jobs(self,*args,**kw)
    if self.background and os.environ.get('XEH_LOG_BG_CANCEL')=='1' and not bg_cancelled:
        bg_cancelled=True;event('background_cancel_after_chunk','1');_thread.interrupt_main();deadline=time.monotonic()+8
        while not self._cancel.is_set():
            if time.monotonic()>deadline:raise RuntimeError('CLI failed to cancel background check')
            time.sleep(.01)
    return result
check_engine.VerificationSession._run_jobs=jobs
AUDIT_HTTP_BLOCKED=True
'''.replace('IMAGE',repr(str(source))).replace('TRACE',repr(str(local/'image_requests.txt'))).replace('COLORS',repr(str(local/'native_colors.jsonl'))).replace('EVENTS',repr(str(local/'background_events.jsonl')))
            compile(custom,'launcher HTTP guard','exec');(local/'sitecustomize.py').write_text(custom,encoding='utf-8')
            bootstrap="import sitecustomize as guard\nassert guard.AUDIT_HTTP_BLOCKED\nimport runpy\nif __name__=='__main__':runpy.run_path("+repr(str(REPO/'xeH.py'))+",run_name='__main__')\n"
            (local/'xeH.py').write_text(bootstrap,encoding='utf-8')
            script=(REPO/'download.bat').read_text(encoding='utf-8-sig')
            # Same complete launcher; editable options now come from its classified config file.
            profile=dict(paths=dict(dir=str(root),runtime_dir=str(local/'runtime'),urls_file=str(local/'urls.txt'),cookie_file=str(local/'cookie.txt'),name_aliases_file=str(local/'naming_aliases.json')),
                download=dict(download_thread_cnt=1,download_timeout=30),
                verification=dict(verify_mode='parallel',verify_cores=min(2,len(allowed_cpus())),verify_prefetch_mib=2048),
                image_naming=dict(image_name_mode='id-index-original',image_index_width=6,check_image_names=True,rename_existing_images=True),
                background_precheck=dict(background_precheck_enabled=True),
                logging=dict(log_console_details=details,replay_diagnostics=replay),
                cleanup=dict(cleanup_temp_after_success=True),
                launcher=dict(batch_reuse=reuse),
                advanced=dict(runtime_enabled=True,sequential_galleries=True,auto_update='off'))
            (local/'config.py').write_text('CONFIG = '+repr(profile),encoding='utf-8')
            script,count=re.subn(r'(?m)^set "PYTHON=[^"\r\n]*"',lambda m:'set "PYTHON='+sys.executable+'"',script)
            self.assertEqual(count,1)
            def latest_run():
                runs=sorted((local/'runtime'/'runs').glob('run-*'))
                self.assertEqual(len(runs),2 if cancelled_console is not None else 1)
                return runs[-1]
            (local/'download.bat').write_bytes(script.replace('\r\n','\n').replace('\n','\r\n').encode('utf-8'))
            result=subprocess.run(['cmd.exe','/d','/c',str(local/'download.bat')],cwd=local,input=b'\r\n',capture_output=not native_tty,
                env=dict(os.environ,PYTHONPATH=str(local)+os.pathsep+str(REPO),PYTHONUTF8='1',PYTHONIOENCODING='utf-8',XEH_LOG_INJECT_CANCEL=str(int(cancel)),XEH_SKIP_FAULT='0',XEH_LOG_BG_CANCEL=str(int(cancel_background))),timeout=50)
            console=(result.stdout or b'').decode('utf-8',errors='replace').replace('\r\n','\n')
            cancelled_console=None
            run=latest_run()
            full=(run/'launcher.log').read_text(encoding='utf-8')
            first_requests=[]
            if cancel or cancel_background:
                first_requests=(local/'image_requests.txt').read_text().splitlines() if (local/'image_requests.txt').exists() else []
                self.assertEqual(result.returncode,1,console[-3000:])
                first_batch=json.loads((run/'batch_result.json').read_text(encoding='utf-8'))
                self.assertTrue(first_batch['interrupted']);self.assertTrue(first_batch['cancelled_by_user'])
                self.assertEqual(first_batch['failed'],3)
                self.assertNotIn('[DOWNLOAD 2/3]',console if not native_tty else full)
                self.assertNotIn('Traceback',console if not native_tty else full)
                cancelled_console=console
                result=subprocess.run(['cmd.exe','/d','/c',str(local/'download.bat')],cwd=local,input=b'\r\n',capture_output=not native_tty,
                    env=dict(os.environ,PYTHONPATH=str(local)+os.pathsep+str(REPO),PYTHONUTF8='1',PYTHONIOENCODING='utf-8',XEH_LOG_INJECT_CANCEL='0',XEH_SKIP_FAULT='1',XEH_LOG_BG_CANCEL='0'),timeout=50)
                console=(result.stdout or b'').decode('utf-8',errors='replace').replace('\r\n','\n')
                run=latest_run()
                full=(run/'launcher.log').read_text(encoding='utf-8')
                reports=json.loads((run/'check_report.json').read_text(encoding='utf-8'))
                self.assertGreaterEqual(next(row for row in reports if row['gid']=='0')['verification']['resumed'],5)
                if cancel_background:self.assertGreaterEqual(next(row for row in reports if row['gid']=='1')['verification']['resumed'],1)
            artifact=os.environ.get('XEH_TEST_LOG_ARTIFACT_DIR')
            if artifact:
                saved=Path(artifact)/(label+('_native' if native_tty else ''));saved.mkdir(parents=True,exist_ok=True)
                (saved/'console.log').write_text(console,encoding='utf-8')
                if cancelled_console is not None:(saved/'cancel.console.log').write_text(cancelled_console,encoding='utf-8')
                (saved/'script.log').write_text(full,encoding='utf-8')
                shutil.copyfile(run/'foreground.log',saved/'task.log')
                if native_tty:shutil.copyfile(local/'native_colors.jsonl',saved/'native_colors.jsonl')
                shutil.copyfile(local/'background_events.jsonl',saved/'background_events.jsonl')
                if (run/'background_precheck.log').exists():shutil.copyfile(run/'background_precheck.log',saved/'background_precheck.log')
            self.assertFalse((root/'check_report.json').exists())
            self.assertFalse((root/'check_timing.json').exists())
            self.assertFalse((run/'work').exists())
            self.assertNotEqual(json.loads((run/'run.json').read_text())['status'],'running')
            self.assertEqual(result.returncode,1,console[-5000:]+(result.stderr or b'').decode('utf-8',errors='replace'))
            self.assertEqual((run/'failed_urls.txt').read_text(encoding='utf-8').strip(),'invalid-gallery-url')
            if reuse:
                batch=json.loads((run/'batch_result.json').read_text(encoding='utf-8'))
                self.assertEqual((batch['successful'],batch['failed'],batch['pool_creations']),(2,1,1))
            if cancel_background:
                self.assertIn(first_requests,([],['1']))
                self.assertEqual((local/'image_requests.txt').read_text().splitlines(),first_requests+['2'])
            else:self.assertEqual((local/'image_requests.txt').read_text().splitlines(),['1','2','2'] if cancel else ['1','2'])
            events=[json.loads(line) for line in (local/'background_events.jsonl').read_text().splitlines()]
            if reuse and not cancel and not cancel_background:
                background_done=next(row['time'] for row in events if row['kind']=='background_done' and row['gid']=='1')
                foreground_done=next(row['time'] for row in events if row['kind']=='foreground_finished' and row['gid']=='0')
                self.assertLess(background_done,foreground_done,'background must actually finish while the first gallery is still running')
            if reuse:
                self.assertIn('后台检查完成',(run/'background_precheck.log').read_text(encoding='utf-8'))
                self.assertNotIn('后台检查完成',full)
                self.assertNotIn('后台读取画廊信息',full)
            else:self.assertFalse((run/'background_precheck.log').exists())
            view=full if native_tty else console
            if native_tty:
                colors=[json.loads(line) for line in (local/'native_colors.jsonl').read_text().splitlines()]
                self.assertTrue(all(c['isatty'] and c['result']==1 for c in colors))
                self.assertIn(6,[c['color'] for c in colors]);self.assertIn(12,[c['color'] for c in colors])
            retry_view=cancelled_console if cancel and not native_tty else view
            retry=[line for line in retry_view.splitlines() if '#6' in line and '出错' in line]
            if not cancel_background:self.assertTrue(retry,console[-5000:])
            self.assertTrue(all('WARN -' in line for line in retry))
            self.assertTrue(all('[GID:0]' in line for line in retry))
            self.assertNotIn('DEBG - [', '\n'.join(retry))
            self.assertIn('Verification timing:',full)
            if not native_tty:
                self.assertEqual('Verification timing:' in console,details)
                self.assertEqual('[历史]' in console,replay)
            self.assertNotIn('Historical WARN/ERROR replay',console)
            active=set()
            for line in view.splitlines():
                if line.startswith('[历史]'):continue
                if 'cancelled by user' in line:active.clear()
                start=re.search(r'任务 #(\w+) 开始 \| URL:',line)
                if start:self.assertFalse(active,('gallery overlap',active,line));active.add(start[1])
                end=re.search(r'任务 #(\w+) (?:下载完成|发生错误:)',line)
                if end:active.discard(end[1])
            self.assertFalse(active)
            self.assertIn('[阶段：2/4 检查本地文件]',view);self.assertIn('[阶段：4/4 最终完整性校验]',view)
            self.assertIn('[GID:0]',full);self.assertIn('[GID:1]',full)
            for gid in ('0','1'):
                folder=root/('fixture'+gid);manifest=json.loads((folder/integrity.MANIFEST).read_text(encoding='utf-8'))
                self.assertTrue(manifest['complete']);self.assertEqual(len(manifest['pages']),6)
                for n in range(1,7):
                    item=manifest['pages'][str(n)]
                    original=('a'*40+'-%d-96-96-jpg.jpg'%source.stat().st_size) if gid=='0' and n==6 else '%06d.jpg'%n
                    self.assertEqual(item['file'],'%s_%06d_%s'%(gid,n,original))
                    self.assertEqual(item['source_name'],original)
                    if not (gid=='0' and n==6):self.assertEqual(item['source_name_origin'],'local-fallback')
                    self.assertFalse((folder/('%06d.jpg'%n)).exists())
                    self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),expected.get((gid,n),hashlib.sha256(source.read_bytes()).hexdigest()))
            print(json.dumps(dict(case=label,exit=1,recovered_retry_page=6,failed=['invalid-gallery-url'],ordered=True,details=details,replay=replay,native_tty=native_tty,cancel_restart=cancel or cancel_background,background_cancel=cancel_background,real_http=0)),flush=True)

    def test_full_batch_compact_ordered_retry_and_summary(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),label='local_compact')

    def test_legacy_script_details_and_replay_remain_available(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),reuse=False,details=True,replay=True,label='local_legacy_verbose')

    def test_ordered_batch_cancellation_and_restart_keeps_preverified_pages(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),cancel=True,label='local_cancel_restart')

    def test_background_check_cancelled_via_real_cli_then_restarts(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),cancel_background=True,label='background_cancel_restart')

    def test_smb_full_launcher_contract(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('Set XEH_TEST_SMB_PARENT for actual SMB acceptance; not verified by local tests')
        self.run_case(Path(parent),replay=True,label='smb_replay')


if __name__=='__main__':unittest.main()
