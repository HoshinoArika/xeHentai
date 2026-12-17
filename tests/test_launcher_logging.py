"""Offline acceptance tests for the actual full Windows launcher; no real HTTP."""
from tests.manifest_test_support import read_manifest_json
import hashlib,json,os,re,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path

from PIL import Image
from xeHentai import integrity, manifest as manifest_store
from xeHentai.check_engine import allowed_cpus

REPO=Path(__file__).resolve().parents[1]


class StartupSourceTests(unittest.TestCase):
    def test_cold_compile_without_escape_warnings(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('error', SyntaxWarning)
            warnings.simplefilter('error', DeprecationWarning)
            for file in [REPO/'xeH.py', *(REPO/'xeHentai').rglob('*.py')]:
                with self.subTest(file=file.name):
                    compile(file.read_bytes(), str(file), 'exec', dont_inherit=True)

    def test_launcher_source_is_code_page_independent(self):
        for name in ('User/download.bat','examples/download_simple.bat'):
            self.assertTrue((REPO/name).read_bytes().isascii(),name)


@unittest.skipUnless(os.name=='nt','Windows full launcher acceptance')
class FullLauncherLoggingTests(unittest.TestCase):
    def check_startup(self, result):
        output = ((result.stdout or b'') + (result.stderr or b'')).decode('utf-8', errors='replace')
        self.assertNotIn('SyntaxWarning:', output)
        self.assertNotIn('is not recognized as an internal or external command', output)
        self.assertNotIn('不是内部或外部命令', output)

    def run_case(self,parent,reuse=True,details=False,replay=False,label='case',cancel=False,cancel_background=False,custom_config=False,handoff_wait=False,overlap=False,cancel_commit=False,cleanup_warning=False,startup_legacy=False,slow_download=False,quality=False,upgrade=False,site_pause=False,removed=False,multi=False):
        native_tty=os.environ.get('XEH_LOG_NATIVE_TTY')=='1'
        if native_tty:self.assertTrue(sys.stdout.isatty(),'Native color acceptance requires an actual terminal')
        with tempfile.TemporaryDirectory(prefix='xeh-log-launcher-') as local_value,integrity.staging_directory(parent,prefix='_log-contract-') as output_value:
            local=Path(local_value);root=Path(output_value)
            user=local/'User';user.mkdir()
            assert root.resolve().parent==parent.resolve()
            source=local/'response.jpg'
            data=bytes((i*17+(i//37)*13)%256 for i in range(96*96*3))
            Image.frombytes('RGB',(96,96),data).save(source,format='JPEG',quality=90)
            if slow_download:
                # Sustained transfer above the normal low-speed retry threshold.
                pixels=bytes((i*17+(i//37)*13)%256 for i in range(384*384*3))
                Image.frombytes('RGB',(384,384),pixels).save(source,format='JPEG',quality=90)
                self.assertGreater(source.stat().st_size,100000)
            self.assertGreater(source.stat().st_size,1024)
            expected={}
            for gid,total in (('0',5),('1',6)):
                folder=root/('fixture'+gid);folder.mkdir();pages={}
                for n in range(1,total+1):
                    target=folder/('%06d.jpg'%n)
                    unique=bytes((value+n*3+int(gid))%256 for value in data)
                    Image.frombytes('RGB',(96,96),unique).save(target,format='JPEG',quality=90)
                    pages[str(n)]=dict(integrity.inspect_image(target),file=target.name,conversion=dict(target='original',quality=95))
                    if quality and (gid,n)!=('1',1):pages[str(n)]['source_quality']={'s':'o','e':'endpoint'}
                    expected[(gid,n)]=hashlib.sha256(target.read_bytes()).hexdigest()
                if upgrade and gid=='0':
                    name='a'*40+'-%d-96-96-jpg.jpg'%source.stat().st_size
                    target=folder/('0_000006_'+name)
                    Image.new('RGB',(48,48),'blue').save(target,'JPEG')
                    pages['6']=dict(integrity.inspect_image(target),file=target.name,source_name=name,
                                    source_quality={'s':'r','v':2,'d':[96,96]})
                    # Older downloads kept two raw copies in addition to the reading copy.
                    for relative in ('.partials/000006.part','.originals/000006.source'):
                        (folder/relative).parent.mkdir(exist_ok=True)
                        shutil.copyfile(target,folder/relative)
                    (folder/'.originals/000098.source').write_bytes(b'unmapped legacy copy')
                    (folder/'.partials/000099.part').write_bytes(b'unmapped legacy part')
                    pages['6'].update(original='.originals/000006.source',original_sha256=pages['6']['sha256'])
                if removed and gid=='1':
                    for relative in ('.partials/000001.part','.originals/000001.source'):
                        (folder/relative).parent.mkdir(exist_ok=True)
                        shutil.copyfile(folder/pages['1']['file'], folder/relative)
                    pages['1'].update(original='.originals/000001.source', original_sha256=pages['1']['sha256'])
                saved=dict(gid=gid,title='fixture'+gid,total=6,pages=pages,complete=total==6)
                if startup_legacy:(folder/manifest_store.LEGACY).write_text(json.dumps(saved),encoding='utf-8')
                else:integrity.atomic_json(folder/integrity.MANIFEST,saved)
            self.assertEqual(len(set(expected.values())),11)
            if startup_legacy:
                orphan=root/'not-in-url-list';orphan.mkdir();shutil.copyfile(source,orphan/'keep.jpg')
                (orphan/manifest_store.LEGACY).write_text(json.dumps(dict(gid='9',title='orphan',total=1,pages={'1':dict(integrity.inspect_image(orphan/'keep.jpg'),file='keep.jpg')})),encoding='utf-8')
                orphan_hash=hashlib.sha256((orphan/'keep.jpg').read_bytes()).hexdigest()
            urls=['https://exhentai.org/g/%s/abcdef1234/'%gid for gid in ('0','1')]+['invalid-gallery-url']
            url_file=local/('custom links.txt' if custom_config else 'urls.txt')
            cookie_file=local/('custom cookie.txt' if custom_config else 'cookie.txt')
            url_file.write_text('\n'.join(urls)+'\n',encoding='utf-8')
            cookie_file.write_text('ipb_member_id=0; ipb_pass_hash=0; igneous=0',encoding='utf-8')
            shutil.copyfile(REPO/'examples'/'naming_aliases.json',local/'naming_aliases.json')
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
        if SITE_PAUSE:
            with Path(TRACE).open('a') as f:f.write(meta[1]+'\\n')
            r._content=b'x'*243
            return r
        gid=meta[1]
        if REMOVED_GALLERY and gid=='1':
            r.status_code=404
            r._content=b'unavailable'
            return r
        if gid=='1' and HANDOFF_DELAY:time.sleep(19)
        html='<h1 id="gn">fixture'+gid+'</h1><h1 id="gj">fixture'+gid+'</h1><td>Length:</td><td class="gdt2">6 pages</td>Showing 1 - 6 of 6 images'
        for n in range(1,7):html+='<a href="https://exhentai.org/s/%010x/%s-%d"><img alt="%d" title="Page %d">'%(n,gid,n,n,n)
        r._content=html.encode();return r
    if re.fullmatch(r'https://exhentai.org/s/[a-f0-9]{10}/0-6(?:\\?nl=token)?',url):
        binary=Path(IMAGE).read_bytes();img='https://images.example.test/'+'a'*40+'-%d-96-96-jpg.jpg'%len(binary)
        if QUALITY_MODE:
            endpoint='/fullimg.php?gid=0&amp;page=6&amp;key=mock'
            r._content=('<img src="'+img+'" style=""><a></a></div><div>'+img.split('/')[-1]+' ::a::b</div><a onclick="return nl('+chr(39)+'token'+chr(39)+')"></a><a href="'+endpoint+'">Download original 96 x 96 1.5 KB source</a>').encode()
            return r
        r._content=('<img src="'+img+'" style=""><a></a></div><div>source.jpg ::a::b</div><a onclick="return nl('+chr(39)+'token'+chr(39)+')">').encode();return r
    if QUALITY_MODE and '/s/' in url and url.endswith('/1-1'):
        event('quality_html','1')
        r._content=('<img src="https://images.example.test/keystamp/xres=1280/1" style=""><a></a></div><div>000001.jpg ::a::b</div><a onclick="return nl('+chr(39)+'token'+chr(39)+')"></a><a href="/fullimg.php?gid=1&amp;page=1&amp;key=test">Download original 96 x 96 1.5 KB source</a>').encode()
        return r
    if url.startswith('https://images.example.test/') or (QUALITY_MODE and url.startswith('https://exhentai.org/fullimg.php?')):
        count+=1
        with Path(TRACE).open('a',encoding='utf-8') as stream:stream.write(str(count)+'\\n')
        if count==1 and QUALITY_MODE:time.sleep(.7)
        if count==1:r.status_code=404;r._content=b'bad';return r
        class Slow(io.BytesIO):
            def read(self,amount=-1):
                if os.environ.get('XEH_LOG_INJECT_CANCEL')=='1' and not getattr(self,'interrupted',False):
                    self.interrupted=True;_thread.interrupt_main();deadline=time.monotonic()+5
                    while not (CORE._user_cancelled and CORE._exit>=2):
                        if time.monotonic()>deadline:raise RuntimeError('CLI did not cancel')
                        time.sleep(.01)
                if SLOW_DOWNLOAD:
                    time.sleep(.65)
                    return super().read(amount)
                time.sleep(.1);return super().read(amount)
        binary=Path(IMAGE).read_bytes();r.raw=Slow(binary);r.headers.update({'content-length':str(len(binary)),'content-type':'image/jpeg'});return r
    raise RuntimeError('Forbidden real HTTP: '+url)
requests.sessions.Session.request=request
from xeHentai.core import xeHentai
real_init=xeHentai.__init__
def init(self,*a,**kw):
    global CORE
    real_init(self,*a,**kw);CORE=self
    keys=('manifest_auto_compact','manifest_compression_level','manifest_max_decoded_mib','log_path','log_mirror','background_precheck_log','verify_cores','verify_prefetch_mib','download_timeout','download_thread_cnt','image_format','make_archive','image_quality','background_precheck_enabled','urls_file','cookie_file','batch_progress','auto_update',
          'max_upgrade_images_per_run','max_upgrade_mib_per_run','max_quality_checks_per_run','reencoded_image_policy')
    with Path(OBSERVED).open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(values={key:self.cfg.get(key) for key in keys},sources={key:self.cfg.get('_config_origins',{}).get(key) for key in keys}))+chr(10))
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
        # The shared request clock may now deliver gallery 1 first. Inject
        # only at the intended boundary, after gallery 0 has five valid pages.
        deadline=time.monotonic()+10
        while not any(str(getattr(t,'gid',''))=='0' and len(t._flist_done)>=5 for t in list(CORE._all_tasks.values())):
            if time.monotonic()>deadline:raise RuntimeError('foreground did not reach cancellation boundary')
            time.sleep(.01)
        bg_cancelled=True;event('background_cancel_after_chunk','1');_thread.interrupt_main();deadline=time.monotonic()+8
        while not self._cancel.is_set():
            if time.monotonic()>deadline:raise RuntimeError('CLI failed to cancel background check')
            time.sleep(.01)
    return result
check_engine.VerificationSession._run_jobs=jobs
from xeHentai import image_names,gallery_cleanup
real_move=image_names._move
commit_cancelled=False
def move(source,target,*args):
    global commit_cancelled
    result=real_move(source,target,*args)
    if source.parent.name=='.partials' and os.environ.get('XEH_LOG_COMMIT_CANCEL')=='1' and not commit_cancelled:
        commit_cancelled=True;event('original_commit_cancel','0');_thread.interrupt_main();deadline=time.monotonic()+8
        while not any(getattr(task,'_verifier',None) and task._verifier._cancel.is_set() for task in CORE._all_tasks.values()):
            if time.monotonic()>deadline:raise RuntimeError('CLI did not cancel original commit')
            time.sleep(.01)
        raise InterruptedError('injected after no-copy original move')
    return result
image_names._move=move
if CLEANUP_WARNING:
    real_clean=gallery_cleanup.clean
    def clean(folder,data,good,*args,**kw):
        result=real_clean(folder,data,good,*args,**kw)
        if str(data['gid'])=='1':result.update(status='warning',warnings=['injected owned cleanup warning'])
        return result
    gallery_cleanup.clean=clean
AUDIT_HTTP_BLOCKED=True
'''.replace('REMOVED_GALLERY',repr(removed)).replace('SITE_PAUSE',repr(site_pause)).replace('QUALITY_MODE',repr(quality)).replace('SLOW_DOWNLOAD',repr(slow_download)).replace('CLEANUP_WARNING',repr(cleanup_warning)).replace('HANDOFF_DELAY',repr(handoff_wait)).replace('IMAGE',repr(str(source))).replace('TRACE',repr(str(local/'image_requests.txt'))).replace('COLORS',repr(str(local/'native_colors.jsonl'))).replace('EVENTS',repr(str(local/'background_events.jsonl'))).replace('OBSERVED',repr(str(local/'observed_configuration.jsonl')))
            compile(custom,'launcher HTTP guard','exec');(local/'sitecustomize.py').write_text(custom,encoding='utf-8')
            bootstrap="import sitecustomize as guard\nassert guard.AUDIT_HTTP_BLOCKED\nimport runpy\nif __name__=='__main__':runpy.run_path("+repr(str(REPO/'xeH.py'))+",run_name='__main__')\n"
            (local/'xeH.py').write_text(bootstrap,encoding='utf-8')
            script=(REPO/'User'/'download.bat').read_text(encoding='utf-8-sig')
            # Same complete launcher; editable options now come from its classified config file.
            profile=dict(paths=dict(dir=str(root),runtime_dir=str(local/'runtime'),urls_file=str(url_file),cookie_file=str(cookie_file),name_aliases_file=str(local/'naming_aliases.json')),
                download=dict(download_thread_cnt=1,download_timeout=30),
                verification=dict(verify_mode='parallel',verify_cores=min(2,len(allowed_cpus())),verify_prefetch_mib=2048),
                image_naming=dict(image_name_mode='id-index-original',image_index_width=6,check_image_names=True,rename_existing_images=True),
                background_precheck=dict(background_precheck_enabled=True,background_independent_local_check=overlap or not handoff_wait),
                logging=dict(log_console_details=details,replay_diagnostics=replay),
                cleanup=dict(cleanup_temp_after_success=True),
                launcher=dict(batch_reuse=reuse),
                advanced=dict(runtime_enabled=True,sequential_galleries=True,auto_update='off'))
            if removed:
                urls=urls[:2]
                url_file.write_text(''.join(u+'\n' for u in urls),encoding='utf8')
            if site_pause:
                profile['request_control']=dict(auto_resume_after_site_limit=False,quality_request_interval=.02)
                profile['background_precheck']['background_precheck_enabled']=False
                urls=urls[:2]
                url_file.write_text(''.join(u+'\n' for u in urls),encoding='utf8')
            if quality:
                profile['quality']=dict(download_quality='prefer-original',existing_image_upgrade='smart',
                                        quality_metadata_check=True,background_quality_check=True,
                                        max_upgrade_images_per_run=None,max_upgrade_mib_per_run=None,
                                        max_quality_checks_per_run=None,reencoded_image_policy='prefer-original')
            custom_primary=local/'custom logs'/'native.log';custom_mirror=local/'custom logs'/'user mirror.log';custom_background=local/'custom logs'/'background.log'
            if multi:
                finished = root/'Finished'
                pending = root/'Pending'
                finished.mkdir()
                pending.mkdir()
                profile['paths'].update(finished_dir=str(finished),pending_delete_dir=str(pending))
                (root/'fixture0').rename(pending/'fixture0')
                (root/'fixture1').rename(finished/'fixture1')
                pending_files = {p.name:(p.stat().st_mtime_ns,p.read_bytes()) for p in (pending/'fixture0').iterdir()}
                url_file.write_text('\n'.join(urls[:2])+'\n',encoding='utf8')
            if custom_config:
                custom_primary.parent.mkdir()
                custom_primary.write_text('ERROR - [old] historical primary sentinel\n',encoding='utf-8')
                custom_mirror.write_text('historical mirror sentinel\n',encoding='utf-8')
                profile['logging'].update(log_path=str(custom_primary),log_mirror=str(custom_mirror))
                profile['background_precheck'].update(background_precheck_log=str(custom_background),background_precheck_lookahead=1)
                profile['verification'].update(verify_cores=1,verify_prefetch_mib=128)
                profile['download'].update(download_timeout=17,download_thread_cnt=2)
                profile['manifest']=dict(manifest_auto_compact=False,manifest_compression_level=0,manifest_max_decoded_mib=32)
                profile['images']=dict(image_format='original',image_quality=61)
                profile['archive']=dict(make_archive=False)
            (user/'config.py').write_text('CONFIG = '+repr(profile),encoding='utf-8')
            script,count=re.subn(r'(?m)^set "PYTHON=[^"\r\n]*"',lambda m:'set "PYTHON='+sys.executable+'"',script)
            self.assertEqual(count,1)
            def latest_run():
                runs=sorted((local/'runtime'/'runs').glob('run-*'))
                self.assertEqual(len(runs),2 if cancelled_console is not None else 1)
                return runs[-1]
            (user/'download.bat').write_bytes(script.replace('\r\n','\n').replace('\n','\r\n').encode('utf-8'))
            result=subprocess.run(['cmd.exe','/d','/c',str(user/'download.bat')],cwd=local,input=b'\r\n',capture_output=not native_tty,
                env=dict(os.environ,PYTHONPATH=str(local)+os.pathsep+str(REPO),PYTHONUTF8='1',PYTHONIOENCODING='utf-8',XEH_LOG_INJECT_CANCEL=str(int(cancel)),XEH_SKIP_FAULT='0',XEH_LOG_BG_CANCEL=str(int(cancel_background)),XEH_LOG_COMMIT_CANCEL=str(int(cancel_commit))),timeout=50)
            self.check_startup(result)
            console=(result.stdout or b'').decode('utf-8',errors='replace').replace('\r\n','\n')
            cancelled_console=None
            run=latest_run()
            full=(run/'launcher.log').read_text(encoding='utf-8')
            background_path=custom_background if custom_config else run/'background_precheck.log'
            if multi:
                self.assertEqual(result.returncode,0,console[-1700:])
                if native_tty:
                    colors = local/'native_colors.jsonl'
                    events = [json.loads(line) for line in colors.read_text().splitlines()]
                    self.assertTrue({11,13} <= {e['color'] for e in events if e['result'] and e['isatty']})
                    shutil.copyfile(colors,run/colors.name)
                else:
                    self.assertIn('Skipped (pending deletion): 1', console)
                self.assertIn('[待删除 · 已跳过]',full)
                self.assertIn('[已看完]',full)
                self.assertFalse((local/'image_requests.txt').exists())
                self.assertFalse((root/'fixture1').exists())
                self.assertEqual(pending_files,{p.name:(p.stat().st_mtime_ns,p.read_bytes()) for p in (pending/'fixture0').iterdir()})
                summary=json.loads((run/'outcome_summary.json').read_text('utf8'))
                self.assertFalse(summary['problems'])
                self.assertEqual(sorted(r['status'] for r in summary['rows']),['passed','skipped'])
                if reuse or (run/'failed_urls.txt').exists():
                    self.assertFalse((run/'failed_urls.txt').read_text().strip())
                self.assertFalse((run/'pending_urls.txt').read_text().strip())
                if reuse:
                    result=json.loads((run/'batch_result.json').read_text('utf8'))
                    self.assertEqual((result['successful'],result['skipped'],result['pending'],result['failed']),(1,1,0,0))
                if os.environ.get('XEH_TEST_LOG_ARTIFACT_DIR'):
                    shutil.copytree(run,Path(os.environ['XEH_TEST_LOG_ARTIFACT_DIR'])/label,dirs_exist_ok=True)
                return
            if removed:
                if os.environ.get('XEH_TEST_LOG_ARTIFACT_DIR'):
                    shutil.copytree(run,Path(os.environ['XEH_TEST_LOG_ARTIFACT_DIR'])/label,dirs_exist_ok=True)
                self.assertEqual(result.returncode,1,console[-2000:])
                self.assertEqual((run/'failed_urls.txt').read_text().splitlines(), [urls[1]])
                self.assertNotIn('Traceback', full)
                self.assertIn('失效画廊', full)
                self.assertIn('线上画质未知', full)
                self.assertEqual((local/'image_requests.txt').read_text().splitlines(), ['1','2'])
                rows=json.loads((run/'check_report.json').read_text(encoding='utf8'))
                row=next(r for r in rows if r['gid']=='1')
                self.assertEqual(row['status'], 'failed')
                self.assertEqual(row['local_gallery']['valid'],6)
                self.assertEqual(row['cleanup']['removed_files'],2)
                if reuse:
                    batch=json.loads((run/'batch_result.json').read_text(encoding='utf8'))
                    self.assertEqual((batch['successful'],batch['failed']), (1,1))
                    self.assertEqual(batch['outcomes'][1]['local_gallery']['status'], 'verified')
                for n in range(1,7):
                    self.assertEqual(hashlib.sha256((root/'fixture1'/('%06d.jpg'%n)).read_bytes()).hexdigest(),expected['1',n])
                for name in ('.partials','.originals'):
                    self.assertFalse((root/'fixture1'/name).exists())
                return
            if site_pause:
                self.assertEqual(result.returncode,3,console[-2000:])
                self.assertEqual((local/'image_requests.txt').read_text().splitlines(),['0']*3)
                self.assertEqual((run/'pending_urls.txt').read_text().splitlines(),urls)
                self.assertEqual((run/'failed_urls.txt').read_text().strip(),'')
                self.assertEqual(json.loads((run/'run.json').read_text())['status'],'paused')
                self.assertIn('[全局暂停]',full)
                self.assertNotIn('Traceback',full)
                self.assertNotIn('Gallery title missing',full)
                stats=json.loads((run/'network_summary.json').read_text())
                self.assertEqual((stats['pause_count'],stats['invalid_errors']),(1,3))
                if reuse:
                    batch=json.loads((run/'batch_result.json').read_text())
                    self.assertEqual((batch['successful'],batch['pending'],batch['failed']),(0,2,0))
                    self.assertEqual([r['status'] for r in batch['outcomes']],['paused','deferred'])
                if os.environ.get('XEH_TEST_LOG_ARTIFACT_DIR'):
                    shutil.copytree(run,Path(os.environ['XEH_TEST_LOG_ARTIFACT_DIR'])/label,dirs_exist_ok=True)
                return
            first_requests=[]
            if cancel or cancel_background or cancel_commit:
                first_requests=(local/'image_requests.txt').read_text().splitlines() if (local/'image_requests.txt').exists() else []
                self.assertEqual(result.returncode,1,console[-3000:])
                first_batch=json.loads((run/'batch_result.json').read_text(encoding='utf-8'))
                self.assertTrue(first_batch['interrupted'],full[-1800:]+(background_path.read_text(encoding='utf8')[-700:] if background_path.exists() else ''));self.assertTrue(first_batch['cancelled_by_user'])
                self.assertEqual(first_batch['failed']+first_batch['pending'],3)
                self.assertGreaterEqual(first_batch['pending'],2)
                self.assertEqual((run/'pending_urls.txt').read_text().splitlines(),first_batch['pending_urls'])
                self.assertNotIn('[DOWNLOAD 2/3]',console if not native_tty else full)
                self.assertNotIn('Traceback',console if not native_tty else full)
                cancelled_console=console
                result=subprocess.run(['cmd.exe','/d','/c',str(user/'download.bat')],cwd=local,input=b'\r\n',capture_output=not native_tty,
                    env=dict(os.environ,PYTHONPATH=str(local)+os.pathsep+str(REPO),PYTHONUTF8='1',PYTHONIOENCODING='utf-8',XEH_LOG_INJECT_CANCEL='0',XEH_SKIP_FAULT='1',XEH_LOG_BG_CANCEL='0',XEH_LOG_COMMIT_CANCEL='0'),timeout=50)
                self.check_startup(result)
                console=(result.stdout or b'').decode('utf-8',errors='replace').replace('\r\n','\n')
                run=latest_run()
                background_path=custom_background if custom_config else run/'background_precheck.log'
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
                if background_path.exists():shutil.copyfile(background_path,saved/'background_precheck.log')
            self.assertFalse((root/'check_report.json').exists())
            self.assertFalse((root/'check_timing.json').exists())
            self.assertFalse((run/'work').exists())
            self.assertNotEqual(json.loads((run/'run.json').read_text())['status'],'running')
            if startup_legacy:
                self.assertEqual(full.count('启动检查：精简已有画廊 Manifest（仅元数据）'),1)
                self.assertTrue((orphan/manifest_store.NAME).exists());self.assertFalse((orphan/manifest_store.LEGACY).exists())
                self.assertEqual(hashlib.sha256((orphan/'keep.jpg').read_bytes()).hexdigest(),orphan_hash)
            if custom_config:
                self.assertTrue(custom_primary.read_text(encoding='utf-8').startswith('ERROR - [old] historical primary sentinel\n'))
                self.assertTrue(custom_mirror.read_text(encoding='utf-8').startswith('historical mirror sentinel\n'))
                primary=custom_primary.read_text(encoding='utf-8').splitlines()[1:]
                mirror=custom_mirror.read_text(encoding='utf-8').splitlines()[1:]
                self.assertEqual(primary,mirror,'configured native and mirror logs must both be honored')
                native=lambda lines:[line for line in lines if re.match(r'^(?:VERB|DEBG|INFO|WARN|ERROR|CRIT)\s+- \[',line)]
                self.assertEqual(native(primary),native(full.splitlines()),'script log must contain every native record exactly once')
                self.assertNotIn('historical primary sentinel',full)
                observed=[json.loads(line) for line in (local/'observed_configuration.jsonl').read_text(encoding='utf-8').splitlines()]
                self.assertEqual(len(observed),1 if reuse else 3)
                for row in observed:
                    actual=row['values']
                    for key,expected_value in dict(manifest_auto_compact=False,manifest_compression_level=0,manifest_max_decoded_mib=32,log_path=str(custom_primary),log_mirror=str(custom_mirror),background_precheck_log=str(custom_background),verify_cores=1,verify_prefetch_mib=128,download_timeout=17,download_thread_cnt=2,image_format='original',make_archive=False,image_quality=61,cookie_file=str(cookie_file),auto_update='off').items():
                        self.assertEqual(actual[key],expected_value,(key,actual))
                        self.assertEqual(row['sources'][key],str(user/'config.py'),key)
                    self.assertEqual(actual['background_precheck_enabled'],reuse)
                    self.assertEqual(actual['urls_file'],str(url_file) if reuse else None)
                    self.assertEqual(actual['batch_progress'],reuse)
            self.assertEqual(result.returncode,1,console[-5000:]+(result.stderr or b'').decode('utf-8',errors='replace'))
            self.assertEqual((run/'failed_urls.txt').read_text(encoding='utf-8').strip(),'invalid-gallery-url')
            if reuse:
                batch=json.loads((run/'batch_result.json').read_text(encoding='utf-8'))
                self.assertEqual((batch['successful'],batch['failed'],batch['pool_creations']),(2,1,0 if cancel_commit else 1))
            if cancel_background:
                self.assertIn(first_requests,([],['1']))
                self.assertEqual((local/'image_requests.txt').read_text().splitlines(),first_requests+['2'])
            elif cancel_commit:
                self.assertEqual(first_requests,['1','2']);self.assertEqual((local/'image_requests.txt').read_text().splitlines(),first_requests,'resume must not download the already committed image again')
            else:self.assertEqual((local/'image_requests.txt').read_text().splitlines(),['1','2','2'] if cancel else ['1','2'])
            events=[json.loads(line) for line in (local/'background_events.jsonl').read_text().splitlines()]
            if reuse and not cancel and not cancel_background and not cancel_commit:
                background_done=next(row['time'] for row in events if row['kind']=='background_done' and row['gid']=='1')
                foreground_done=next(row['time'] for row in events if row['kind']=='foreground_finished' and row['gid']=='0')
                if handoff_wait and not overlap:
                    self.assertGreater(background_done,foreground_done,'delayed metadata must force a real foreground handoff wait')
                else:
                    self.assertLess(background_done,foreground_done,'background must actually finish while the first gallery is still running')
            if reuse:
                self.assertIn('后台检查完成',background_path.read_text(encoding='utf-8'))
                self.assertNotIn('后台检查完成',full)
                self.assertNotIn('后台读取画廊信息',full)
            else:self.assertFalse(background_path.exists())
            view=full if native_tty else console
            if quality:
                observed = (local/'observed_configuration.jsonl').read_text(encoding='utf-8').splitlines()
                self.assertTrue(observed)
                for line in observed:
                    values=json.loads(line)['values']
                    for key in ('max_upgrade_images_per_run','max_upgrade_mib_per_run','max_quality_checks_per_run'):
                        self.assertIsNone(values[key])
                    self.assertEqual(values['reencoded_image_policy'],'prefer-original')
                self.assertIn('画质统计',full)
                reason='[原图升级] 第 6 页' if upgrade else '[补缺] 第 6 页'
                if not cancel:
                    self.assertIn(reason,view)
                    self.assertIn(reason,full)
                    self.assertIn('已升级 1' if upgrade else '已补缺 1',full)
                    if upgrade:
                        self.assertIn('[已删除]',view)
                        self.assertIn('[画廊清理汇总]',full)
                        self.assertIn('[历史副本清理]',view)
                        for relative in ('.partials/000006.part','.originals/000006.source',
                                         '.partials/000099.part','.originals/000098.source'):
                            self.assertFalse((root/'fixture0'/relative).exists())
                self.assertNotIn('selected pages need download',full)
                self.assertIn('本轮画质',full)
                self.assertNotIn('后台画质检查',full)
                if reuse and not cancel:
                    self.assertIn('后台画质检查：取得 1 页',background_path.read_text(encoding='utf-8'))
                    self.assertEqual(sum(row['kind']=='quality_html' for row in events),1)
                self.assertEqual(read_manifest_json(root/'fixture0'/integrity.MANIFEST)['pages']['6']['source_quality']['s'],'o')
            if slow_download:
                # More than one monitor interval, including one failed attempt.
                self.assertRegex(full, r'队列 \d+R/5D, [1-9][\d.]* [KM]?B/s \(近5秒接收\) \| 进度 5/6 \| 平均 ')
                self.assertNotIn('\r',full)
                self.assertNotIn('\x1b',full)
                self.assertNotIn(' | 近5秒 ',full)
                if not native_tty:
                    self.assertIn('(近5秒接收)',console)
                    self.assertNotIn(' | 近5秒 ',console)
            for title in ('fixture0','fixture1'):self.assertEqual(view.count('作品：'+title),1,'each foreground gallery needs one visible title even without a download')
            summary=view[view.rfind('本轮需要处理的链接：'):]
            self.assertIn('URL：invalid-gallery-url',summary)
            self.assertIn('网址不够',summary)
            self.assertNotIn('\x1b',full)
            if cleanup_warning:
                self.assertIn('URL：https://exhentai.org/g/1/abcdef1234/',summary)
                self.assertIn('injected owned cleanup warning',summary)
                self.assertIn('GID:1 | fixture1',summary)
                self.assertIn('图片已验证完整',summary)

            if native_tty:
                colors=[json.loads(line) for line in (local/'native_colors.jsonl').read_text().splitlines()]
                self.assertTrue(all(c['isatty'] and c['result']==1 for c in colors))
                if quality and not cancel:
                    self.assertIn(13 if upgrade else 10,[c['color'] for c in colors])
                self.assertIn(6,[c['color'] for c in colors]);self.assertIn(12,[c['color'] for c in colors]);self.assertIn(11,[c['color'] for c in colors])
            if handoff_wait:
                waits=[line for line in view.splitlines() if '后台接管等待：当前画廊预检查' in line]
                self.assertTrue(waits,'real full BAT must print handoff heartbeat even in compact mode')
                self.assertTrue(all('[GID:1]' in line and '读取画廊信息' in line for line in waits))
                self.assertGreaterEqual(float(re.search(r'已等待([0-9.]+)秒',waits[0])[1]),4.8)
                if overlap:
                    self.assertIn('本地准备完成',waits[0])
                    self.assertIn('接管计时',view)
                    self.assertIn('HTTP',view)
                self.assertNotIn('后台接管等待',background_path.read_text(encoding='utf-8'))
                self.assertNotIn('后台接管等待',view[view.rfind('程序循环已完成'):])
            retry_view=cancelled_console if (cancel or cancel_commit) and not native_tty else view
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
                folder=root/('fixture'+gid);manifest=read_manifest_json(folder/integrity.MANIFEST)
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

    def test_library_routing_in_full_and_legacy(self):
        for reuse in (True,False):
            with self.subTest(reuse=reuse):
                self.run_case(Path(tempfile.gettempdir()), reuse=reuse, label='multi-'+str(reuse), multi=True)

    def test_final_404_local_report_in_batch_and_legacy(self):
        for reuse in (True,False):
            with self.subTest(reuse=reuse),tempfile.TemporaryDirectory() as parent:
                self.run_case(Path(parent),reuse=reuse,removed=True,label='removed_'+str(reuse))

    def test_site_pause_full_and_legacy(self):
        for reuse in (True,False):
            with self.subTest(reuse=reuse),tempfile.TemporaryDirectory() as parent:
                self.run_case(Path(parent),reuse=reuse,site_pause=True,label='pause_'+str(reuse))

    def test_full_batch_quality_upgrade_reason(self):
        with tempfile.TemporaryDirectory() as parent:
            self.run_case(Path(parent),label='quality_upgrade',quality=True,upgrade=True)

    def test_full_batch_quality_original_retry(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),label='quality_retry',quality=True)

    def test_full_batch_quality_cancel_resume(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),label='quality_cancel',quality=True,cancel=True)

    def test_full_batch_download_speed_snapshot(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),label='download_speed',slow_download=True)

    def test_full_batch_compact_ordered_retry_and_summary(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),label='local_compact')

    def test_full_bat_handoff_wait_before_session_prints_default_five_second_status(self):
        with tempfile.TemporaryDirectory() as root:
            self.run_case(Path(root),label='local_handoff_wait',handoff_wait=True)

    def test_full_bat_local_done_while_http_still_waiting(self):
        with tempfile.TemporaryDirectory() as root:
            self.run_case(Path(root),label='local_independent_wait',handoff_wait=True,overlap=True)

    def test_legacy_script_details_and_replay_remain_available(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),reuse=False,details=True,replay=True,label='local_legacy_verbose')

    def test_ordered_batch_cancellation_and_restart_keeps_preverified_pages(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),cancel=True,label='local_cancel_restart')

    def test_background_check_cancelled_via_real_cli_then_restarts(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),cancel_background=True,label='background_cancel_restart')

    def test_configured_log_paths_and_preferences_survive_full_batch(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),custom_config=True,label='custom_config_batch')

    def test_configured_logs_append_without_old_errors_failing_legacy_tasks(self):
        with tempfile.TemporaryDirectory() as parent:self.run_case(Path(parent),reuse=False,custom_config=True,label='custom_config_legacy')

    def test_original_no_copy_commit_cancel_then_new_process_resumes_without_images(self):
        with tempfile.TemporaryDirectory() as root:
            self.run_case(Path(root),label='original_commit_restart',cancel_commit=True)

    def test_final_problem_summary_includes_successful_gallery_cleanup_warning(self):
        with tempfile.TemporaryDirectory() as root:
            self.run_case(Path(root),label='cleanup_warning_summary',cleanup_warning=True)

    def test_full_bat_only_passes_launcher_control_arguments(self):
        text=(REPO/'User'/'download.bat').read_text(encoding='utf-8-sig').replace('^\n',' ')
        commands=[line for line in text.splitlines() if '"%XEH%"' in line and '"%PYTHON%"' in line]
        flags=set(re.findall(r'--[a-z][a-z-]*|(?<!\S)-l(?=\s)', '\n'.join(commands)))
        self.assertEqual(flags,{'--config','--prepare-launcher','--run-directory','--version','--replay-log','--finish-launcher','--run-exit-code'})
        self.assertEqual(text.count('--config'),1,'configuration is read once, not re-forwarded for every child')

    def test_smb_original_commit_cancel_new_process_reuses_existing_image(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('actual SMB not configured')
        self.run_case(Path(parent),label='smb_original_commit_restart',cancel_commit=True)

    def test_startup_auto_compacts_unlisted_gallery_in_full_batch_and_legacy(self):
        for reuse in (True,False):
            with tempfile.TemporaryDirectory() as root:
                self.run_case(Path(root),reuse=reuse,label='startup_auto_'+str(reuse),startup_legacy=True)

    def test_smb_full_launcher_contract(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('Set XEH_TEST_SMB_PARENT for actual SMB acceptance; not verified by local tests')
        self.run_case(Path(parent),replay=True,label='smb_replay')


if __name__=='__main__':unittest.main()
