"""Bounded local verification; workers never modify images or manifests."""
from concurrent.futures.process import BrokenProcessPool
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
from threading import RLock, Event, Condition, get_native_id
from contextlib import contextmanager
import time
import zipfile

from .integrity import inspect_image, atomic_json, _json_write_lock

_assigned_cpu = None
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
    options = options or {}
    mode = options.get('verify_mode', 'serial')
    level = options.get('verify_level', 'full')
    if mode not in ('serial', 'parallel') or level not in ('full', 'hash', 'quick'):
        raise ValueError('invalid verification mode/level')
    cores = options.get('verify_cores')
    if cores is None:
        cores = min(4, len(allowed_cpus())) if mode == 'parallel' else 1
    if type(cores) is not int or cores < 1 or (mode == 'serial' and cores != 1):
        raise ValueError('serial requires 1 core; parallel requires a positive core count')
    originals = options.get('verify_originals', False)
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
    if readers is None:readers=min(8,cores)
    budget=options.get('verify_prefetch_mib',64)
    pipeline=options.get('verify_pipeline',True)
    if type(readers) is not int or not 1<=readers<=64:raise ValueError('verify-io-threads must be 1..64')
    if type(budget) is not int or not 1<=budget<=4096:raise ValueError('verify-prefetch-mib must be 1..4096')
    if type(pipeline) is not bool:raise ValueError('verify-pipeline must be a boolean')
    return dict(mode=mode,level=level,cores=cores,cpus=cpus,affinity_enforced=supported,
        originals=originals,io_threads=readers,prefetch_mib=budget,pipeline=pipeline and mode=='parallel')


def _initialize_worker(tokens):
    global _assigned_cpu
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _assigned_cpu = tokens.get(timeout=10)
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
    path, member, baseline, level = job[:4]
    prepared = job[4] if len(job)>4 else None
    start, cpu = time.perf_counter(), time.process_time()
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
            info['validation'] = dict(full=True, signature=sig, level=used_level,
                checked_at=datetime.now(timezone.utc).isoformat())
            return dict(info=info, timings=timings, cpu_seconds=time.process_time()-cpu,
                        wall_seconds=time.perf_counter()-start, pid=os.getpid(),
                        bytes_read=bytes_read, peak_rss_bytes=peak_rss(),
                        cpus=allowed_cpus() if _assigned_cpu is not None else [], level=used_level)
        if attempt:
            raise ValueError('file changed during verification')


