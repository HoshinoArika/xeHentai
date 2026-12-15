"""Rolling work queues for one verification runtime. No file mutations here."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event, RLock
import time


def low_memory():
    """Best effort. Leave the configured byte limit intact even without a probe."""
    try:
        if os.name == 'nt':
            import ctypes
            class Memory(ctypes.Structure):
                _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32),
                            ('total', ctypes.c_uint64), ('available', ctypes.c_uint64),
                            ('rest', ctypes.c_uint64 * 5)]
            status = Memory()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.load >= 92 or status.available < 512 * 1024 ** 2
        elif os.path.isfile('/proc/meminfo'):
            with open('/proc/meminfo', encoding='ascii') as source:
                fields = {line.split(':')[0]: int(line.split()[1]) for line in source}
            return fields['MemAvailable'] < max(512 * 1024, fields['MemTotal'] * .08)
    except (AttributeError, KeyError, OSError, ValueError):
        pass
    return False


def ordered(items):
    """Start predicted stragglers early. Never use the estimate as validation."""
    def weight(entry):
        meta = entry[1][2] or {}
        size = meta.get('size')
        pixels = 0
        if isinstance(size, (list, tuple)) and len(size) == 2 and all(type(v) is int for v in size):
            pixels = size[0] * size[1]
        frames, length = meta.get('frames'), meta.get('bytes')
        return pixels * (frames if type(frames) is int else 1) + (length if type(length) is int else 0)
    queue = deque(sorted(items, key=weight, reverse=True))
    while queue:
        for _ in range(min(len(queue), 4)):
            yield queue.popleft()
        if queue:
            yield queue.pop()


class Lane:
    def __init__(self, session, jobs, worker, token):
        self.session = session
        self.token = token
        self.worker = worker
        self.wake = Event()
        self.todo = deque(ordered(jobs.items()) if session.options['workload_aware'] else jobs.items())
        self.ready = deque()
        self.output = deque()
        self.reading = self.submitted = 0
        self.pipeline = session.options['pipeline'] and session.options['level'] == 'full'
        self.start = time.perf_counter()
        self.first = True

    def notify(self, future):
        self.wake.set()

    def empty(self):
        return not (self.todo or self.ready or self.reading or self.submitted)


class Scheduler:
    """Any participating session may pump the queues. Only the owner accepts results."""
    def __init__(self, options, pool, budget):
        self.pool, self.budget = pool, budget
        self.cores = options['cores']
        self.width = options['io_threads']
        self.guard = options['memory_guard']
        self.share = options['background_share']
        self.lock = RLock()
        self.lanes = []
        self.readers = ThreadPoolExecutor(self.width, thread_name_prefix='xeh-read')
        self.reading, self.running = {}, {}
        self.sequence = 0
        self.pressure = False
        self.next_sample = 0.
        self.turn = dict(read=0, cpu=0)
        self.oversized = 0
        self.last = {}

    def close(self):
        self.readers.shutdown(wait=True, cancel_futures=True)

    def _choose(self, choices, kind):
        # Target concurrent slots, not a fraction of completed files: a
        # static page may finish hundreds of times faster than an animation.
        fg = [x for x in choices if not x.session.background]
        bg = [x for x in choices if x.session.background]
        if fg and bg:
            width = self.width if kind == 'read' else self.cores
            if width == 1:
                self.turn[kind] += self.share
                take_background = self.turn[kind] >= 100
                if take_background:
                    self.turn[kind] -= 100
            else:
                target = min(width-1, max(bool(self.share), round(width*self.share/100)))
                occupied = sum((x.reading if kind == 'read' else x.submitted)
                               for x in self.lanes if x.session.background)
                take_background = occupied < target
            choices = bg if take_background else fg
        key = kind, choices[0].session.background
        last = self.last.get(key, 0)
        lane = next((x for x in choices if x.token > last), choices[0])
        self.last[key] = lane.token
        return lane

    def _release(self, payload):
        if payload:
            self.budget.release(payload[3])

    def _collect(self):
        for future in [f for f in self.running if f.done()]:
            lane, key, job, size = self.running.pop(future)
            lane.submitted -= 1
            if size:
                self.budget.release(size)
            elif lane.pipeline and not job[1]:
                self.oversized -= 1
            lane.output.append((key, job, future))
            lane.wake.set()
        for future in [f for f in self.reading if f.done()]:
            lane, key, job = self.reading.pop(future)
            lane.reading -= 1
            try:
                payload = future.result()
            except Exception:
                lane.output.append((key, job, future))
                lane.wake.set()
            else:
                if payload is None:
                    lane.session.stats['prefetch_bypassed'] += 1
                lane.ready.append((key, job, payload))

    def _pump(self):
        self._collect()
        now = time.perf_counter()
        if self.guard and now >= self.next_sample:
            self.next_sample = now + .5
            self.pressure = low_memory()
        cpu_limit = max(1, self.cores // 2) if self.pressure else self.cores + max(1, self.cores // 8)
        read_limit = 1 if self.pressure else self.width
        active = []
        for lane in self.lanes:
            if lane.session._cancel.is_set():
                lane.todo.clear()
                while lane.ready:
                    self._release(lane.ready.popleft()[2])
            else:
                active.append(lane)
        while len(self.running) < cpu_limit:
            possible = [x for x in active if (x.ready and (x.ready[0][2] or not self.oversized))
                        or (not x.ready and x.todo and (not x.pipeline or x.todo[0][1][1]))]
            if not possible:
                break
            lane = self._choose(possible, 'cpu')
            if lane.ready:
                key, job, payload = lane.ready.popleft()
            else:
                key, job = lane.todo.popleft()
                payload = None
            prepared = payload[:3] + payload[4:5] if payload else None
            try:
                future = self.pool.submit(lane.worker, job + (prepared, lane.token))
            except Exception as exc:
                self._release(payload)
                lane.output.append((key, job, exc))
                lane.wake.set()
                continue
            if lane.first:
                lane.session.stats['first_submit_seconds'] += time.perf_counter() - lane.start
                lane.first = False
            if lane.pipeline and not job[1] and not payload:
                self.oversized += 1
            self.running[future] = (lane, key, job, payload[3] if payload else 0)
            lane.submitted += 1
            future.add_done_callback(lane.notify)
        # Only a bounded ready queue, even if every image is tiny. Readers can
        # block on the byte budget, but never while owning a decoder slot.
        ahead = sum(len(x.ready) for x in active) + len(self.reading)
        while len(self.reading) < read_limit and ahead < (1 if self.pressure else max(self.cores, self.width * 2)):
            possible = [x for x in active if x.pipeline and x.todo and not x.todo[0][1][1]]
            if not possible:
                break
            lane = self._choose(possible, 'read')
            key, job = lane.todo.popleft()
            future = self.readers.submit(lane.session._reader, job, self.budget)
            self.reading[future] = (lane, key, job)
            lane.reading += 1
            ahead += 1
            future.add_done_callback(lane.notify)
        for lane in self.lanes:
            s = lane.session
            with s._status_lock:
                s._status.update(submitted=lane.submitted, ready=len(lane.ready),
                                 queued=len(lane.todo), memory_pressure=self.pressure)
            for key, value in [('submitted_peak', lane.submitted), ('ready_peak', len(lane.ready)),
                               ('reader_peak', lane.reading), ('concurrent_galleries_peak', len(active))]:
                s.stats[key] = max(s.stats[key], value)
            s._sample_execution()

    def run(self, session, jobs, worker, error):
        with self.lock:
            if not self.lanes:
                self.budget.peak = self.budget.wait_peak = 0
                self.budget.wait_seconds = 0.
            self.sequence += 1
            lane = Lane(session, jobs, worker, self.sequence)
            session._lane_token = lane.token
            self.lanes.append(lane)
            before = self.budget.wait_seconds
        try:
            while True:
                lane.wake.clear()
                with self.lock:
                    self._pump()
                    output, lane.output = lane.output, deque()
                    done = lane.empty()
                for key, job, result in output:
                    if session._cancel.is_set():
                        raise InterruptedError('verification cancelled')
                    try:
                        if isinstance(result, Exception):
                            raise result
                        value = result.result()
                    except Exception as exc:
                        error(key, job, exc)
                    else:
                        session._accept(key, value)
                if session._cancel.is_set():
                    raise InterruptedError('verification cancelled')
                if done:
                    break
                now = time.perf_counter()
                if session.resume_enabled and session._dirty and now - session._background_checkpoint_at >= session.checkpoint_interval:
                    session.flush_cache(in_progress=True)
                    session._background_checkpoint_at = now
                lane.wake.wait(.05)
        except BaseException:
            session.request_cancel()
            # Leave siblings and their process pool intact. Drain work that
            # already crossed the process boundary, never publish late results.
            with self.lock:
                for future, (owner, *_) in list(self.reading.items()) + list(self.running.items()):
                    if owner is lane:
                        future.cancel()
            while True:
                lane.wake.clear()
                with self.lock:
                    self._pump()
                    if lane.empty():
                        break
                lane.wake.wait(.05)
            raise
        finally:
            with self.lock:
                self.lanes.remove(lane)
                session.stats['prefetch_peak_bytes'] = max(session.stats['prefetch_peak_bytes'], self.budget.peak)
                session.stats['budget_wait_peak'] = max(session.stats['budget_wait_peak'], self.budget.wait_peak)
                session.stats['budget_wait_seconds'] += self.budget.wait_seconds - before
                session._lane_token = None
