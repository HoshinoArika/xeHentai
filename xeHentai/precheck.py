"""Bounded background metadata/read-only local preparation for the original entry."""
from collections import OrderedDict
import copy
from dataclasses import dataclass, field
import hashlib
import json
from . import manifest as manifests
from pathlib import Path
from queue import Queue, Empty
from threading import Event, RLock, Thread, Lock
import time

from . import filters, naming, image_names, util
from .batch_index import GalleryIndex
from .check_engine import VerificationSession, signature
from .const import (TASK_STATE_WAITING, TASK_STATE_FINISHED, ERR_GALLERY_REMOVED,
                    ERR_ONLY_VISIBLE_EXH, ERR_CONNECTION_ERROR, ERR_GALLERY_UNAVAILABLE)
from .integrity import MANIFEST, legacy_pages, verify_manifest, local_path, EXTENSIONS
from .task import Task
from .util.logger import Logger


def settings(options):
    from .configuration import resolve
    options=resolve(options)
    enabled=options['background_precheck_enabled']
    ahead=options['background_precheck_lookahead']
    if type(enabled) is not bool:raise ValueError('background-precheck-enabled must be a boolean')
    if type(ahead) is not int or not 1<=ahead<=32:raise ValueError('background-precheck-lookahead must be 1..32')
    target=options.get('background_precheck_log') or str(Path(options['log_path']).with_name('background_precheck.log'))
    if enabled:
        target=Path(target).resolve()
        for key in ('log_path','log_mirror'):
            if options.get(key) and Path(options[key]).resolve()==target:
                raise ValueError('background precheck log must differ from foreground/mirror log')
    return enabled,ahead