class VerificationRuntime:
    """One process pool per active CPU configuration; batches lease it exclusively."""
    def __init__(self):
        self.lock = RLock()
        self.pool = self.tokens = None
        self.key = None
        self.closed = False
        self.created = 0

    @contextmanager
    def lease(self, options):
        start = time.perf_counter()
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
                for cpu in key: self.tokens.put(cpu)
                self.pool = ProcessPoolExecutor(len(key), mp_context=context,
                    initializer=_initialize_worker, initargs=(self.tokens,))
                self.key = key
                self.created += 1
            yield self.pool, reused, time.perf_counter()-setup, waited

    def _shutdown(self, terminate=False):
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

    def acquire(self, size, cancel):
        if size > self.limit: return False
        with self.condition:
            while self.used+size > self.limit:
                if cancel.is_set(): raise InterruptedError('verification cancelled')
                self.condition.wait(.1)
            if cancel.is_set(): raise InterruptedError('verification cancelled')
            self.used += size;self.peak=max(self.peak,self.used)
        return True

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
        self.cache_path = Path(cache_path) if cache_path else None
        self.progress = progress
        self.cache, self.errors, self.history = {}, {}, {}
        self._dirty = {}
        self._pool = self._tokens = None
        self.runtime=runtime or VerificationRuntime()
        self._owns_runtime=runtime is None
        self._read_pool=self._stat_pool=None
        self._reader_lock=RLock();self._active_readers=set()
        self._lock = RLock()
        self._cancel = Event()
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
            prefetch_peak_bytes=0,prefetch_bypassed=0,shutdown_seconds=0.)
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
        info = result['info']
        self.cache[key] = (info['validation']['signature'], info)
        self._run_validated.add(key)
        self.errors.pop(key, None)
        self.stats['quick_reused' if result['level'] == 'quick' else 'checked'] += 1
        self.stats['worker_cpu_seconds'] += result['cpu_seconds']
        self.stats['bytes_read'] += result['bytes_read']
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

    def _reader(self, job, budget):
        native_id=get_native_id()
        with self._reader_lock:self._active_readers.add(native_id)
        try:
            path=job[0]
            for attempt in range(2):
                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                before=signature(path);size=before[0]
                if not size:raise ValueError('empty file')
                if not budget.acquire(size,self._cancel):return None
                try:
                    start=time.perf_counter()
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
                        return data,before,elapsed,size
                except BaseException:
                    budget.release(size)
                    raise
                budget.release(size)
                if attempt:raise ValueError('file changed during verification')
        finally:
            with self._reader_lock:self._active_readers.discard(native_id)

    def _run_jobs(self, jobs, error):
        with self.runtime.lease(self.options) as lease:
            pool,reused,setup,waited=lease
            self._pool=pool
            self.stats['pool_reuses' if reused else 'pool_creations']+=1
            self.stats['pool_setup_seconds']+=setup
            self.stats['queue_wait_seconds']+=waited
            iterator=iter(jobs.items());pending={};readers={};exhausted=False
            pipeline=self.options['pipeline'] and self.options['level']=='full'
            budget=_ReadBudget(self.options['prefetch_mib']*1024*1024)
            if pipeline and self._read_pool is None:
                self._read_pool=ThreadPoolExecutor(self.options['io_threads'],thread_name_prefix='xeh-read')
            def submit(key,job,payload=None):
                size=payload[3] if payload else 0
                actual=job+(payload[:3],) if payload else job
                try:pending[pool.submit(_job,actual)]=(key,job,size)
                except Exception as exc:
                    if size:budget.release(size)
                    error(key,job,exc)
            def fill():
                nonlocal exhausted
                cap=self.options['io_threads']*2 if pipeline else self.options['cores']*2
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
                self._pool=None
                if getattr(self,'_pool_broken',False):self.runtime.invalidate(pool)

    def check_many(self, requests):
        """Validate a batch once. Result retrieval never repeats filesystem queries."""
        with self._lock:
            started=time.perf_counter()
            cleanup_before=self.stats['cache_write_seconds']+self.stats['shutdown_seconds']
            try:
                items={}
                for request in requests:
                    path,baseline=request[:2];member=request[2] if len(request)>2 else None
                    items[self._key(path,member)]=(path,baseline,member)
                need_stat={str(v[0]) for key,v in items.items() if key in self.cache or key in self.errors or key in self._resume_paths}
                stamp=time.perf_counter()
                def get_stat(path):
                    if self._cancel.is_set():return path,InterruptedError('verification cancelled')
                    native_id=get_native_id()
                    with self._reader_lock:self._active_readers.add(native_id)
                    try:return path,signature(path)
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
                    if isinstance(value,OSError):self.errors[key]=(None,str(value));continue
                    sig=value+([member] if member else []) if value is not None else None
                    if key in self.cache and self.cache[key][0]==sig:
                        self.stats['cache_hits']+=1;continue
                    history=self.history.get(key,{})
                    validation=history.get('validation',{}) if isinstance(history,dict) else {}
                    if not isinstance(validation,dict):validation={}
                    if key in self._resume_paths and trusted(history) and validation.get('full') is True and validation.get('signature')==sig and (not baseline or not baseline.get('sha256') or baseline['sha256']==history['sha256']):
                        self.cache[key]=(sig,history);self._run_validated.add(key);self.stats['resumed']+=1;continue
                    if key in self.errors and self.errors[key][0]==sig and sig is not None:continue
                    jobs[key]=(str(path),member,self._baseline(key,baseline),self.options['level'])
                if not jobs:return
                if self._cancel.is_set():raise InterruptedError('verification cancelled')
                self._pool_broken=False
                if self._owns_runtime and self.runtime.closed:self.runtime=VerificationRuntime()
                def error(key,job,exc):
                    if isinstance(exc,BrokenProcessPool):self._pool_broken=True
                    try:sig=signature(job[0])+([job[1]] if job[1] else [])
                    except OSError:sig=None
                    self.errors[key]=(sig,'%s: %s'%(type(exc).__name__,exc));self.stats['errors']+=1
                try:self._run_jobs(jobs,error)
                except BaseException:self.abort();raise
            except BaseException:
                if not self.interrupted:self.abort()
                raise
            finally:
                cleanup_delta=self.stats['cache_write_seconds']+self.stats['shutdown_seconds']-cleanup_before
                self.stats['check_wall_seconds']+=max(0.,time.perf_counter()-started-cleanup_delta)

    def result(self,path,member=None):
        """Use only immediately after check_many; public inspect still rechecks file state."""
        key=self._key(path,member)
        if key in self.errors:raise ValueError(self.errors[key][1])
        if key not in self.cache:raise ValueError('file has not been checked in this batch')
        return dict(self.cache[key][1])

    def inspect(self,path,baseline=None,member=None):
        self.check_many([(path,baseline,member)])
        return self.result(path,member)

    def _cancel_readers(self):
        with self._reader_lock:_cancel_sync_reads(list(self._active_readers))


    def remember(self, path, info):
        """Only for a verified file moved atomically without changing its bytes."""
        key = self._key(path)
        info = dict(info, validation=dict(info.get('validation', {}), full=True, signature=signature(path)))
        self.cache[key] = (info['validation']['signature'], info)
        self.errors.pop(key, None)
        if self._persistable(key):
            self._dirty[key] = info
        return info

    def summary(self):
        active=sum(self.stats[k] for k in ('check_wall_seconds','directory_seconds','preparation_seconds','path_seconds','cache_read_seconds','cache_write_seconds','shutdown_seconds'))
        return dict(self.stats, **self.options, active_seconds=active,session_age_seconds=time.perf_counter()-self.started,
                    elapsed_seconds=time.perf_counter()-self.started,
                    observed_cpus=sorted(self.observed_cpus), worker_processes=len(self.pids),
                    sum_worker_peak_rss_bytes=sum(self.worker_peaks.values()))

    def request_cancel(self):
        self._cancel.set()
        self._cancel_readers()

    def abort(self):
        self.interrupted=True
        self._cancel.set();self._cancel_readers()
        pool=self._pool
        if pool:self.runtime.invalidate(pool)
        elif self._owns_runtime:self.runtime.invalidate()
        self._pool=None
        self.close()

    def close(self):
        with self._lock:
            start=time.perf_counter()
            for name in ('_read_pool','_stat_pool'):
                pool=getattr(self,name)
                if pool:pool.shutdown(wait=True,cancel_futures=True);setattr(self,name,None)
            if self._owns_runtime:self.runtime.close()
            self._pool=None
            self.stats['shutdown_seconds']+=time.perf_counter()-start
            self.flush_cache()

    def flush_cache(self):
        with self._lock:
            if self.cache_path and not self.cache_path.parent.is_dir():
                self.stats['cache_skipped_missing_directory']=True
                return
            if self.cache_path and (self._dirty or self.resume_enabled):
                start=time.perf_counter()
                try:self._save_history()
                except OSError as exc:
                    self.stats['cache_write_error']=str(exc)
                    if self.progress:self.progress('Verification cache not saved; next run will recheck files: %s'%exc)
                finally:self.stats['cache_write_seconds']+=time.perf_counter()-start

    def _save_history(self):
        with _json_write_lock:
            current = {}
            try:
                current = __import__('json').loads(self.cache_path.read_text(encoding='utf-8'))
                if not isinstance(current, dict): current = {}
                files = current.get('files', {}) if current.get('version') == 2 else {}
                if not isinstance(files, dict): files = {}
            except (ValueError, OSError): files = {}
            files.update(self._dirty)
            output = dict(version=2, files=files)
            if self.resume_enabled:
                if self.interrupted:
                    output['interrupted'] = dict(level=self.options['level'], originals=self.options['originals'], files=sorted(self._run_validated))
            elif current.get('interrupted'):
                output['interrupted'] = current['interrupted']
            atomic_json(self.cache_path, output)
            self.stats['cache_write_bytes']+=self.cache_path.stat().st_size
            self.history.update(self._dirty); self._dirty.clear()

    def __enter__(self): return self
    def __exit__(self, *unused): self.close()
