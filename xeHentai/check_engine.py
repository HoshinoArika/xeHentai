"""Bounded local verification; workers never modify images or manifests."""
from concurrent.futures.process import BrokenProcessPool
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import hashlib
import json
from .manifest import image_info
import multiprocessing as mp
import os
from pathlib import Path
import re
from threading import RLock, Event, Condition, Thread, get_native_id
from contextlib import contextmanager
import time
import zipfile
from collections import deque

from .integrity import inspect_image, atomic_json, _json_write_lock

_assigned_cpu = None
_worker_activity = None
_worker_slot = None
from .configuration import resolve as config_values
from . import config as default_config
PROGRESS_INTERVAL = default_config.verify_progress_interval_seconds
_memory_api = None


def peak_rss():
    global _memory_api
    try:
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            if _memory_api is None:
                class Counters(ctypes.Structure):
                    _fields_ = [('cb',wintypes.DWORD),('faults',wintypes.DWORD)] + [
                        (name,ctypes.c_size_t) for name in ('peak_ws','ws','peak_paged','paged','peak_nonpaged','nonpaged','pagefile','peak_pagefile')]
                kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                kernel.GetCurrentProcess.restype = wintypes.HANDLE
                function = kernel.K32GetProcessMemoryInfo
                function.argtypes = [wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
                _memory_api = function, kernel.GetCurrentProcess(), Counters
            function, handle, counters = _memory_api
            value = counters(); value.cb = ctypes.sizeof(value)
            return value.peak_ws if function(handle,ctypes.byref(value),value.cb) else 0
        import resource, sys
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return value if sys.platform == 'darwin' else value * 1024
    except (AttributeError, ImportError, OSError):
        return 0


def allowed_cpus():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
        mask, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(), ctypes.byref(mask), ctypes.byref(system)):
            raise ctypes.WinError(ctypes.get_last_error())
        return [n for n in range(ctypes.sizeof(mask) * 8) if mask.value & (1 << n)]
    if hasattr(os, 'sched_getaffinity'):
        return sorted(os.sched_getaffinity(0))
    return list(range(os.cpu_count() or 1))


def settings(options=None):
    options = config_values(options)
    mode = options['verify_mode']
    level = options['verify_level']
    if mode not in ('serial', 'parallel') or level not in ('full', 'hash', 'quick'):
        raise ValueError('invalid verification mode/level')
    cores = options.get('verify_cores')
    if cores is None:
        cores = min(options["verify_auto_parallel_core_limit"], len(allowed_cpus())) if mode == 'parallel' else 1
    if type(cores) is not int or cores < 1 or (mode == 'serial' and cores != 1):
        raise ValueError('serial requires 1 core; parallel requires a positive core count')
    originals = options['verify_originals']
    if type(originals) is not bool:
        raise ValueError('verify_originals must be a boolean')
    available = allowed_cpus()
    raw = options.get('verify_cpu_list')
    cpus = [int(n.strip()) for n in raw.split(',')] if isinstance(raw, str) and raw else (list(raw) if raw else available[:cores])
    if len(cpus) != cores or len(set(cpus)) != cores or any(n not in available for n in cpus):
        raise ValueError('verify CPU list/count must match distinct available logical CPUs: %s' % available)
    supported = os.name == 'nt' or hasattr(os, 'sched_setaffinity')
    if raw and not supported:
        raise ValueError('explicit CPU affinity is unavailable on this platform')
    readers=options.get('verify_io_threads')
    if readers is None:readers=min(options["verify_auto_io_thread_limit"],cores)
    budget=options['verify_prefetch_mib']
    pipeline=options['verify_pipeline']
    if type(readers) is not int or not 1<=readers<=64:raise ValueError('verify-io-threads must be 1..64')
    if type(budget) is not int or not 1<=budget<=4096:raise ValueError('verify-prefetch-mib must be 1..4096')
    if type(pipeline) is not bool:raise ValueError('verify-pipeline must be a boolean')
    return dict(scheduler=options['verify_scheduler'], background_share=options['verify_background_share_percent'],
        workload_aware=options['verify_workload_aware'], memory_guard=options['verify_memory_pressure_guard'],
        show_resources=options['show_verification_resources'], show_frames=options['show_animation_progress'],
        mode=mode,level=level,cores=cores,cpus=cpus,affinity_enforced=supported,
        originals=originals,io_threads=readers,prefetch_mib=budget,pipeline=pipeline and mode=='parallel')


def _initialize_worker(tokens, activity=None):
    global _assigned_cpu, _worker_activity, _worker_slot
    _worker_activity = activity
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _assigned_cpu, _worker_slot = tokens.get(timeout=10)
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
        if not kernel.SetProcessAffinityMask(kernel.GetCurrentProcess(), 1 << _assigned_cpu):
            raise ctypes.WinError(ctypes.get_last_error())
    elif hasattr(os, 'sched_setaffinity'):
        os.sched_setaffinity(0, {_assigned_cpu})


def signature(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_dev, stat.st_ino]


def trusted(info):
    return (isinstance(info, dict) and isinstance(info.get('format'), str)
            and isinstance(info.get('sha256'), str) and re.fullmatch('[a-f0-9]{64}', info['sha256'])
            and isinstance(info.get('size'), list) and len(info['size']) == 2
            and all(type(n) is int and n > 0 for n in info['size'])
            and type(info.get('bytes')) is int and info['bytes'] > 0
            and type(info.get('frames')) is int and info['frames'] > 0)


