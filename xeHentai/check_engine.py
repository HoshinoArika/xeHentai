"""Bounded local verification; workers never modify images or manifests."""
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
from threading import RLock, Event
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
    return dict(mode=mode, level=level, cores=cores, cpus=cpus, affinity_enforced=supported,
                originals=originals)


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
    path, member, baseline, level = job
    start, cpu = time.perf_counter(), time.process_time()
    timings = dict(read=0., structure=0., decode=0., hash=0.)
    bytes_read = 0
    for attempt in range(2):
        before = signature(path)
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
            if member:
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


class VerificationSession:
    def __init__(self, options=None, cache_path=None, progress=None, resume=False):
        self.options = settings(options)
        self.cache_path = Path(cache_path) if cache_path else None
        self.progress = progress
        self.cache, self.errors, self.history = {}, {}, {}
        self._dirty = {}
        self._pool = self._tokens = None
        self._lock = RLock()
        self._cancel = Event()
        self.resume_enabled, self.interrupted = resume, False
        self._resume_paths, self._run_validated = set(), set()
        self.started = time.perf_counter()
        self.stats = dict(checked=0, quick_reused=0, resumed=0, cache_hits=0, errors=0, bytes_read=0, worker_cpu_seconds=0.,
                          read=0., structure=0., decode=0., hash=0.)
        self.pids, self.observed_cpus = set(), set()
        self.worker_peaks = {}
        if self.cache_path and self.cache_path.exists():
            try:
                data = __import__('json').loads(self.cache_path.read_text(encoding='utf-8'))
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

    def check_many(self, requests):
        """requests: (path, expected metadata, optional ZIP member). Bounded queue."""
        with self._lock:
            jobs = {}
            for request in requests:
                path, baseline = request[:2]
                member = request[2] if len(request) > 2 else None
                key = self._key(path, member)
                try:
                    sig = signature(path) + ([member] if member else [])
                except OSError as exc:
                    self.errors[key] = (None, str(exc)); continue
                if key in self.cache and self.cache[key][0] == sig:
                    self.stats['cache_hits'] += 1; continue
                history = self.history.get(key, {})
                validation = history.get('validation', {}) if isinstance(history, dict) else {}
                if not isinstance(validation, dict): validation = {}
                if key in self._resume_paths and trusted(history) and validation.get('full') is True and validation.get('signature') == sig and (not baseline or not baseline.get('sha256') or baseline['sha256'] == history['sha256']):
                    self.cache[key] = (sig, history)
                    self._run_validated.add(key)
                    self.stats['resumed'] += 1
                    continue
                if key in self.errors and self.errors[key][0] == sig:
                    continue
                jobs[key] = (str(path), member, self._baseline(key, baseline), self.options['level'])
            if not jobs:
                return
            if self._cancel.is_set():
                raise InterruptedError('verification cancelled')
            def error(key, job, exc):
                try: sig = signature(job[0]) + ([job[1]] if job[1] else [])
                except OSError: sig = None
                self.errors[key] = (sig, '%s: %s' % (type(exc).__name__, exc))
                self.stats['errors'] += 1
            if self._pool is None:
                context = mp.get_context('spawn')
                self._tokens = context.Queue()
                for cpu in self.options['cpus']: self._tokens.put(cpu)
                self._pool = ProcessPoolExecutor(self.options['cores'], mp_context=context,
                    initializer=_initialize_worker, initargs=(self._tokens,))
            iterator = iter(jobs.items()); pending = {}
            def fill():
                while len(pending) < self.options['cores'] * 2:
                    try: key, job = next(iterator)
                    except StopIteration: break
                    try: pending[self._pool.submit(_job, job)] = (key, job)
                    except Exception as exc: error(key, job, exc)
            try:
                fill()
                while pending:
                    if self._cancel.is_set(): raise InterruptedError('verification cancelled')
                    done, _ = wait(pending, timeout=.1, return_when=FIRST_COMPLETED)
                    for future in done:
                        key, job = pending.pop(future)
                        try: self._accept(key, future.result())
                        except Exception as exc: error(key, job, exc)
                    fill()
            except BaseException:
                for future in pending: future.cancel()
                self.abort()
                raise

    def inspect(self, path, baseline=None, member=None):
        self.check_many([(path, baseline, member)])
        key = self._key(path, member)
        if key in self.errors:
            raise ValueError(self.errors[key][1])
        return dict(self.cache[key][1])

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
        return dict(self.stats, **self.options, elapsed_seconds=time.perf_counter()-self.started,
                    observed_cpus=sorted(self.observed_cpus), worker_processes=len(self.pids),
                    sum_worker_peak_rss_bytes=sum(self.worker_peaks.values()))

    def request_cancel(self):
        self._cancel.set()

    def abort(self):
        self.interrupted = True
        pool, self._pool = self._pool, None
        if pool:
            if hasattr(pool, 'terminate_workers'):
                pool.terminate_workers()
            else:
                for process in (getattr(pool, '_processes', None) or {}).values():
                    process.terminate()
                pool.shutdown(wait=True, cancel_futures=True)
        self.close()

    def close(self):
        with self._lock:
            if self._pool:
                self._pool.shutdown(wait=True, cancel_futures=True)
                self._pool = None
            if self._tokens:
                self._tokens.close(); self._tokens.join_thread(); self._tokens = None
            if self.cache_path and (self._dirty or self.resume_enabled):
                try:
                    self._save_history()
                except OSError as exc:
                    self.stats['cache_write_error'] = str(exc)
                    if self.progress:
                        self.progress('Verification cache not saved; next run will recheck files: %s' % exc)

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
            self.history.update(self._dirty); self._dirty.clear()

    def __enter__(self): return self
    def __exit__(self, *unused): self.close()