def fingerprint(config):
    return hashlib.sha256(json.dumps(config,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def read_manifest(folder, meta, options=None):
    """Read mappings only; never create directories, repair, rename or extract archives."""
    path=manifests.path(folder)
    try:
        raw=path.read_bytes()
    except FileNotFoundError:
        from .local_adoption import discover
        pages,unknown=discover(folder,meta['gid'],meta['total'])
        extra=[p for p in folder.iterdir() if p.suffix.lower() in EXTENSIONS and p.is_file()]
        if len(extra)>len(pages):raise ValueError('legacy files need explicit page mapping; refusing to guess image order')
        return dict(gid=str(meta['gid']),total=meta['total'],pages=pages),None
    data=manifests.decode(raw,options)
    if str(data['gid'])!=str(meta['gid']):raise ValueError('gallery ID mismatch')
    manifests.pack(data)
    data['total']=meta['total']
    return data,hashlib.sha256(raw).hexdigest()


def inspect_local(folder, meta, options, session, log):
    from .configuration import resolve
    options=resolve(options)
    data,stamp=read_manifest(folder,meta,options)
    if any((folder/name).exists() for name in (image_names.JOURNAL,'.xeh-original-commit.json','.xeh-quality-commit.json')):
        return dict(status='pending-rename-recovery',manifest=stamp,valid=0,errors={})
    good,errors=verify_manifest(folder,data,session)
    if session.options['originals']:
        from .verification import _original_baseline
        session.check_many([(local_path(folder,item['original']),_original_baseline(item))
                            for item in good.values() if item.get('original')])
    pending=0
    if options['check_image_names']:
        pending=sum(row['changed'] for row in image_names.plan(folder,data,good,options))
    return dict(status='checked',manifest=stamp,valid=len(good),errors=errors,pending_names=pending,
                total=meta['total'],verification=session.summary())


@dataclass
class Job:
    guid: str
    url: str
    config: dict
    auth: str
    ready: Event = field(default_factory=Event)
    promoted: bool = False
    taken: bool = False
    metadata: dict = None
    resolved_url: str = ''
    code: int = 0
    error: str = ''
    folder: object = None
    session: object = None
    result: dict = field(default_factory=dict)
    checked_at: float = 0.
    metadata_at: float = 0.
    local_gid: str = ''
    quality_pages: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    listing_html: str = ''
    phase: str = '等待网页信息'
    scheduled: bool = False
    web_started: bool = False
    web_done: bool = False
    local_started: bool = False
    local_done: bool = False
    quality_started: bool = False
    quality_running: bool = False
    priority: bool = False
    request: object = None
    hint: object = None
    timing: dict = field(default_factory=dict)


class WorkQueue(Queue):
    """FIFO, except for a gallery that the foreground has just reached."""
    def _get(self):
        for index,job in enumerate(self.queue):
            if job.priority:
                del self.queue[index]
                return job
        return super()._get()


class Prechecker:
    def __init__(self, engine):
        self.engine=engine
        _,self.lookahead=settings(engine.cfg)
        self.ttl=engine.cfg.get("background_metadata_ttl_seconds",__import__("xeHentai.config",fromlist=["background_metadata_ttl_seconds"]).background_metadata_ttl_seconds)
        self.stop=Event();self.lock=RLock()
        self.jobs={};self.metadata_cache=OrderedDict();self.local_cache=OrderedDict()
        self.foreground_gid=None;self.foreground_folder=None;self.foreground_guid=None;self.local_active={}
        from .configuration import resolve
        self.options=resolve(engine.cfg)
        self.web_window=min(self.lookahead,self.options['background_metadata_lookahead'])
        self.meta_queue=WorkQueue();self.local_queue=WorkQueue();self.quality_queue=WorkQueue()
        self.hints_changed=Event()
        self.hint_window=[]
        self.hints={}
        # Reclaim locks when the last caller releases the URL.
        from weakref import WeakValueDictionary
        self.meta_locks=WeakValueDictionary()
        self.log=Logger(console=False)
        target=engine.cfg.get('background_precheck_log') or str(Path(engine.cfg['log_path']).with_name('background_precheck.log'))
        self.log.set_logfile(target)
        self.log.set_console_details(True)
        self.log.info('后台预检查开始；仅元数据/本地读取；前台日志不写入此文件。')
        self.library = getattr(engine, '_library', None)
        self.index = self.library or GalleryIndex(engine.cfg['dir'],self.log,self.stop.is_set,engine.cfg)
        self.stats=dict(scheduled=0,checked=0,missing_directory=0,unavailable=0,temporary=0,taken=0,metadata_reused=0)
        self.threads=[Thread(target=self._metadata_loop,name='xeh-precheck-metadata-%d'%n)
                      for n in range(min(self.options['background_metadata_workers'],self.web_window))]
        self.threads += [Thread(target=self._local_loop,name='xeh-precheck-local-%d'%n)
                         for n in range(min(self.options['background_local_workers'],self.lookahead))]
        if self.options['background_independent_local_check']:
            self.threads.append(Thread(target=self._hint_loop,name='xeh-precheck-index'))
        self.threads.append(Thread(target=self._quality_loop,name='xeh-precheck-quality'))
        for thread in self.threads:thread.start()

    def _contains(self, folder):
        return self.library.contains(folder) if self.library else folder.resolve().is_relative_to(self.index.root)

    def _auth(self):return fingerprint(dict(headers=dict(self.engine.headers),has_login=self.engine.has_login))

    def note_foreground(self, task):
        if task is not None and getattr(task,'_verified_path',None):
            self.index.note(task._verified_path)

    def schedule_after(self, current):
        if self.stop.is_set():return
        tasks=list(self.engine._all_tasks.values())
        try:position=tasks.index(current)
        except ValueError:return
        candidates=[task for task in tasks[position+1:] if task.state==TASK_STATE_WAITING]
        if self.library:
            window = candidates[:max(self.options['background_directory_lookahead'],self.lookahead)]
            try:
                eligible = set(self.library.eligible(t.gid for t in window))
            except (OSError,ValueError):
                return  # foreground will report or pause, never guess
            candidates = [t for t in window if t.gid in eligible]
        with self.lock:
            if self.options['background_independent_local_check']:
                self.hint_window=[str(t.gid) for t in candidates[:self.options['background_directory_lookahead']]
                                  if getattr(t,'gid',None) and t.config.get('verify_images',True)
                                  and t.config['dir']==self.engine.cfg['dir']]
            for offset,task in enumerate(candidates[:self.lookahead]):
                if task.guid not in self.jobs:
                    if len(self.jobs)>=self.lookahead:break
                    if Path(task.config['dir']).resolve()!=self.index.root or not task.config.get('verify_images',True):continue
                    self.jobs[task.guid]=Job(task.guid,task.url,copy.deepcopy(task.config),self._auth(),scheduled=True)
                    self.stats['scheduled']+=1
                job=self.jobs[task.guid]
                if offset<self.web_window:self._start_web(job)
                if str(task.gid) in self.hint_window[:self.options['background_manifest_lookahead']]:
                    job.hint=self.hints.get(str(task.gid))
                    self._advance(job)
            self.hints_changed.set()

    def _start_web(self,job):
        if not job.web_started:
            job.web_started=True
            self.meta_queue.put(job)

    def _advance(self,job):
        """Under self.lock, join two independent branches exactly once."""
        if job.ready.is_set():return
        if self.stop.is_set():
            if job.local_done and (job.web_done or not job.web_started):job.ready.set()
            return
        if not job.local_started:
            if job.web_done and not job.metadata:
                job.local_done=True
            elif job.web_done or job.hint:
                if (not self.options['background_local_check_during_site_wait']
                        and self.engine.site_gate.until and not job.web_done):
                    return
                job.local_started=True
                self.local_queue.put(job)
        if not (job.web_done and job.local_done):return
        if job.code:job.result['status']='unavailable'
        if (job.metadata and job.config.get('background_quality_check') and job.result.get('valid')
                and not job.promoted and self.engine.has_login and not job.error
                and job.metadata['total']==job.result['total']):
            if not job.quality_started:
                job.quality_started=True
                self.quality_queue.put(job)
            return
        job.checked_at=time.monotonic()
        job.ready.set()

    def _hint_loop(self):
        while not self.stop.is_set():
            if not self.hints_changed.wait(.1):continue
            self.hints_changed.clear()
            with self.lock:
                window=self.hint_window
            try:
                folders=self.index.directory_hints(window)
            except (OSError,ValueError,InterruptedError) as exc:
                self.log.warning('目录预查暂不可用，保留前台核对：%s',type(exc).__name__)
                continue
            hints={}
            for gid in dict.fromkeys(window[:self.options['background_manifest_lookahead']]):
                if self.stop.is_set() or window is not self.hint_window:break
                folder=folders.get(gid)
                if not folder or gid==self.foreground_gid:continue
                previous=self.hints.get(gid)
                if previous and previous[0]==folder:
                    # Retain only identity hints. locate() and inspect_local()
                    # reopen the actual manifest when a gallery reaches the window.
                    hints[gid]=previous
                    continue
                try:
                    if folder.is_symlink() or not self._contains(folder):continue
                    if any((folder/name).exists() for name in (manifests.MIGRATION,manifests.STATE,
                            image_names.JOURNAL,'.xeh-original-commit.json','.xeh-quality-commit.json')):continue
                    data=manifests.load(folder,self.engine.cfg)
                    if str(data['gid'])!=gid or not data.get('total'):continue
                    hints[gid]=(folder,dict(gid=gid,total=data['total'],title=data.get('title','')))
                except (OSError,KeyError,ValueError,TypeError):
                    continue
                with self.lock:
                    for job in self.jobs.values():
                        task=self.engine._all_tasks.get(job.guid)
                        if str(getattr(task,'gid',None))==gid and not job.local_started:
                            job.hint=hints[gid]
                            self._advance(job)
            with self.lock:
                if window is self.hint_window:self.hints=hints

    def _metadata_loop(self):
        while not self.stop.is_set():
            try:job=self.meta_queue.get(timeout=.1)
            except Empty:continue
            key=(job.url,job.auth,fingerprint(job.config))
            with self.lock:
                lock=self.meta_locks.setdefault(key,Lock())
            with lock:
                if self.stop.is_set():return
                started=time.monotonic()
                try:
                    self._fetch_metadata(job,key)
                finally:
                    with self.lock:
                        job.timing['web']=time.monotonic()-started
                        job.web_done=True
                        if not job.local_started:job.phase='等待本地准备'
                        self._advance(job)

    def _cache_metadata(self,key,value):
        with self.lock:
            self.metadata_cache[key]=value
            while len(self.metadata_cache)>self.lookahead*2:self.metadata_cache.popitem(last=False)

    def _fetch_metadata(self,job,key):
        task=Task(job.url,job.config,self.log)
        log=self.log.bind_task(task)
        try:
            if self.library and self.library.excludes(task.gid,refresh=True):
                job.result['status']='deferred';return
            existing=self.engine._all_tasks.get(job.guid)
            if existing is None or existing.state!=TASK_STATE_WAITING and not job.promoted:
                job.result['status']='deferred';return
            if job.auth!=self._auth():raise ValueError('credentials changed; defer metadata to foreground')
            with self.lock:cached=self.metadata_cache.get(key)
            if cached and time.monotonic()-cached[0]<self.ttl:
                job.metadata,job.resolved_url,job.code=copy.deepcopy(cached[1]),cached[2],cached[3]
                job.metadata_at=cached[0]  # reuse must not extend the age of the original HTTP response
                self.stats['metadata_reused']+=1
                if job.code:
                    job.result['status']='unavailable';self.stats['unavailable']+=1
                    return
            else:
                if not job.local_started:job.phase='读取画廊信息'
                log.info('后台读取画廊信息 | URL: %s',job.url)
                request=self.engine._get_httpreq(util.get_proxy_policy(job.config))
                from .configuration import resolve
                selected=resolve(job.config)
                request._background=True
                job.request=request
                request._foreground_priority=lambda:job.priority
                request.logger=log;request.retry=selected["background_request_retries"];request.timeout=min(job.config['download_timeout'],selected["background_timeout_seconds"])
                request.session.headers=dict(self.engine.headers)
                request._exit=lambda unused:self.stop.is_set()
                try:
                    for attempt in range(2):
                        if self.stop.is_set():raise InterruptedError('precheck cancelled')
                        def metadata_response(response,suc,fail):
                            if response.status_code==200 and job.config.get('background_quality_check'):
                                job.listing_html=response.text
                            return filters.flt_metadata(response,suc,fail)
                        request.request('GET',task.url,metadata_response,task.update_meta,task.set_fail)
                        if task.failcode in (ERR_ONLY_VISIBLE_EXH,ERR_GALLERY_REMOVED,ERR_GALLERY_UNAVAILABLE) and self.engine.has_login and task.migrate_exhentai():continue
                        break
                finally:request.session.close()
                if task.failcode:
                    if task.failcode in (ERR_ONLY_VISIBLE_EXH,ERR_GALLERY_REMOVED,ERR_GALLERY_UNAVAILABLE):
                        job.code=task.failcode;job.resolved_url=task.url;job.result['status']='unavailable';self.stats['unavailable']+=1
                        log.warning('后台链接不可用，跳过图片检查 | URL: %s',task.url)
                        job.metadata_at=time.monotonic()
                        self._cache_metadata(key,(job.metadata_at,None,job.resolved_url,job.code))
                        return
                    raise ValueError('temporary metadata failure: %s'%task.failcode)
                if not task.meta:raise InterruptedError('precheck metadata stopped')
                job.metadata=copy.deepcopy(task.meta);job.resolved_url=task.url
                job.metadata_at=time.monotonic()
                self._cache_metadata(key,(job.metadata_at,copy.deepcopy(job.metadata),job.resolved_url,0))
            if not job.metadata_at:job.metadata_at=time.monotonic()
        except InterruptedError:
            job.error='precheck interrupted'
        except Exception as exc:
            job.error=str(exc);self.stats['temporary']+=1
            log.warning('后台预检查暂不能确定，留待前台处理：%s | URL: %s',exc,job.url)

    def _claim_local(self,job,gid):
        while not self.stop.is_set():
            with self.lock:
                if self.foreground_gid==gid and self.foreground_guid!=job.guid:return False
                active=[other for other in self.local_active.values() if other.local_gid==gid]
                if not active:
                    job.local_gid=gid;self.local_active[job.guid]=job;return True
            if self.stop.wait(.05):raise InterruptedError('background reservation cancelled')
        raise InterruptedError('background reservation cancelled')

    def _local_loop(self):
        while not self.stop.is_set():
            try:job=self.local_queue.get(timeout=.1)
            except Empty:continue
            started=time.monotonic()
            task=Task(job.resolved_url or job.url,job.config,self.log)
            log=self.log.bind_task(task)
            try:
                if self.stop.is_set():raise InterruptedError('precheck cancelled')
                if job.code:continue
                # A duplicate URL/ID must never read a directory concurrently being changed by foreground.
                active=[other for other in list(self.engine._all_tasks.values()) if other.guid!=job.guid and
                        getattr(other,'gid',None)==task.gid and TASK_STATE_WAITING<other.state<TASK_STATE_FINISHED]
                if active:
                    job.result['status']='deferred-same-gallery';continue
                with self.lock:
                    if self.foreground_gid==task.gid and self.foreground_guid!=job.guid:
                        job.result['status']='deferred-same-gallery';continue
                job.phase='等待同作品准备'
                if not self._claim_local(job,task.gid):
                    job.result['status']='deferred-same-gallery';continue
                speculative=not job.web_done
                if speculative:
                    expected,local_meta=job.hint
                    meta=dict(local_meta,url=task.url)
                elif job.metadata:
                    meta=dict(job.metadata,gid=task.gid,url=task.url)
                else:continue
                job.phase='识别本地目录'
                job.folder=self.index.locate(meta,job.config)
                if speculative and (job.folder!=expected or not manifests.path(job.folder).is_file()):
                    job.result['status']='deferred-identity';continue
                with self.lock:
                    if self.foreground_folder==job.folder and self.foreground_guid!=job.guid:
                        job.result['status']='deferred-same-directory';continue
                    if any(other is not job and other.folder==job.folder for other in self.local_active.values()):
                        job.result['status']='deferred-same-directory';continue
                try:job.folder.stat()
                except FileNotFoundError:
                    job.result['status']='missing-directory';self.stats['missing_directory']+=1
                    log.info('本地目录不存在，跳过图片检查 | URL: %s',job.url);continue
                if any((job.folder/name).exists() for name in (image_names.JOURNAL,'.xeh-original-commit.json','.xeh-quality-commit.json')):
                    job.result['status']='pending-rename-recovery';continue
                if job.code:continue
                if speculative and any((job.folder/name).exists() for name in (manifests.STATE,manifests.MIGRATION)):
                    job.result['status']='deferred-recovery';continue
                session=VerificationSession(job.config,job.folder/'.xeh-check-cache.json',log.info,resume=True,runtime=self.engine._verification_runtime)
                with self.lock:
                    job.session=session;session.background=not job.promoted
                    session.interrupted=True  # prepared, not yet committed as a completed foreground task
                    if self.stop.is_set():session.request_cancel()
                cache_key=(task.gid,str(job.folder),fingerprint(job.config))
                with self.lock:cached=self.local_cache.get(cache_key)
                if cached:
                    session.cache=copy.deepcopy(cached)
                    session._run_validated.update(session.cache)
                job.phase='核验本地图片及命名'
                job.result=inspect_local(job.folder,meta,job.config,session,log)
                with self.lock:
                    self.local_cache[cache_key]=copy.deepcopy(session.cache)
                    while len(self.local_cache)>self.lookahead*2:self.local_cache.popitem(last=False)
                    self.stats['checked']+=1
                job.phase='保存检查点'
                session.flush_cache()
                log.info('后台检查完成：%d/%d，有待命名 %d；仍需前台接管确认 | URL: %s',
                         job.result.get('valid',0),meta['total'],job.result.get('pending_names',0),job.url)
            except InterruptedError:
                job.error='precheck interrupted'
            except Exception as exc:
                job.error=str(exc);log.warning('后台本地检查暂未完成：%s | URL: %s',exc,job.url)
            finally:
                with self.lock:
                    self.local_active.pop(job.guid,None)
                    job.phase='本地准备完成' if not job.error else '本地准备待复核'
                    job.timing['local']=time.monotonic()-started
                    job.local_done=True
                    self._advance(job)

    def _quality_loop(self):
        # Never occupy a local coordinator while waiting for website quota.
        while not self.stop.is_set():
            try:job=self.quality_queue.get(timeout=.1)
            except Empty:continue
            with self.lock:
                if job.ready.is_set():continue
                job.quality_running=True
            task=Task(job.resolved_url or job.url,job.config,self.log)
            log=self.log.bind_task(task)
            try:
                if self.library and self.library.excludes(task.gid,refresh=True):continue
                if job.promoted or not self._claim_local(job,task.gid):continue
                with self.lock:
                    if self.foreground_folder==job.folder and self.foreground_guid!=job.guid:continue
                    if any(j is not job and j.folder==job.folder for j in self.local_active.values()):continue
                meta=dict(job.metadata,gid=task.gid,url=task.url)
                session=job.session
                if not job.promoted:
                    from .quality import active, Pipeline
                    from .quality_policy import needs_check
                    from .verification import selected
                    if active(job.config):
                        task.meta=meta
                        task._local_gallery_html=job.listing_html
                        data,stamp=read_manifest(job.folder,meta,job.config)
                        if stamp != job.result['manifest']:
                            raise ValueError('manifest changed after local verification')
                        pipeline=Pipeline(self.engine,task,log,lambda:self.stop.is_set() or job.promoted)
                        pipeline.data, pipeline.folder, pipeline.plans = data, job.folder, {}
                        ids=[int(k) for k,item in data['pages'].items()
                             if k not in job.result['errors'] and selected(task,int(k))
                             and needs_check(item,job.config)
                             and not (item.get('source_quality') or {}).get('d')]
                        window=pipeline.budget.check_window(job.config,background=True)
                        ids=ids[:window]
                        if ids:
                            job.phase='后台画质检查'
                            try:
                                for fid,page in pipeline.probe(ids):
                                    job.quality_pages[fid]=page
                                    # Only the foreground coordinator may update a gallery.
                                    if stamp:
                                        item=data['pages'][str(fid)]
                                        before=item.get('source_quality')
                                        pipeline.plan(fid,page)
                                        proof=item.get('source_quality')
                                        if proof and proof != before and (proof.get('e') or proof.get('t') or proof.get('d')):
                                            path=local_path(job.folder,item['file'])
                                            cached=session.cache.get(session._key(path))
                                            if cached and cached[1].get('sha256')==item.get('sha256'):
                                                job.evidence[str(fid)]=(cached[0],proof)
                            except InterruptedError:
                                if self.stop.is_set():raise
                            log.info('后台画质检查：取得 %d 页元数据，未请求图片',len(job.quality_pages))
            except InterruptedError:
                if self.stop.is_set():job.error='precheck interrupted'
            except Exception as exc:
                job.error=str(exc)
                log.warning('后台画质检查暂未完成：%s | URL: %s',exc,job.url)
            finally:
                with self.lock:
                    self.local_active.pop(job.guid,None)
                    job.phase='准备完成'
                    job.checked_at=time.monotonic()
                    job.ready.set()

    def _wait_ready(self, job, task, reason):
        # This foreground wait exists before a verification session may be created.
        # Keep background callbacks isolated; emit only this gallery's snapshot here.
        from .configuration import resolve
        interval=resolve(task.config)['verify_progress_interval_seconds']
        started=time.monotonic();next_progress=started+interval
        while not job.ready.wait(min(.1,interval)):
            if self.stop.is_set():raise InterruptedError('precheck handoff/reservation cancelled')
            if job.scheduled and job.guid!=task.guid:
                with self.lock:
                    if job.guid not in self.local_active:return
            now=time.monotonic()
            if now<next_progress:continue
            session=job.session
            phase=job.phase
            if job.web_started and not job.web_done:
                web=getattr(job.request,'_gate_state','等待网页响应' if job.request else '排队')
                phase='读取画廊信息：%s，%s'%(web,job.phase)
            if job.local_done and session and job.result.get('status')=='checked':
                task.logger.info('后台接管等待：%s；阶段：%s；本地有效 %d/%d，已等待%.1f秒。',
                    reason,phase,job.result['valid'],job.result['total'],now-started)
            elif session is None:
                task.logger.info('后台接管等待：%s；阶段：%s；已等待%.1f秒（尚未开始图片校验）。',reason,phase,now-started)
            else:
                state=session.progress_snapshot()
                task.logger.info('后台接管等待：%s；阶段：%s/%s；已检查 %d/%d；读取 %d，执行 %d/%d；RAM %.1f/%d MiB；已等待%.1f秒，最近完成%.1f秒前。%s',
                    reason,phase,state.get('phase','准备'),state.get('completed',0),state.get('total',0),
                    state['reading'],state['executing'],session.options['cores'],state['prefetch_bytes']/(1024*1024),
                    session.options['prefetch_mib'],now-started,state['since_complete'],session.resource_text(state))
            next_progress=now+interval
        if self.stop.is_set():raise InterruptedError('precheck handoff/reservation cancelled')

    def reserve_folder(self, folder, task):
        with self.lock:
            self.foreground_folder=Path(folder)
            active=list(self.local_active.values())
        for job in active:
            if job.guid!=task.guid and job.folder==Path(folder):
                self._wait_ready(job,task,'等待同目录的后台准备')

    def take(self, task):
        with self.lock:
            self.foreground_gid=getattr(task,'gid',None)
            self.foreground_guid=task.guid
            self.foreground_folder=None
            active=list(self.local_active.values())
        for job in active:
            if job.guid!=task.guid and job.local_gid==getattr(task,'gid',None):
                self._wait_ready(job,task,'等待同作品的后台准备')
        with self.lock:
            job=self.jobs.get(task.guid)
            if job is None:return None
            job.promoted=True
            job.priority=self.options['foreground_precheck_priority']
            if job.quality_started and not job.quality_running:
                # Optional quality work must not hold a ready foreground gallery
                # behind another gallery's long network wait.
                job.checked_at=time.monotonic()
                job.ready.set()
            if not job.web_started and not job.ready.is_set() and job.scheduled:self._start_web(job)
            if job.session:
                job.session.background=False
        if not job.ready.is_set():task.logger.info('正在接管后台预检查；等待当前画廊准备完成。')
        handoff=time.perf_counter()
        self._wait_ready(job,task,'当前画廊预检查')
        wait_seconds=time.perf_counter()-handoff
        waits=getattr(job.request,'_gate_totals',{})
        if job.scheduled:
            task.logger.info('接管计时：前台等待 %.2f 秒，网页总计 %.2f 秒（限速 %.2f，站点 %.2f，网络退避 %.2f，排队 %.2f，HTTP %.2f），本地 %.2f 秒（可与网页重叠）。',
                wait_seconds,job.timing.get('web',0),waits.get('rate',0),waits.get('site',0),
                waits.get('network',0),waits.get('queue',0),waits.get('http',0),job.timing.get('local',0))
        if job.session:
            job.session.stats.update({'precheck_'+k+'_seconds':v for k,v in {**waits,**job.timing}.items()})
            job.session.stats['foreground_handoff_wait_seconds']=wait_seconds
            job.session.stats['background_ready_wait_seconds']=max(0.,time.monotonic()-job.checked_at) if job.checked_at else 0.
        with self.lock:
            self.jobs.pop(task.guid,None);job.taken=True
        compatible=job.auth==self._auth() and fingerprint(job.config)==fingerprint(task.config)
        if not compatible:
            if job.session:job.session.close()
            task.logger.info('后台准备结果配置或认证变化，按原流程重新确认。')
            return None
        if job.metadata and job.result.get('total') and job.result['total']!=job.metadata['total']:
            task.logger.info('网页页数与本地清单不同，将按当前网页范围重新核对，未变化的文件保留校验结果。')
        if self.library and job.session and job.folder:
            # A precheck proves that the directory existed. It is never permission
            # to create a replacement if it disappeared during the handoff.
            if job.result.get('manifest'):
                task._known_gallery = True
            if not job.folder.is_dir() or not self._contains(job.folder):
                job.session.cache_path = None
                job.session.close()
                job.session = None
                job.evidence.clear()
                job.result['status']='moved'
        self._checkpoint_quality(job)
        metadata_fresh=time.monotonic()-job.metadata_at<self.ttl
        if metadata_fresh:
            if job.metadata:
                task._prepared_metadata=(job.resolved_url,copy.deepcopy(job.metadata))
                if job.quality_pages:task._quality_pages=job.quality_pages
                if job.listing_html:task._local_gallery_html=job.listing_html
            elif job.code:task._prepared_failure=(job.resolved_url,job.code)
        elif job.metadata or job.code:
            task.logger.info('后台网页信息已过期，将重新获取；本轮图片校验结果保留并核对文件状态。')
        else:
            task.logger.info('后台预检查暂未得到可靠结果，按原流程处理。')
        if job.session and job.code and job.code not in (ERR_GALLERY_REMOVED, ERR_GALLERY_UNAVAILABLE):
            job.session.close()
            job.session=None
        if job.session and job.folder:
            # Normal scan reopens the manifest and checks every file signature. Changed files are decoded again.
            job.session.background=False;job.session.progress=task.logger.info;job.session.interrupted=False
            job.session.errors.clear()  # infrastructure/transient background failures must be retried, not treated as missing images
            task._verifier=job.session
        self.stats['taken']+=1
        task.logger.info('后台预检查接管：%s；有效图片 %d，待改名 %d；将核对当前文件状态。',
                         job.result.get('status','暂未确定'),job.result.get('valid',0),job.result.get('pending_names',0))
        return job

    def _checkpoint_quality(self,job):
        """At handoff or after joining workers, merge verified facts only."""
        if not job.evidence or not job.folder or job.auth!=self._auth():
            return
        folder=job.folder
        try:
            if (folder.is_symlink() or not self._contains(folder)
                    or any((folder/name).exists() for name in (image_names.JOURNAL, manifests.STATE,
                        manifests.MIGRATION,'.xeh-original-commit.json','.xeh-quality-commit.json'))):
                return
            if self.library and self.library.excludes(getattr(self.engine._all_tasks.get(job.guid),'gid',''),refresh=True):
                return
            raw=manifests.path(folder).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=job.result['manifest']:
                return
            data=manifests.decode(raw,job.config)
            saved=0
            for key,(expected,proof) in job.evidence.items():
                item=data['pages'][key]
                path=local_path(folder,item['file'])
                try:
                    if path.is_symlink() or signature(path)!=expected:
                        continue
                except FileNotFoundError:
                    continue
                item['source_quality']=proof
                saved+=1
            if saved and manifests.path(folder).read_bytes()==raw:
                manifests.save(folder,data,job.config)
                self.log.info('后台画质证据已合并 [GID:%s] %d 页',data['gid'],saved)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.log.warning('后台证据暂未保存，下次复核 [GID:%s] %s',job.local_gid,type(exc).__name__)

    def cancel(self):
        self.stop.set()
        with self.lock:
            for job in list(self.jobs.values()):
                if job.session:job.session.request_cancel()

    def close(self):
        self.cancel()
        for thread in self.threads:thread.join()
        for job in list(self.jobs.values()):
            self._checkpoint_quality(job)
            if job.session:job.session.close()
        self.jobs.clear()
        self.meta_locks.clear()
        self.log.info('后台预检查结束：%s',self.stats)
        self.log.cleanup()