def _job(job):
    # Advisory execution counts; submitted futures also include IPC/queue waits.
    if _worker_activity is not None: _worker_activity[_worker_slot] = job[5] if len(job)>5 else 1
    try:
        return _verify_job(job)
    finally:
        if _worker_activity is not None: _worker_activity[_worker_slot] = 0


def _verify_job(job):
    path, member, baseline, level = job[:4]
    prepared = job[4] if len(job)>4 else None
    start, cpu = time.perf_counter(), time.process_time()
    dispatch_seconds = max(0., start-prepared[3]) if prepared is not None and len(prepared)>3 else 0.
    timings = dict(read=0., structure=0., decode=0., hash=0.)
    bytes_read = 0
    for attempt in range(2):
        before = prepared[1] if prepared is not None and attempt==0 else signature(path)
        baseline = baseline if isinstance(baseline, dict) else {}
        valid = trusted(baseline)
        saved = baseline.get('validation', {})
        if not isinstance(saved, dict): saved = {}
        # ZIP signature also includes the member identity; no extraction involved.
        sig = before + ([member] if member else [])
        used_level = level
        if level == 'quick' and valid and saved.get('full') is True and saved.get('signature') == sig:
            info = {k: baseline[k] for k in ('format', 'size', 'frames', 'bytes', 'sha256') if k in baseline}
        else:
            t = time.perf_counter()
            if prepared is not None and attempt==0:
                data=prepared[0]
                timings['read']+=prepared[2]
            elif member:
                with zipfile.ZipFile(path) as archive:
                    data = archive.read(member)
            else:
                data = Path(path).read_bytes()
            timings['read'] += time.perf_counter() - t
            bytes_read += len(data)
            if not data:
                raise ValueError('empty file')
            if level == 'hash' and valid:
                t = time.perf_counter()
                digest = hashlib.sha256(data).hexdigest()
                timings['hash'] += time.perf_counter() - t
                if digest != baseline['sha256']:
                    raise ValueError('file changed since validation')
                info = {k: baseline[k] for k in ('format', 'size', 'frames')}
                info.update(bytes=len(data), sha256=digest)
            else:
                used_level = 'full'
                info = inspect_image(data, timings=timings)
        after = signature(path)
        if before == after:
            info['validation'] = dict(full=used_level == 'full' or saved.get('full') is True, signature=sig, level=used_level,
                checked_at=datetime.now(timezone.utc).isoformat())
            return dict(info=info, timings=timings, cpu_seconds=time.process_time()-cpu,
                        wall_seconds=time.perf_counter()-start, pid=os.getpid(),
                        bytes_read=bytes_read, peak_rss_bytes=peak_rss(), dispatch_seconds=dispatch_seconds,
                        cpus=allowed_cpus() if _assigned_cpu is not None else [], level=used_level)
        if attempt:
            raise ValueError('file changed during verification')


class VerificationRuntime:
    """One pool shared by compatible sessions. Legacy and serial leases remain exclusive."""
    def __init__(self):
        self.lock = RLock()
        self.admission=Condition(RLock())
        self.scheduler = self.shared_key = None
        self.participants = 0
        self.active=False
        self.foreground_waiters=0
        self.background_queue=deque()
        self.pool = self.tokens = None
        self.activity = None
        self.key = None
        self.closed = False
        self._io_gate=None
        self._io_width=None
        self.created = 0

    @contextmanager
    def io_lease(self,options,cancel):
        from threading import BoundedSemaphore
        with self.admission:
            if self._io_gate is None or (not self.participants and not self.active and self._io_width != options['io_threads']):
                self._io_width = options['io_threads']
                self._io_gate = BoundedSemaphore(self._io_width)
            gate=self._io_gate
        while not gate.acquire(timeout=.1):
            if cancel.is_set():raise InterruptedError('I/O admission cancelled')
        try:
            if cancel.is_set():raise InterruptedError('I/O admission cancelled')
            yield
        finally:gate.release()

    @contextmanager
    def lease(self, options, background=False, cancel=None):
        # A background chunk yields to waiting foreground work. One lease owns all
        # decoder CPUs, image readers and compressed-input buffers at a time.
        start=time.perf_counter()
        with self.admission:
            token=object()
            if background:self.background_queue.append(token)
            else:self.foreground_waiters+=1
            admitted=False
            try:
                while self.active or self.participants or (background and (self.foreground_waiters or self.background_queue[0] is not token)):
                    if cancel is not None and cancel.is_set():raise InterruptedError('verification cancelled while waiting for pool')
                    self.admission.wait(.05)
                if cancel is not None and cancel.is_set():raise InterruptedError('verification cancelled while waiting for pool')
                self.active=True;admitted=True
            finally:
                if background:
                    self.background_queue.remove(token)
                    if not admitted:self.admission.notify_all()
                else:self.foreground_waiters-=1
        try:
            with self._exclusive_lease(options,start) as result:yield result
        finally:
            with self.admission:
                self.active=False
                self.admission.notify_all()

    @contextmanager
    def shared(self, session):
        from .verify_scheduler import Scheduler
        options = session.options
        key = (tuple(options['cpus']), options['io_threads'], options['prefetch_mib'],
               options['memory_guard'], options['background_share'])
        start = time.perf_counter()
        with self.admission:
            while self.active or (self.participants and self.shared_key != key):
                if session._cancel.is_set():
                    raise InterruptedError('verification cancelled during admission')
                self.admission.wait(.05)
            with self._exclusive_lease(options, start) as lease:
                if self.shared_key != key:
                    if self._io_width != options['io_threads']:
                        self._io_gate = None
                    if self.scheduler:
                        self.scheduler.close()
                    self.scheduler = Scheduler(options, lease[0], _ReadBudget(options['prefetch_mib'] * 1024**2))
                    self.shared_key = key
                self.participants += 1
        try:
            yield lease, self.scheduler
        finally:
            with self.admission:
                self.participants -= 1
                if not self.participants and getattr(lease[0], '_broken', False):
                    self.invalidate(lease[0])
                self.admission.notify_all()

    @contextmanager
    def _exclusive_lease(self, options, start):
        with self.lock:
            waited = time.perf_counter()-start
            if self.closed: raise RuntimeError('verification runtime is closed')
            key = tuple(options['cpus'])
            reused = self.pool is not None and self.key == key
            setup = time.perf_counter()
            if not reused:
                self._shutdown()
                context = mp.get_context('spawn')
                self.tokens = context.Queue()
                for slot,cpu in enumerate(key): self.tokens.put((cpu,slot))
                self.activity = context.RawArray('i',len(key))
                self.pool = ProcessPoolExecutor(len(key), mp_context=context,
                    initializer=_initialize_worker, initargs=(self.tokens,self.activity))
                self.key = key
                self.created += 1
            result = self.pool, reused, time.perf_counter()-setup, waited
        yield result

    def _shutdown(self, terminate=False):
        if self.scheduler:
            self.scheduler.close()
            self.scheduler = self.shared_key = None
        pool, self.pool = self.pool, None
        if pool:
            if terminate and hasattr(pool,'terminate_workers'): pool.terminate_workers()
            elif terminate:
                for process in (getattr(pool,'_processes',None) or {}).values(): process.terminate()
                pool.shutdown(wait=True,cancel_futures=True)
            else: pool.shutdown(wait=True,cancel_futures=True)
        if self.tokens:
            self.tokens.close();self.tokens.join_thread();self.tokens=None
        self.key = None
        self.activity = None

    def invalidate(self, expected=None):
        with self.lock:
            if expected is None or self.pool is expected:self._shutdown(terminate=True)

    def close(self):
        with self.lock:
            self._shutdown()
            self.closed = True


class _ReadBudget:
    def __init__(self, limit):
        self.limit, self.used, self.peak = limit, 0, 0
        self.condition = Condition()
        self.waiters = self.wait_peak = 0
        self.wait_seconds = 0.

    def acquire(self, size, cancel):
        if size > self.limit: return False
        with self.condition:
            if self.used+size > self.limit:
                started=time.perf_counter()
                self.waiters+=1;self.wait_peak=max(self.wait_peak,self.waiters)
                try:
                    while self.used+size > self.limit:
                        if cancel.is_set(): raise InterruptedError('verification cancelled')
                        self.condition.wait(.1)
                finally:
                    self.waiters-=1;self.wait_seconds+=time.perf_counter()-started
            if cancel.is_set(): raise InterruptedError('verification cancelled')
            self.used += size;self.peak=max(self.peak,self.used)
        return True

    def snapshot(self):
        with self.condition:
            return self.used,self.waiters

    def release(self,size):
        with self.condition:
            self.used -= size
            self.condition.notify_all()


def _cancel_sync_reads(thread_ids):
    """Request cancellation of this session's own blocking Windows reader threads."""
    if os.name != 'nt': return
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenThread.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenThread.restype=wintypes.HANDLE
    kernel.CancelSynchronousIo.argtypes=[wintypes.HANDLE]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    for native_id in thread_ids:
        handle=kernel.OpenThread(0x0001,False,native_id)  # THREAD_TERMINATE
        if handle:
            try: kernel.CancelSynchronousIo(handle)
            finally: kernel.CloseHandle(handle)


class VerificationSession:
    def __init__(self, options=None, cache_path=None, progress=None, resume=False, runtime=None):
        self.options = settings(options)
        self.manifest_options={k:v for k,v in (options or {}).items() if k.startswith('manifest_')}
        self._lane_token = None
        self.background=False
        self._progress_interval=(options or {}).get("verify_progress_interval_seconds")
        self.checkpoint_interval=config_values(options)["verify_checkpoint_interval_seconds"]
        self._background_checkpoint_at=time.perf_counter()
        self.cache_path = Path(cache_path) if cache_path else None
        self.progress = progress
        self.cache, self.errors, self.history = {}, {}, {}
        self._dirty = {}
        self._retired_keys=set()
        self._saved_checkpoint = None
        self._pool = self._tokens = None
        self.runtime=runtime or VerificationRuntime()
        self._owns_runtime=runtime is None
        self._read_pool=self._stat_pool=None
        self._reader_lock=RLock();self._active_readers=set()
        self._lock = RLock()
        self._cancel = Event()
        self._status_lock=RLock()
        self._reader_phases={}
        self._status={}
        self._heartbeat_stop=Event()
        self._heartbeat_thread=None
        self._budget=None
        self._activity=None
        self.resume_enabled, self.interrupted = resume, False
        self._resume_paths, self._run_validated = set(), set()
        self.started = time.perf_counter()
        self.stats = dict(checked=0, quick_reused=0, resumed=0, cache_hits=0, errors=0, bytes_read=0, worker_cpu_seconds=0.,
                          read=0., structure=0., decode=0., hash=0.)
        self.pids, self.observed_cpus = set(), set()
        self.worker_peaks = {}
        self.stats.update(check_wall_seconds=0.,directory_seconds=0.,preparation_seconds=0.,path_seconds=0.,stat_seconds=0.,stat_queries=0,
            pool_setup_seconds=0.,queue_wait_seconds=0.,pool_creations=0,pool_reuses=0,
            cache_read_seconds=0.,cache_write_seconds=0.,cache_read_bytes=0,cache_write_bytes=0,
            prefetch_peak_bytes=0,prefetch_bypassed=0,shutdown_seconds=0.,
            concurrent_galleries_peak=0,first_submit_seconds=0.,budget_wait_seconds=0.,budget_wait_peak=0,submitted_peak=0,executing_peak=0,
            ready_peak=0,reader_peak=0,dispatch_seconds=0.,parent_cpu_seconds=0.,frames_checked=0)
        history_started=time.perf_counter()
        if self.cache_path and self.cache_path.exists():
            try:
                raw=self.cache_path.read_bytes();self.stats['cache_read_bytes']+=len(raw)
                data=json.loads(raw)
                if not isinstance(data, dict): data = {}
                if data.get('version') == 2 and isinstance(data.get('files'), dict):
                    self.history = data['files']
                    checkpoint = data.get('interrupted') or {}
                    if not isinstance(checkpoint, dict): checkpoint = {}
                    if resume and checkpoint.get('level') == self.options['level'] and checkpoint.get('originals') == self.options['originals']:
                        keys = checkpoint.get('files', [])
                        self._resume_paths = {key for key in keys if isinstance(key, str)} if isinstance(keys, list) else set()
            except (ValueError, OSError):
                pass  # No trustworthy cache: fall back to full checks.

        self.stats['cache_read_seconds']+=time.perf_counter()-history_started

    @property
    def progress_interval(self):
        return PROGRESS_INTERVAL if self._progress_interval is None else self._progress_interval

    def _key(self, path, member=None):
        return json.dumps([os.path.normcase(os.path.abspath(path)), member], ensure_ascii=False)

    def _persistable(self, key):
        path = Path(json.loads(key)[0])
        return not any(part.startswith('.convert-') or part == '.partials' for part in path.parts) and not path.name.endswith('.tmp')

    def _baseline(self, key, baseline):
        historical = self.history.get(key, {})
        if not isinstance(historical, dict): historical = {}
        if baseline and baseline.get('sha256'):
            return dict(baseline, validation=historical.get('validation', baseline.get('validation', {}))) if historical.get('sha256') == baseline['sha256'] else baseline
        return historical if trusted(historical) else (baseline or {})

    def _accept(self, key, result):
        info = image_info(result['info'])
        self.cache[key] = (info['validation']['signature'], info)
        self._run_validated.add(key)
        self.errors.pop(key, None)
        self.stats['quick_reused' if result['level'] == 'quick' else 'checked'] += 1
        self.stats['worker_cpu_seconds'] += result['cpu_seconds']
        self.stats['bytes_read'] += result['bytes_read']
        self.stats['dispatch_seconds'] += result.get('dispatch_seconds',0.)
        self.stats['frames_checked'] += info.get('frames',1) if result['level']=='full' else 0
        self._completed()
        self.worker_peaks[result['pid']] = max(self.worker_peaks.get(result['pid'],0),result['peak_rss_bytes'])
        for name, seconds in result['timings'].items():
            self.stats[name] += seconds
        self.pids.add(result['pid'])
        self.observed_cpus.update(result['cpus'] or self.options['cpus'][:1])
        if self._persistable(key):
            self._dirty[key] = info
        count = self.stats['checked'] + self.stats['quick_reused'] + self.stats['errors']
        if self.progress and (count % 100 == 0):
            self.progress('Verified %d files (%s, %d logical CPUs)' % (count, self.options['mode'], self.options['cores']))

    def _completed(self):
        aggregate=getattr(self,'_filesystem_progress',None)
        if aggregate is not None:aggregate.advance()
        with self._status_lock:
            self._status['completed']=self._status.get('completed',0)+1
            self._status['last_complete']=time.perf_counter()

    def _phase(self, name):
        with self._status_lock: self._status['phase']=name

    def _reader_phase(self, native_id, phase):
        with self._status_lock:
            if phase is None: self._reader_phases.pop(native_id,None)
            else: self._reader_phases[native_id]=phase

    def _sample_execution(self):
        activity=self._activity
        running=sum(bool(n) and (self._lane_token is None or n == self._lane_token)
                    for n in activity[:]) if activity is not None else 0
        self.stats['executing_peak']=max(self.stats['executing_peak'],running)
        return running

    def progress_snapshot(self):
        # No filesystem access and no session/runtime lease lock: works during SMB waits.
        now=time.perf_counter()
        with self._status_lock:
            state=dict(self._status)
            phases=list(self._reader_phases.values())
        budget=self._budget
        used,waiting=budget.snapshot() if budget is not None else (0,0)
        state.update(reading=phases.count('read'),reader_state=phases.count('state'),
            waiting_budget=waiting,prefetch_bytes=used,executing=self._sample_execution(),
            budget_bytes=self.options['prefetch_mib']*1024*1024,
            errors=self.stats['errors'],elapsed=now-state.get('started',now),
            since_complete=now-state.get('last_complete',now))
        state['frames_checked'] = self.stats['frames_checked']
        scheduler = self.runtime.scheduler
        if scheduler and self._activity is not None:
            tokens = {x.token: x.session.background for x in tuple(scheduler.lanes)}
            slots = [n for n in self._activity[:] if n]
            bg = sum(bool(tokens.get(n)) for n in slots)
            state.update(global_foreground=len(slots)-bg, global_background=bg)
        return state

    def resource_text(self, state):
        text = ''
        if self.options['show_resources'] and 'global_foreground' in state:
            cause = ('内存压力限流' if state.get('memory_pressure') else
                     '预读预算等待' if state['waiting_budget'] else
                     '解码校验' if state['executing'] else
                     '读取文件' if state['reading'] else
                     '等待调度' if state.get('ready') or state.get('queued') else state.get('phase','准备'))
            text += ' | 全局执行 前台 %d 后台 %d | %s' % (state['global_foreground'], state['global_background'], cause)
        if self.options['show_frames']:
            text += ' | 本轮已完成图片累计 %d 帧' % state['frames_checked']
        return text

    def _heartbeat(self):
        previous=0
        while not self._heartbeat_stop.wait(self.progress_interval):
            state=self.progress_snapshot()
            completed=state.get('completed',0)
            message=('Verification progress: %d/%d; errors %d; %.1fs elapsed; '
                '%.1fs since completion; phase %s; reading %d, reader-state %d, '
                'budget-wait %d, ready %d, submitted %d, executing %d/%d; '
                'RAM inputs %.1f/%d MiB; recent +%d') % (
                completed,state.get('total',0),state['errors'],state['elapsed'],
                state['since_complete'],state.get('phase','preparing'),state['reading'],
                state['reader_state'],state['waiting_budget'],state.get('ready',0),
                state.get('submitted',0),state['executing'],self.options['cores'],
                state['prefetch_bytes']/(1024*1024),self.options['prefetch_mib'],completed-previous)
            try: self.progress(message + self.resource_text(state))
            except Exception: self.stats['progress_callback_errors']=self.stats.get('progress_callback_errors',0)+1
            previous=completed

    @contextmanager
    def _monitor(self,total):
        if getattr(self,'_filesystem_progress',None) is not None:
            yield
            return
        now=time.perf_counter()
        with self._status_lock:
            self._status=dict(started=now,last_complete=now,total=total,completed=0,
                phase='file-state',submitted=0,ready=0)
        self._heartbeat_stop.clear()
        if self.progress:
            self._heartbeat_thread=Thread(target=self._heartbeat,name='xeh-check-progress',daemon=True)
            self._heartbeat_thread.start()
        try: yield
        finally: self._stop_heartbeat()

    def _stop_heartbeat(self):
        self._heartbeat_stop.set()
        thread=self._heartbeat_thread
        if thread is not None: thread.join();self._heartbeat_thread=None

    def _reader(self, job, budget):
        native_id=get_native_id()
        with self._reader_lock:self._active_readers.add(native_id)
        self._reader_phase(native_id,'state')
        try:
            path=job[0]
            for attempt in range(2):
                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                self._reader_phase(native_id,'state')
                before=signature(path);size=before[0]
                if not size:raise ValueError('empty file')
                self._reader_phase(native_id,'budget')
                if not budget.acquire(size,self._cancel):return None
                self._reader_phase(native_id,'read')
                try:
                    start=time.perf_counter()
                    with self.runtime.io_lease(self.options,self._cancel):
                        with open(path,'rb') as stream:
                            chunks=[];remaining=size
                            while remaining:
                                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                                chunk=stream.read(min(remaining,1024*1024))
                                if not chunk:break
                                chunks.append(chunk);remaining-=len(chunk)
                            extra=stream.read(1)
                    data=b''.join(chunks)
                    elapsed=time.perf_counter()-start
                    if not remaining and not extra and before==signature(path):
                        return data,before,elapsed,size,time.perf_counter()
                except BaseException:
                    budget.release(size)
                    raise
                budget.release(size)
                if attempt:raise ValueError('file changed during verification')
        finally:
            self._reader_phase(native_id,None)
            with self._reader_lock:self._active_readers.discard(native_id)

    @property
    def adaptive(self):
        return self.options['scheduler'] == 'adaptive' and self.options['mode'] == 'parallel'

    def _run_jobs(self, jobs, error):
        if not self.adaptive:
            return self._legacy_jobs(jobs, error)
        self._phase('pool-wait/start')
        with self.runtime.shared(self) as (lease, scheduler):
            pool, reused, setup, waited = lease
            self._activity, self._pool, self._budget = self.runtime.activity, pool, scheduler.budget
            self.stats['pool_reuses' if reused else 'pool_creations'] += 1
            self.stats['pool_setup_seconds'] += setup
            self.stats['queue_wait_seconds'] += waited
            self._phase('read/verify')
            try:
                scheduler.run(self, jobs, _job, error)
            finally:
                self._activity = self._pool = self._budget = None

    def _legacy_jobs(self, jobs, error):
        self._phase('pool-wait/start')
        with self.runtime.lease(self.options,background=self.background,cancel=self._cancel) as lease:
            pool,reused,setup,waited=lease
            self._pool=pool
            self._activity=self.runtime.activity
            self._phase('read/verify')
            self.stats['pool_reuses' if reused else 'pool_creations']+=1
            self.stats['pool_setup_seconds']+=setup
            self.stats['queue_wait_seconds']+=waited
            iterator=iter(jobs.items());pending={};readers={};exhausted=False
            pipeline=self.options['pipeline'] and self.options['level']=='full'
            budget=_ReadBudget(self.options['prefetch_mib']*1024*1024)
            self._budget=budget
            if pipeline and self._read_pool is None:
                self._read_pool=ThreadPoolExecutor(self.options['io_threads'],thread_name_prefix='xeh-read')
            def submit(key,job,payload=None):
                size=payload[3] if payload else 0
                prepared=payload[:3]+(payload[4],) if payload and len(payload)>4 else (payload[:3] if payload else None)
                actual=job+(prepared,) if payload else job
                try:pending[pool.submit(_job,actual)]=(key,job,size)
                except Exception as exc:
                    if size:budget.release(size)
                    error(key,job,exc)
            def fill():
                nonlocal exhausted
                cap=max(self.options['io_threads']*2,self.options['cores']) if pipeline else self.options['cores']*2
                while not exhausted and (len(readers)<cap if pipeline else len(pending)<cap):
                    try:key,job=next(iterator)
                    except StopIteration:exhausted=True;break
                    if pipeline and not job[1]:readers[self._read_pool.submit(self._reader,job,budget)]=(key,job)
                    else:submit(key,job)
                    if len(pending)>=self.options['cores']*2:break
            try:
                fill()
                while pending or readers or not exhausted:
                    if self._cancel.is_set():raise InterruptedError('verification cancelled')
                    for future in [f for f in pending if f.done()]:
                        key,job,size=pending.pop(future)
                        try:self._accept(key,future.result())
                        except Exception as exc:error(key,job,exc)
                        finally:
                            if size:budget.release(size)
                    for future in [f for f in readers if f.done()]:
                        if len(pending)>=self.options['cores']*2:break
                        key,job=readers.pop(future)
                        try:
                            payload=future.result()
                            if payload is None:self.stats['prefetch_bypassed']+=1
                            submit(key,job,payload)
                        except Exception as exc:error(key,job,exc)
                    fill()
                    ready=sum(f.done() for f in readers)
                    with self._status_lock:self._status.update(submitted=len(pending),ready=ready)
                    self.stats['submitted_peak']=max(self.stats['submitted_peak'],len(pending))
                    self.stats['ready_peak']=max(self.stats['ready_peak'],ready)
                    self.stats['reader_peak']=max(self.stats['reader_peak'],len(readers))
                    self._sample_execution()
                    waiting=list(pending)
                    if len(pending)<self.options['cores']*2:waiting+=list(readers)
                    if waiting:wait(waiting,timeout=.1,return_when=FIRST_COMPLETED)
            except BaseException:
                self._cancel.set()
                self._cancel_readers()
                for future in readers:future.cancel()
                for future in pending:future.cancel()
                self.runtime.invalidate(pool)
                for key,job,size in pending.values():
                    if size:budget.release(size)
                raise
            finally:
                # Reader cancellation completes before releasing its buffers or closing the pool.
                for future in readers:
                    try:
                        payload=future.result()
                        if payload:budget.release(payload[3])
                    except BaseException:pass
                self.stats['prefetch_peak_bytes']=max(self.stats['prefetch_peak_bytes'],budget.peak)
                self.stats['budget_wait_seconds']+=budget.wait_seconds
                self.stats['budget_wait_peak']=max(self.stats['budget_wait_peak'],budget.wait_peak)
                with self._status_lock:self._status.update(submitted=0,ready=0)
                self._pool=None
                self._activity=None
                self._budget=None
                if getattr(self,'_pool_broken',False):self.runtime.invalidate(pool)

    def check_many(self, requests):
        """Validate a batch once. Result retrieval never repeats filesystem queries."""
        requests=list(requests)
        with self._lock, self._monitor(len(requests)):
            return self._check_many(requests)

    def _check_many(self, requests):
        with self._lock:
            started=time.perf_counter()
            parent_cpu=time.process_time()
            cleanup_before=self.stats['cache_write_seconds']+self.stats['shutdown_seconds']
            try:
                items={}
                for request in requests:
                    path,baseline=request[:2];member=request[2] if len(request)>2 else None
                    items[self._key(path,member)]=(path,baseline,member)
                with self._status_lock:self._status['total']=len(items)
                need_stat={str(v[0]) for key,v in items.items() if key in self.cache or key in self.errors or key in self._resume_paths}
                stamp=time.perf_counter()
                def get_stat(path):
                    if self._cancel.is_set():return path,InterruptedError('verification cancelled')
                    native_id=get_native_id()
                    with self._reader_lock:self._active_readers.add(native_id)
                    try:
                        with self.runtime.io_lease(self.options, self._cancel):
                            return path,signature(path)
                    except OSError as exc:return path,exc
                    finally:
                        with self._reader_lock:self._active_readers.discard(native_id)
                if len(need_stat)>1 and self.options['io_threads']>1:
                    if self._stat_pool is None:self._stat_pool=ThreadPoolExecutor(self.options['io_threads'],thread_name_prefix='xeh-stat')
                    signatures=dict(self._stat_pool.map(get_stat,need_stat))
                else:signatures=dict(map(get_stat,need_stat))
                self.stats['stat_seconds']+=time.perf_counter()-stamp
                self.stats['stat_queries']+=len(need_stat)
                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                jobs={}
                for key,(path,baseline,member) in items.items():
                    value=signatures.get(str(path))
                    if isinstance(value,OSError):self.errors[key]=(None,str(value));self._completed();continue
                    sig=value+([member] if member else []) if value is not None else None
                    if key in self.cache and self.cache[key][0]==sig:
                        self.stats['cache_hits']+=1;self._completed();continue
                    history=self.history.get(key,{})
                    validation=history.get('validation',{}) if isinstance(history,dict) else {}
                    if not isinstance(validation,dict):validation={}
                    if key in self._resume_paths and trusted(history) and validation.get('full') is True and validation.get('signature')==sig and (not baseline or not baseline.get('sha256') or baseline['sha256']==history['sha256']):
                        self.cache[key]=(sig,image_info(history));self._run_validated.add(key);self.stats['resumed']+=1;self._completed();continue
                    if key in self.errors and self.errors[key][0]==sig and sig is not None:self._completed();continue
                    jobs[key]=(str(path),member,self._baseline(key,baseline),self.options['level'])
                if not jobs:return
                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                self._pool_broken=False
                if self._owns_runtime and self.runtime.closed:self.runtime=VerificationRuntime()
                def error(key,job,exc):
                    if isinstance(exc,BrokenProcessPool):self._pool_broken=True
                    try:sig=signature(job[0])+([job[1]] if job[1] else [])
                    except OSError:sig=None
                    self.errors[key]=(sig,'%s: %s'%(type(exc).__name__,exc));self.stats['errors']+=1;self._completed()
                try:
                    if self.adaptive:
                        return self._run_jobs(jobs, error)
                    entries=list(jobs.items())
                    batches=[];batch=[];size=0
                    limit=max(1,self.options['prefetch_mib']*1024*1024//max(1,self.options['io_threads']))
                    for key,job in entries:
                        cost=(job[2] or {}).get('bytes',0)
                        if self.background and batch and (len(batch)>=self.options['cores'] or size+cost>limit):
                            batches.append(batch);batch=[];size=0
                        batch.append((key,job));size+=cost
                    if batch:batches.append(batch)
                    for batch in batches:
                        if self._cancel.is_set():raise InterruptedError('verification cancelled')
                        self._run_jobs(dict(batch),error)
                        if self.background and time.perf_counter()-self._background_checkpoint_at>=self.checkpoint_interval:
                            self.flush_cache()
                            self._background_checkpoint_at=time.perf_counter()
                except BaseException:self.abort();raise
            except BaseException:
                if not self.interrupted:self.abort()
                raise
            finally:
                self.stats['parent_cpu_seconds']+=time.process_time()-parent_cpu
                cleanup_delta=self.stats['cache_write_seconds']+self.stats['shutdown_seconds']-cleanup_before
                self.stats['check_wall_seconds']+=max(0.,time.perf_counter()-started-cleanup_delta)

    def result(self,path,member=None):
        """Use only immediately after check_many; public inspect still rechecks file state."""
        key=self._key(path,member)
        if key in self.errors:raise ValueError(self.errors[key][1])
        if key not in self.cache:raise ValueError('file has not been checked in this batch')
        return image_info(self.cache[key][1])

    def inspect(self,path,baseline=None,member=None):
        self.check_many([(path,baseline,member)])
        return self.result(path,member)

    def _cancel_readers(self):
        with self._reader_lock:_cancel_sync_reads(list(self._active_readers))


    def remember(self, path, info, stamp=None):
        """Only for a verified file moved atomically without changing its bytes."""
        key = self._key(path)
        info = dict(image_info(info), validation=dict(info.get('validation', {}), full=info.get('validation', {}).get('full', True), signature=signature(path) if stamp is None else stamp))
        self.cache[key] = (info['validation']['signature'], info)
        self._run_validated.add(key)
        self.errors.pop(key, None)
        if self._persistable(key):
            self._dirty[key] = info
        return image_info(info)

    def retire_path(self,path):
        key=self._key(path)
        for field in ('cache','errors','history','_dirty'):getattr(self,field).pop(key,None)
        self._run_validated.discard(key);self._resume_paths.discard(key);self._retired_keys.add(key)

    def relocate_folder(self, before, after):
        """Retain same-run verified bytes after an atomic gallery-directory move."""
        before=Path(before);after=Path(after)
        def key(value):
            parts=json.loads(value);old=Path(parts[0])
            if old.is_relative_to(before):parts[0]=os.path.normcase(str(after/old.relative_to(before)))
            return json.dumps(parts,ensure_ascii=False)
        with self._lock:
            self._retired_keys.update(self.history);self._retired_keys.update(self.cache)
            for field in ('cache','errors','history','_dirty'):
                setattr(self,field,{key(k):v for k,v in getattr(self,field).items()})
            self._run_validated={key(k) for k in self._run_validated};self._resume_paths={key(k) for k in self._resume_paths}
            self._dirty.update({k:info for k,(stamp,info) in self.cache.items() if self._persistable(k)})
            if self.cache_path and self.cache_path.is_relative_to(before):self.cache_path=after/self.cache_path.relative_to(before)

    def summary(self):
        active=self.stats.get('filesystem_overhead_seconds',0.)+sum(self.stats[k] for k in ('check_wall_seconds','directory_seconds','preparation_seconds','path_seconds','cache_read_seconds','cache_write_seconds','shutdown_seconds'))
        return dict(self.stats, **self.options, active_seconds=active,
                    average_worker_cpus=self.stats['worker_cpu_seconds']/max(.000001,self.stats['check_wall_seconds']),session_age_seconds=time.perf_counter()-self.started,
                    elapsed_seconds=time.perf_counter()-self.started,
                    content_check_seconds=max(0.,self.stats['check_wall_seconds']-self.stats['queue_wait_seconds']),
                    background_ready_wait_seconds=self.stats.get('background_ready_wait_seconds',0.),
                    foreground_handoff_wait_seconds=self.stats.get('foreground_handoff_wait_seconds',0.),
                    observed_cpus=sorted(self.observed_cpus), worker_processes=len(self.pids),
                    sum_worker_peak_rss_bytes=sum(self.worker_peaks.values()))

    def request_cancel(self):
        self._cancel.set()
        self._cancel_readers()

    def abort(self):
        self.interrupted=True
        self._cancel.set();self._cancel_readers()
        pool=self._pool
        if pool and not self.adaptive:self.runtime.invalidate(pool)
        elif self._owns_runtime:self.runtime.invalidate()
        self._pool=None
        self.close()

    def close(self):
        with self._lock:
            start=time.perf_counter()
            if self._cancel.is_set(): self.interrupted=True
            self._phase('cleanup')
            for name in ('_read_pool','_stat_pool'):
                pool=getattr(self,name)
                if pool:pool.shutdown(wait=True,cancel_futures=True);setattr(self,name,None)
            if self._owns_runtime:self.runtime.close()
            self._pool=None
            self.stats['shutdown_seconds']+=time.perf_counter()-start
            self.flush_cache()
            self._stop_heartbeat()

    def flush_cache(self, in_progress=False):
        with self._lock:
            if self.cache_path and not self.cache_path.parent.is_dir():
                self.stats['cache_skipped_missing_directory']=True
                return
            checkpoint=(self.interrupted or in_progress,tuple(sorted(self._run_validated)))
            if self.cache_path and (self._dirty or self._retired_keys or (self.resume_enabled and checkpoint!=self._saved_checkpoint)):
                start=time.perf_counter()
                try:
                    self._save_history(in_progress)
                    self._saved_checkpoint=checkpoint
                except OSError as exc:
                    self.stats['cache_write_error']=str(exc)
                    if self.progress:self.progress('Verification cache not saved; next run will recheck files: %s'%exc)
                finally:self.stats['cache_write_seconds']+=time.perf_counter()-start

    def attach_gallery_caches(self, folders):
        self._gallery_cache_routes={str(Path(folder).resolve()):Path(folder)/'.xeh-check-cache.json' for folder in folders}
        for folder,path in self._gallery_cache_routes.items():
            try:
                raw=path.read_bytes();data=json.loads(raw)
                if data.get('version')!=2:continue
                self.stats['cache_read_bytes']+=len(raw)
                self.history.update(data.get('files',{}))
                checkpoint=data.get('interrupted') or {}
                if self.resume_enabled and checkpoint.get('level')==self.options['level'] and checkpoint.get('originals')==self.options['originals']:
                    self._resume_paths.update(checkpoint.get('files',[]))
            except (OSError,ValueError,AttributeError,TypeError):pass

    def _save_gallery_history(self, in_progress=False):
        # Existing global check caches are read as a compatibility fallback, never rewritten here.
        with _json_write_lock:
            for folder,path in self._gallery_cache_routes.items():
                def belongs(key):
                    try:return Path(json.loads(key)[0]).is_relative_to(Path(folder))
                    except (ValueError,TypeError,IndexError):return False
                try:
                    data=json.loads(path.read_text(encoding='utf-8'))
                    files=data.get('files',{}) if data.get('version')==2 else {}
                    if not isinstance(files,dict):files={}
                except (OSError,ValueError,AttributeError):files={}
                for key in self._retired_keys:files.pop(key,None)
                files.update({key:value for key,value in self._dirty.items() if belongs(key)})
                output=dict(version=2,files=files)
                if self.resume_enabled and (self.interrupted or in_progress):
                    retained=(self._run_validated|self._resume_paths)-self.errors.keys()
                    output['interrupted']=dict(level=self.options['level'],originals=self.options['originals'],files=sorted(key for key in retained if belongs(key)))
                if path.parent.is_dir():
                    atomic_json(path,output);self.stats['cache_write_bytes']+=path.stat().st_size
            self.history.update(self._dirty);self._dirty.clear();self._retired_keys.clear()

    def _save_history(self, in_progress=False):
        if hasattr(self,"_gallery_cache_routes"):
            return self._save_gallery_history(in_progress)
        with _json_write_lock:
            current = {}
            try:
                current = __import__('json').loads(self.cache_path.read_text(encoding='utf-8'))
                if not isinstance(current, dict): current = {}
                files = current.get('files', {}) if current.get('version') == 2 else {}
                if not isinstance(files, dict): files = {}
            except (ValueError, OSError): files = {}
            for key in self._retired_keys:files.pop(key,None)
            files.update(self._dirty)
            output = dict(version=2, files=files)
            if self.resume_enabled:
                if self.interrupted or in_progress:
                    retained=(self._run_validated | self._resume_paths)-self.errors.keys()
                    output['interrupted'] = dict(level=self.options['level'], originals=self.options['originals'], files=sorted(retained))
            elif current.get('interrupted'):
                output['interrupted'] = current['interrupted']
            atomic_json(self.cache_path, output)
            self.stats['cache_write_bytes']+=self.cache_path.stat().st_size
            self.history.update(self._dirty); self._dirty.clear();self._retired_keys.clear()

    def __enter__(self): return self
    def __exit__(self, *unused): self.close()
