"""Quality processing in the existing task, after local verification."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from html import unescape
from pathlib import Path
from threading import Lock, BoundedSemaphore, Condition
from urllib.parse import urljoin, urlsplit
import hashlib
import json
import re
import time

from .site_gate import SiteStopped
from .partial import Partial, Conflict
import requests
from dataclasses import dataclass, replace
from .proxy import PoolException
from .errors import PageError, TransferFailure, diagnostic, transport_error, transport_kind
from . import filters, util, quality_policy as policy, quality_upgrade as upgrade
from .const import ERR_QUOTA_EXCEEDED, RE_IMGHASH, XEH_STATE_FULL_EXIT, TASK_STATE_PAUSED, TASK_STATE_WAITING
from .integrity import MANIFEST, atomic_json, local_path
from .worker import TransferMeter, speed_checker


def duration(seconds):
    hours, rest = divmod(max(0, int(seconds)), 3600)
    return '%02d:%02d:%02d' % (hours, rest//60, rest%60)


class Unavailable(Exception):
    """Diagnostic safe for display, no temporary addresses."""


class Retryable(Unavailable):
    pass


class Expired(Unavailable):
    pass


class Limit(Unavailable):
    pass


@dataclass
class Attempt:
    attempt: int = 0
    refreshes: int = 0
    refresh: bool = False
    fallback: bool = False
    reserved: bool = False
    rescue: bool = False
    reason: str = ''


@dataclass
class Retry:
    delay: float


class Budget:
    """One foreground writer per launcher; sequential BAT children share a ledger."""
    def __init__(self, options):
        self.lock = Lock()
        self.slots = BoundedSemaphore(max(1, options['download_thread_cnt']))
        self.admission = Condition()
        self.free_metadata = options['quality_metadata_threads']
        self.foreground_waiters = 0
        self.durations = []
        self.path = None
        self.count = self.used = self.checks = 0
        self.check_cap = options['max_quality_checks_per_run']
        self.bad_pages = 0
        self.bad_page_limit = options['site_anomaly_threshold']
        self.quota = False
        self.maximum = options['max_upgrade_images_per_run']
        mib = options['max_upgrade_mib_per_run']
        self.cap = None if mib is None else mib * 1048576
        if options.get('run_directory'):
            self.path = Path(options['run_directory'])/'work'/'quality-budget.json'
            if self.path.exists():
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                self.checks = saved.get('checks',0)
                self.count, self.used, self.quota = saved['count'], saved['bytes'], saved['quota']

    def save(self):
        if self.path:
            self.path.parent.mkdir(exist_ok=True)
            atomic_json(self.path, dict(count=self.count, bytes=self.used, quota=self.quota, checks=self.checks))

    @contextmanager
    def metadata(self, pipeline):
        """Yield spare capacity to prechecks without displacing a foreground waiter."""
        foreground = pipeline.stop is None
        with self.admission:
            self.foreground_waiters += int(foreground)
            try:
                while not self.free_metadata or (not foreground and self.foreground_waiters):
                    pipeline.check()
                    self.admission.wait(.2)
                pipeline.check()
                self.free_metadata -= 1
            finally:
                self.foreground_waiters -= int(foreground)
        try:
            yield
        finally:
            with self.admission:
                self.free_metadata += 1
                self.admission.notify_all()

    def exhausted(self):
        with self.lock:
            self.quota = True
            self.save()

    def observe_page(self, ok):
        with self.lock:
            self.bad_pages = 0 if ok else self.bad_pages + 1
            if self.bad_pages >= self.bad_page_limit:
                raise SiteStopped('连续无法识别图片页，暂停画质查询，请检查登录或网站提示')

    def remaining(self):
        if self.quota:
            return 0
        if self.cap is not None and self.used >= self.cap:
            return 0
        return None if self.maximum is None else max(0,self.maximum-self.count)

    def check_window(self, options, background=False):
        with self.lock:
            n = self.remaining()
            if self.quota:
                return 0
            if self.cap == 0 or self.maximum == 0 or options['continue_quality_check_after_budget']:
                n = None
            if n:
                n += options['quality_check_lookahead']
            if background:
                n = min(n if n is not None else 32, options['quality_check_lookahead'])
            if self.check_cap is not None:
                left = max(0, self.check_cap-self.checks)
                n = min(n,left) if n is not None else left
            return n

    def probe_page(self):
        with self.lock:
            if self.check_cap is not None and self.checks >= self.check_cap:
                raise Limit('本轮画质查询预算已用完')
            self.checks += 1
            if self.check_cap is not None:
                self.save()

    def reserve(self, amount=0, page=False):
        with self.lock:
            if self.quota:
                raise Limit('站点配额不足，暂停升级')
            if (page and self.maximum is not None and self.count >= self.maximum or
                    self.cap is not None and (self.used >= self.cap or self.used + amount > self.cap)):
                raise Limit('本轮升级预算已达上限或剩余额度不足')
            self.count += int(page)
            self.used += amount
            self.save()


def active(opts):
    enabled = (opts.get('download_quality', 'standard') != 'standard' or
               any(opts.get(k,'inherit') != 'inherit' for k in ('resampled_image_policy','reencoded_image_policy')))
    return enabled and opts.get('verify_images', True)


def digest(path, cancel):
    result = hashlib.sha1(usedforsecurity=False)
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            cancel()
            result.update(block)
    return result.hexdigest()


class Pipeline:
    def __init__(self, engine, task, log, stop=None):
        self.task, self.engine, self.log = task, engine, log
        self.opts, self.stop = task.config, stop
        with engine._state_lock:
            if not hasattr(engine, '_quality_budget'):
                engine._quality_budget = Budget(self.opts)
            self.budget = engine._quality_budget
        self.satisfied = set()
        self.preview_allowed = (self.opts['download_quality']!='original-only'
                                and self.opts['allow_preview_fallback'])
        self.meter = TransferMeter()
        self.cache = {n:p for n,p in getattr(task, '_quality_pages', {}).items()
                      if time.monotonic()-p.fetched < self.opts.get('background_metadata_ttl_seconds',300)}
        self.last_log = self.last_draw = 0.
        self.done = self.total = 0
        self.touched = set()
        self.issues = {}
        self.retryable = {}
        self.retry_metadata = {}
        self.completed_scratch = set()
        self.pending_copies = {}
        self.count = Counter()
        self.sources = {}
        self.cache_hits = 0
        self.transfers = {}
        self.attempts = {}
        self.delayed = {}
        self.copies = []
        self.inflight = set()
        self.started_jobs = self.finished_jobs = 0
        self.repairs = set()
        self.announced = set()
        self.actions = {}
        self.upgrade_reasons = {}
        self.queue_limit = self.opts['download_thread_cnt'] + min(32, self.opts['quality_check_lookahead'])
        self.clock_start = time.monotonic()
        self.aborting = False
        self.strict = self.opts['download_quality']=='original-only'

    def cancelled(self):
        return (self.aborting or self.engine._exit >= XEH_STATE_FULL_EXIT or self.task.state == TASK_STATE_PAUSED or
                getattr(self.task, '_verification_cancel_requested', False) or
                (self.stop is not None and self.stop()))

    def check(self):
        if self.cancelled():
            raise InterruptedError('quality check cancelled')

    @contextmanager
    def request(self, binary=False):
        self.check()
        if self.budget.quota and self.opts['original_quota_policy']=='stop':
            raise Limit('配额耗尽，已停止本轮后续请求')
        req = self.engine._get_httpreq(util.get_proxy_policy(self.opts))
        req.session.headers = dict(self.engine.headers)
        req.logger = self.log
        req._quality_request = True
        req._gid = str(self.task.gid)
        # There is already an explicit budget here. Prevent urllib3 from
        # silently retrying a site request inside a single gate admission.
        from urllib3.util.retry import Retry as AdapterRetry
        for adapter in req.session.adapters.values():
            adapter.max_retries = AdapterRetry(0, read=False)
        req._background = self.stop is not None
        req._exit = lambda unused: self.cancelled()
        if self.stop is not None:
            req.retry = self.opts['background_request_retries']
            req.timeout = self.opts['background_timeout_seconds']
        else:
            req.retry = 1 if binary else self.engine.cfg['worker_request_retries']
            if binary:
                req.timeout = self.opts['download_timeout']
        try:
            while not self.budget.slots.acquire(timeout=.2):
                self.check()
            try:
                self.check()
                yield req
            finally:
                self.budget.slots.release()
        finally:
            req.session.close()

    def failed(self, result):
        code = result[0] if isinstance(result, tuple) else result
        if code == ERR_QUOTA_EXCEEDED:
            self.budget.exhausted()
            raise Limit('站点配额不足')
        from .const import ERR_SCAN_REGEX_FAILED
        if code == ERR_SCAN_REGEX_FAILED:
            raise Unavailable('图片页面结构不完整，无法识别下载地址')
        raise Unavailable('请求失败，错误码 %s' % code)

    def listing(self, needed):
        task = self.task
        urls = getattr(task, '_quality_urls', {})
        size = max(1, int(task.meta.get('thumbnail_cnt') or 40))
        mpv = task.meta.get('use_multipage_viewer')

        def collect(html):
            for href in re.findall(r"""href\s*=\s*["']([^"']+)["']""", html, re.I):
                url = urljoin(task.url, unescape(href))
                p = urlsplit(url)
                match = re.fullmatch(r'/s/[a-f0-9]{10}/(\d+)-(\d+)', p.path)
                if (match and match[1]==str(task.gid) and p.netloc==urlsplit(task.url).netloc
                        and p.scheme in ('http','https')):
                    urls[int(match[2])] = url

        def receive(response, suc, fail):
            if response.status_code != 200:
                self.failed(response.status_code)
            if mpv:
                filters.flt_pageurl_mpv(response, lambda url: urls.update({int(url.rsplit('-',1)[1]):url}), fail)
            else:
                collect(response.text)

        html = getattr(task, '_local_gallery_html', '')
        if html and not mpv:
            collect(html)
        for number in sorted({0 if mpv else (fid-1)//size for fid in needed if fid not in urls}):
            self.check()
            url = task.mpv_url() if mpv else task.url.rstrip('/')+'/?p='+str(number)
            try:
                with self.budget.metadata(self), self.request() as req:
                    req.request('GET', url, receive, None, self.failed)
            except Unavailable as exc:
                self.log.warning('读取画质索引失败：%s', exc)
        task._quality_urls = urls
        return urls

    def describe(self, fid, url):
        if fid in self.cache:
            page = self.cache.pop(fid)
            if time.monotonic()-page.fetched < self.opts.get('background_metadata_ttl_seconds',300):
                self.cache_hits += 1
                return page
            url = url or self.listing([fid]).get(fid)
        if self.budget.bad_pages >= self.budget.bad_page_limit:
            raise SiteStopped('网页持续异常，本轮停止查询')
        if not url:
            raise Unavailable('无法获取该页地址')
        if self.stop is not None or str(fid) in self.data['pages']:
            self.budget.probe_page()
        self.count['queried'] += 1
        found = []

        def receive(response, suc, fail):
            if response.status_code == 509:
                self.failed(ERR_QUOTA_EXCEEDED)
            if response.status_code != 200 or urlsplit(response.url).path != urlsplit(url).path:
                if response.status_code in (408,500,502,503,504,600):
                    raise Retryable('图片页连接失败，等待补救')
                raise Unavailable('图片页不可用或登录失效')
            if re.search(r'please (?:log|sign) in to (?:view|continue)|<form[^>]+(?:captcha|challenge-form)', response.text, re.I):
                self.engine.site_gate.stopped = True
                raise SiteStopped('请先在浏览器确认登录或完成站点验证')
            def ready(result):
                page = policy.describe(response.text, url, result[0], result[2], self.task.gid, fid)
                # The parser builds nl= from the validated detail page. Avoid
                # accumulating previous reload parameters across refreshes.
                base = urlsplit(url)
                reload_url = base._replace(query=urlsplit(result[1]).query.split('&')[-1],fragment='').geturl()
                found.append(replace(page,reload_url=reload_url))
            def invalid(code):
                self.budget.observe_page(False)
                fail(code)
            filters.flt_imgurl_wrapper(False)(response, ready, invalid)

        with self.budget.metadata(self), self.request() as req:
            req._page = fid
            req.request('GET', url, receive, None, self.failed)
        if not found:
            self.check()
            raise Unavailable('无法识别图片页')
        self.budget.observe_page(True)
        return found[0]

    def _action(self, fid):
        if str(fid) in self.data['pages']:
            return '原图升级'
        return '修复' if fid in self.repairs else '补缺'

    def _explain(self, fid, page, duplicate=False):
        kind = self._action(fid)
        if kind == '原图升级':
            old = self.data['pages'][str(fid)]
            source = policy.source_state(old)
            if source == 'resampled':
                reason = '本地是缩放版'
                if old.get('size') and page.dimensions:
                    reason += '，%d×%d → %d×%d' % (*old['size'], *page.dimensions)
            elif source == 'reencoded':
                reason = '本地是同尺寸转码版'
            else:
                reason = self.upgrade_reasons.get(fid, '按版本偏好核对原始文件')
        else:
            reason = '本地文件未通过校验' if kind == '修复' else '本地缺页'
        target = ''
        if duplicate:
            kind, reason = '本地复用', kind + '，重复页等待本地原图复制'
        else:
            urls = self._download_urls(page, kind == '原图升级')
            if urls:
                target = '原图' if page.digest or urls[0] == page.full else '展示图'
                reason += '，排队下载' + target
            else:
                reason += '，当前没有符合设置的可用下载地址'
        signature = (kind,reason.split('，')[0],target)
        visible = signature not in self.announced or self.log.console_details
        self.announced.add(signature)
        self.log.activity(kind, '[%s] 第 %d 页 · %s',kind,fid,reason,_console=visible)

    def _activity(self):
        if self.engine.site_gate.until:
            return ('网站限制','网站限制') if self.engine.site_gate.kind=='site' else ('等待','异常等待')
        if self.delayed and not self.transfers:
            return '等待', '等待局部重试'
        if self.transfers:
            active = Counter(self.actions[fid] for fid in self.transfers.values())
            return next(iter(active)), ' / '.join('%s %d' % pair for pair in active.items()) + ' 待完成'
        return '检查', '画质检查'

    def _overview(self, pending):
        if not pending:
            self.log.activity('检查','[检查] 选定范围无待查询页，本轮无需请求图片。')
            return
        reasons = Counter()
        for fid in pending:
            item = self.data['pages'].get(str(fid))
            reasons[policy.source_state(item) if item else self._action(fid)] += 1
        self.log.activity('检查','[检查] 待处理 %d 页 · 缺页 %d · 校验异常 %d · 缩放版 %d · 同尺寸转码 %d · 来源待确认 %d',
                          len(pending),reasons['补缺'],reasons['修复'],reasons['resampled'],
                          reasons['reencoded'],reasons['unknown'])

    def progress(self, phase, force=False):
        now = time.monotonic()
        if not force and now-self.last_draw < .48:
            return
        self.last_draw = now
        recent, avg, idle = self.meter.sample()
        completed = self.done + getattr(self, 'offset', 0)
        total = getattr(self, 'pending_total', self.total)
        kind, action = self._activity()
        if phase == '画质索引' and not self.transfers and kind == '检查':
            action = '读取画质索引'
        elif completed == total and kind == '检查':
            action = '查询完成'
        text = '[GID:%s] [%s] 查询 %d/%d' % (self.task.gid, action, completed, total)
        if self.started_jobs:
            text += ' | 下载处理 %d/%d' % (self.finished_jobs,self.started_jobs)
            if not self.engine.site_gate.until and self.engine.site_gate.network_until <= self.engine.site_gate.now():
                text += ' | 近5秒 %s/s | 平均 %s/s' % (util.human_size(recent),util.human_size(avg))
            if (self.transfers and not self.engine.site_gate.until and
                    self.engine.site_gate.network_until <= self.engine.site_gate.now() and
                    idle is not None and idle >= 2):
                text += ' | 已%d秒未收数据' % idle
        elapsed = max(.001, now-self.clock_start)
        gate = self.engine.site_gate
        text += ' | 已补缺 %d | 已修复 %d | 已升级 %d | 已复用 %d | 异常 %d' % (
            self.count['filled'], self.count['repaired'],
            self.count['upgraded'], self.cache_hits + self.count['confirmed_reused'], len(self.issues))
        if self.opts['request_rate_limit_enabled']:
            text += ' | 间隔 %.2fs' % gate.interval
        if gate.until:
            text += ' | '+gate.status_text()
        elif completed >= 3 and elapsed >= 2:
            text += ' | %.2f 页/s' % (completed / elapsed)
            if completed < total:
                text += ' | 本画廊查询预计剩余 %s' % duration(elapsed*(total-completed)/completed)
        elif completed < total:
            text += ' | 耗时估算中'
        remaining = None
        if completed >= 3 and elapsed >= 2 and not gate.until:
            remaining = max(elapsed*(total-completed)/completed,
                            elapsed*len(self.transfers)/max(1,self.finished_jobs))
        live_text = '[%s] [GID:%s] 查询 %d/%d' % (action,self.task.gid,completed,total)
        for key, label in (('upgraded','升级'),('filled','补缺'),('repaired','修复')):
            if self.count[key]:
                live_text += ' | 已%s %d' % (label,self.count[key])
        if self.started_jobs:
            live_text += ' | 已处理 %d/%d' % (self.finished_jobs,self.started_jobs)
            if not gate.until and gate.network_until <= gate.now():
                live_text += ' | %s/s' % util.human_size(recent)
        if gate.until:
            live_text += ' | '+gate.status_text()
        elif elapsed >= 2 and completed:
            live_text += ' | %.2f页/s' % (completed/elapsed)
            if remaining is not None:
                live_text += ' | 约剩 ' + duration(remaining)
        if not gate.until and gate.network_until > gate.now():
            message = ' | 网络等待 %d秒' % max(1,gate.network_until-gate.now())
            live_text += message
            text += message
        if self.delayed and not gate.until:
            fid,due = min(self.delayed.items(),key=lambda item:item[1])
            live_text += ' | 第%d页 %d秒后重试' % (fid,max(0,int(due-time.monotonic()+.99)))
        if self.delayed or self.count['retries'] or self.count['refreshes']:
            detail = ' | 重试 %d | 刷新 %d | 局部等待 %d' % (
                self.count['retries'], self.count['refreshes']+sum(a.refreshes for a in self.attempts.values()), len(self.delayed))
            live_text += detail
            text += detail
        if self.opts['request_rate_limit_enabled']:
            live_text += ' | 间隔 %.2fs' % gate.interval
        if self.stop is None:
            manager = getattr(self.engine,'_prechecker',None)
            if manager:
                with manager.lock:
                    live_text += ' | 后台 %d/%d' % (len(manager.jobs),manager.lookahead)
            samples = self.budget.durations
            if remaining is not None and len(samples) >= 3 and self.engine.cfg.get('sequential_galleries'):
                later = sum(t.state==TASK_STATE_WAITING for t in list(self.engine._all_tasks.values()))
                if later:
                    eta = duration(remaining + later*sum(samples)/len(samples))
                    live_text += ' | 全批约剩 ' + eta
                    text += ' | 按最近 %d 个画廊估算全批剩余 %s' % (len(samples),eta)
        live = self.stop is None and getattr(self.log, 'show_download', lambda *a:False)(self, live_text, kind)
        # Adjacent probe windows can force two identical progress records.
        snapshot = (action, completed, total, self.started_jobs, self.finished_jobs,
                    len(self.issues), self.count['upgraded'], self.count['added'])
        if now-self.last_log >= 5 or (force and snapshot != getattr(self,'last_snapshot',None)):
            self.last_snapshot = snapshot
            self.last_log = now
            self.log.activity(kind, text.split('] ',1)[1], _console=not live)

    def parallel(self, ids, work, workers, phase):
        self.done, self.total = 0, len(ids)
        if not ids:
            return
        self.progress(phase, True)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='quality') as pool:
            pending = {}
            it = iter(ids)
            while True:
                self.check()
                while len(pending) < workers:
                    fid = next(it, None)
                    if fid is None:
                        break
                    pending[pool.submit(work, fid)] = fid
                if not pending:
                    break
                ready, _ = wait(pending, timeout=.25 if self.transfers else .5, return_when=FIRST_COMPLETED)
                self._drain()
                for future in ready:
                    fid = pending.pop(future)
                    self.done += 1
                    try:
                        value = future.result()
                    except (InterruptedError, SiteStopped):
                        raise
                    except Exception as exc:
                        if isinstance(exc,Retryable) and self.stop is None:
                            self.retry_metadata[fid]=getattr(self.task,'_quality_urls',{}).get(fid)
                        self.issue(fid, str(exc) if isinstance(exc, Unavailable) else type(exc).__name__)
                        continue
                    yield fid, value
                self.progress(phase)
        self.progress(phase, True)

    def issue(self, fid, reason):
        self.issues[str(fid)] = reason
        if not isinstance(reason, str):
            reason = str(reason)
        if sum(v == reason for v in self.issues.values()) <= 2:
            self.log.warning('画质 #%d：%s', fid, reason)

    def probe(self, ids):
        urls = {}
        if set(ids)-self.cache.keys():
            # Keep the foreground heartbeat alive while an index request waits.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix='quality-index') as pool:
                future = pool.submit(self.listing, [fid for fid in ids if fid not in self.cache])
                while not wait([future], timeout=.5)[0]:
                    self.check()
                    self._drain()
                    self.total=len(ids)
                    self.done=0
                    self.progress('画质索引')
                urls = future.result()
        return self.parallel(ids, lambda fid:self.describe(fid, urls.get(fid)),
                             self.opts['quality_metadata_threads'], '画质检查')

    def transfer(self, fid, page, url, existing):
        self.check()
        if str(self.data.get('gid')) != str(self.task.gid):
            raise Conflict('本地画廊身份不一致')
        partial = Partial(self.folder,self.task.gid,fid,page,url,self.opts,self.check,self.log)
        if getattr(partial,'discarded_bytes',None) is not None:
            self.engine.site_gate.add('recovery_removed_files')
            self.engine.site_gate.add('recovery_removed_bytes',partial.discarded_bytes)
        raw = partial.raw
        slow = speed_checker()
        sha1 = partial.sha1
        received = 0

        def block(data):
            nonlocal received
            self.check()
            self.meter.add(len(data))
            slow.check(len(data))
            if slow.too_slow(self.opts['low_speed_threshold'] * 1024,self.opts):
                raise TransferFailure('low_speed','持续低速，已超过观察时间')
            received += len(data)
            sha1.update(data)

        def save(result):
            with raw.open('r+b' if partial.offset else 'xb') as stream:
                self.touched.add(fid)
                partial.begin(stream)
                try:
                    slow.reset()
                    for chunk in result[0]():
                        started = time.monotonic()
                        stream.write(chunk)
                        partial.hash.update(chunk)
                        partial.checkpoint(stream)
                        slow.exclude(time.monotonic()-started)
                except BaseException:
                    stream.flush()
                    if partial.checkpoint(stream,force=True):
                        self.touched.discard(fid)
                    else:
                        self.engine.site_gate.add('discarded_transfer_bytes',stream.tell())
                    raise

        proof = []
        def evidence():
            self.check()
            if not received:
                raise Unavailable('图片为空')
            is_full = url == page.full
            by_hash = page.digest and page.digest == sha1.hexdigest()
            if (is_full or by_hash) and page.exact_bytes and received != page.exact_bytes:
                raise Unavailable('原图字节数不符')
            if is_full and page.preview_hash == sha1.hexdigest() and page.source_kind() in ('r','e'):
                raise Unavailable('原图端点返回了展示图内容')
            if is_full and page.digest and not by_hash:
                raise Unavailable('原图与源文件哈希不符')
            if is_full or by_hash:
                return page.evidence('o', 'hash' if by_hash else 'endpoint')
            choice = page.choice(self.opts, existing)
            if existing or (not self.preview_allowed and choice != 'preview'):
                raise Unavailable('无法确认为原图')
            if page.preview_hash and (sha1.hexdigest()!=page.preview_hash or received != page.preview_bytes):
                raise Unavailable('展示图与网页哈希不符')
            return page.evidence(page.source_kind(), cache=bool(page.full))

        if partial.complete:
            received = partial.total
            self.touched.add(fid)
            proof.append(evidence())
            self.completed_scratch.add(fid)
            return proof[0]

        def receive(response, suc, fail):
            nonlocal received, sha1
            try:
                if response.status_code == 600:
                    raise Unavailable('未获得有效图片响应，请检查连接及重定向')
                if response.status_code == 509 or '/509.gif' in response.url:
                    self.failed(ERR_QUOTA_EXCEEDED)
                if response.status_code in (403,404,410):
                    raise Expired('图片临时地址失效，HTTP %d' % response.status_code)
                if response.status_code == 416 and partial.offset:
                    partial.discard()
                if response.status_code not in (200,206) or 'text/' in response.headers.get('content-type',''):
                    error = Retryable if response.status_code in (408,500,502,503,504) else Unavailable
                    raise error('HTTP %d 或返回非图片' % response.status_code)
                if existing:
                    if response.content_length <= 0:
                        raise Limit('未知文件大小，保留已有图片')
                    self.budget.reserve(amount=response.content_length)
                partial.accept(response)
                sha1 = partial.sha1
                if partial.offset:
                    self.engine.site_gate.add('resumed_transfers')
                    self.engine.site_gate.add('resumed_bytes',partial.offset)
                    self.log.activity('续传','[断点续传] 第 %d 页，从 %d 字节继续，完整大小 %d',fid,partial.offset,partial.total)
                    received = partial.offset
                filters.download_file_wrapper(str(self.folder))(response, suc, fail)
                if received != partial.total:
                    raise Retryable('图片接收不完整')
                final = response.url
                hashes = RE_IMGHASH.findall(final)
                if hashes and hashes[-1][0] != sha1.hexdigest():
                    raise Unavailable('图片内容哈希不符')
                if url == page.full and (final == page.preview or re.search(r'[/&?;]xres=\d+', final)):
                    raise Unavailable('原图重定向到了普通版本')
                proof.append(evidence())
                partial.mark_complete()
                self.completed_scratch.add(fid)
                if self.engine.site_gate.needs_image_validation(req):
                    # A complete byte count alone cannot reset the request rate.
                    from .integrity import inspect_image
                    inspect_image(raw)
            finally:
                if getattr(response, 'raw', None) is not None:
                    response.close()

        with self.request(binary=True) as req:
            req._page = fid
            req._retrying_transfer = self.attempts[fid].attempt > 1 and not self.attempts[fid].fallback
            req._rendition = 'original' if page.digest or url==page.full else 'display'
            partial.prepare(req.session.headers)
            req.request('GET', url, receive, save, self.failed, stream_cb=block)
        self.check()
        if not proof:
            raise Unavailable('未收到完整图片')
        return proof[0]

    def _download_urls(self, page, existing):
        urls = []
        choice = page.choice(self.opts, existing)
        if not existing and (choice == 'preview' or choice == 'unknown' and not self.strict):
            urls.append(page.preview)
        elif page.digest:
            urls.append(page.preview)
        elif page.full and self.engine.has_login and not self.budget.quota:
            urls.append(page.full)
        if not existing and self.preview_allowed and page.preview not in urls:
            urls.append(page.preview)
        return urls

    def refresh(self, fid, page, state, existing):
        self.check()
        state.refreshes += 1
        self.engine.site_gate.add('address_refreshes')
        self.log.activity('刷新', '[刷新地址] 第 %d 页 · %s · 第 %d 次', fid, state.reason, state.refreshes)
        url = page.reload_url or self.listing([fid]).get(fid)
        replacement = self.describe(fid, url)
        if existing:
            old = self.data['pages'][str(fid)]
            if (not replacement.full and not replacement.digest
                    or replacement.choice(self.opts, True, old.get('bytes')) != 'original'
                    or replacement.dimensions != page.dimensions):
                raise Unavailable('刷新后原图信息变化，保留已有文件')
        if page.digest and replacement.digest != page.digest:
            raise Unavailable('刷新后文件身份已变化，等待重新核对')
        self.engine.site_gate.add('refresh_successes')
        self.plans[fid] = replacement
        return replacement

    def download(self, fid, state):
        """Run one attempt. The coordinator owns any delayed retry, not this thread."""
        self.check()
        opts = self.opts
        existing = str(fid) in self.data['pages']
        page = self.plans[fid]
        if existing and not state.reserved:
            self.budget.reserve(page=True)
            state.reserved = True
        can_refresh = (opts['refresh_image_url_on_failure'] and
                       state.refreshes < opts['max_image_url_refreshes'])
        stale = time.monotonic()-page.fetched >= opts['background_metadata_ttl_seconds']
        if can_refresh and (state.refresh or (stale and not state.attempt)):
            if not state.refresh:
                state.reason = '排队期间地址已过期'
            page = self.refresh(fid, page, state, existing)
            can_refresh = state.refreshes < opts['max_image_url_refreshes']
            state.refresh = False
        urls = self._download_urls(page, existing)
        if not urls:
            raise Unavailable('没有可验证的原图链接或未登录')
        url = page.preview if state.fallback else urls[0]
        if state.fallback and (existing or self.strict or not self.preview_allowed):
            raise Unavailable('不允许降级已有图片')
        limit = 1 if state.rescue else opts['worker_request_retries']
        state.attempt += 1
        try:
            return self.transfer(fid, page, url, existing)
        except (InterruptedError, SiteStopped, Conflict):
            raise
        except Limit:
            if state.rescue or existing or len(urls)<2 or state.fallback or opts['original_quota_policy']=='stop':
                raise
            state.fallback = True
            return Retry(0)
        except Expired as exc:
            if state.rescue:
                raise Retryable('补救时下载地址已失效')
            if not can_refresh or state.fallback:
                if not existing and not state.fallback and len(urls)>1:
                    state.fallback = True
                    return Retry(0)
                raise Unavailable('原图临时地址仍不可用')
            # A rejected endpoint delivered no image body. Charge the bounded
            # refresh, preserving all previous failed transfer attempts.
            state.attempt -= 1
            state.refresh = True
            state.reason = str(exc)
            self.log.warning('[网络重试] 下载图片 #%d 出错 · %s · 刷新地址后重试',fid,state.reason)
            return Retry(0)
        except Exception as exc:
            if isinstance(exc,OSError) and (exc.errno or getattr(exc,'winerror',None)):
                raise
            reason = str(exc) if isinstance(exc,Unavailable) else transport_error(exc)
            if fid in self.touched:
                self.discard_scratch(fid)
                self.touched.discard(fid)
            if not isinstance(exc,(requests.RequestException,TransferFailure,Unavailable,ValueError,PoolException)):
                diagnostic(opts,'image_transfer',exc,gid=str(self.task.gid),page=fid,attempt=state.attempt)
                raise
            if not isinstance(exc,TransferFailure) or not getattr(exc,'recorded',False):
                diagnostic(self.engine.cfg,'image_transfer',exc,gid=str(self.task.gid),page=fid,attempt=state.attempt)
            state.reason = reason
            state.refresh = (can_refresh and state.attempt >= 2 and not state.fallback
                             and transport_kind(exc) not in ('tls','proxy','dns'))
            if state.attempt >= limit:
                if state.rescue or state.fallback or len(urls)<2 or existing:
                    error = Retryable if isinstance(exc,(requests.RequestException,TransferFailure,PoolException,Retryable)) else Unavailable
                    raise error('%s，已尝试 %d 次，刷新 %d 次' %
                                      (reason,state.attempt,state.refreshes)) from exc
                # One optional display transfer only for missing/repair pages.
                state.fallback = True
                state.refresh = False
            base = opts['network_retry_wait_seconds']
            delay = min(opts['network_retry_max_wait_seconds'],
                        base if state.attempt==1 else (base*5+2)//3 * 2**min(10,state.attempt-2))
            action = '缺页回退展示图' if state.fallback else ('刷新地址并重试' if state.refresh else '局部重试')
            self.log.warning('[网络重试] 下载图片 #%d 出错 · %s · %d/%d · %d 秒后%s',
                             fid,reason,state.attempt,limit,delay,action)
            return Retry(delay)

    def plan(self, fid, page):
        old = self.data['pages'].get(str(fid))
        choice = page.choice(self.opts, bool(old), (old or {}).get('bytes'))
        if old:
            same = (page.preview_hash and old.get('bytes') == page.preview_bytes
                    and tuple(old['size']) == page.preview_size
                    and digest(local_path(self.folder, old['file']), self.check) == page.preview_hash)
            if page.digest and same:
                old['source_quality'] = page.evidence('o', 'hash')
                return
            if not page.digest and not (page.full and self.engine.has_login):
                if same and choice in ('preview','keep'):
                    old['source_quality'] = page.evidence(page.source_kind())
                    self.satisfied.add(fid)
                    return
                if not (old.get('source_quality') or {}).get('d'):
                    old['source_quality'] = page.evidence(cache=False)
                self.issues[str(fid)] = '原图链接不可用或无法确认'
                return
            need, reason = page.decision(old, self.opts['existing_image_upgrade']=='force')
            kind = page.source_kind()
            if not page.digest and kind == 'e' and same:
                need, reason = True, '本地匹配同尺寸展示图，原始文件不同'
            if choice in ('preview','keep','unknown'):
                need, reason = False, '已满足版本偏好' if choice != 'unknown' else '无法可靠比较体积，保留已有图片'
            if not same and not need and choice not in ('keep','preview'):
                kind = 'u'
            if need and page.dimensions and tuple(old['size']) != page.dimensions:
                kind = 'r'
            if kind == 'o':
                kind = 'u'
            old['source_quality'] = page.evidence(kind, cache=not need)
            self.log.verbose('画质 #%d 本地 %s %s，原图 %s %s，选择 %s，%s',
                             fid, old.get('format'), old['size'], page.original_format or '?',
                             page.dimensions or '?', choice, reason)
            if not need:
                if choice in ('preview','keep'):
                    self.satisfied.add(fid)
                else:
                    self.issues[str(fid)] = reason
                return
            self.upgrade_reasons[fid] = reason
            self.count['planned'] += 1
        self.plans[fid] = page

    def accept(self, fid, evidence):
        page = self.plans[fid]
        raw = upgrade.scratch(self.folder, fid)
        old = self.data['pages'].get(str(fid))
        try:
            self.check()
            info = self.session.inspect(raw)
            if evidence['s']=='o' and page.dimensions and tuple(info['size']) != page.dimensions:
                raise ValueError('原图尺寸与页面不符')
            if old and (any(a < b for a,b in zip(info['size'], old['size'])) or
                        info.get('frames',1) < old.get('frames',1)):
                raise ValueError('拒绝降低已有分辨率或帧数')
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            if isinstance(exc,OSError) and exc.errno:
                raise
            self.completed_scratch.discard(fid)
            self.issue(fid, '校验未通过：%s' % exc)
            return
        changed = upgrade.commit(self.task, fid, page.name, evidence, self.session)
        self.touched.discard(fid)
        self.completed_scratch.discard(fid)
        self.issues.pop(str(fid),None)
        try:
            raw.with_suffix('.resume').unlink(missing_ok=True)
        except OSError as exc:
            self.issues[str(fid)] = '图片已提交，续传记录清理失败'
            diagnostic(self.engine.cfg,'partial_cleanup',exc,gid=str(self.task.gid),page=fid)
        saved = self.data['pages'][str(fid)]
        self.task.renamed_map[fid] = saved['file']
        self.task._flist_done.add(fid)
        self.task.meta['finished'] = len(self.task._flist_done)
        if not old:
            self.count['added'] += 1
            self.count['repaired' if fid in self.repairs else 'filled'] += 1
        elif changed:
            self.count['upgraded'] += 1
        if evidence['s'] != 'o' and page.choice(self.opts,False) == 'preview':
            self.satisfied.add(fid)
        elif evidence['s'] != 'o':
            self.issues[str(fid)] = '已回退普通图，未确认原图'
            self.log.warning('第 %d 页已保存展示图，未确认原图，未计为升级。',fid)
            self.count['fallback'] += 1
        if page.digest and policy.state(saved)=='original':
            self.sources[page.digest] = saved

    def execute(self, session):
        from .verification import selected
        self.folder, self.data, self.session = Path(self.task.get_fpath()), self.task._verification, session
        self.plans = {}
        self.task.log_stage('download','3/4 画质检查与图片补齐')
        ids = [i for i in range(1, self.data['total']+1) if selected(self.task, i)]
        self.pool = ThreadPoolExecutor(max_workers=self.opts['download_thread_cnt'], thread_name_prefix='quality-download')
        self.log.info('下载质量 %s | 已有图片 %s | 缩放版 %s | 同尺寸版 %s', self.opts['download_quality'],
                      self.opts['existing_image_upgrade'], self.opts['resampled_image_policy'], self.opts['reencoded_image_policy'])
        try:
            pending = []
            for fid in ids:
                item = self.data['pages'].get(str(fid))
                if item and policy.confirmed(item):
                    self.count['confirmed_reused'] += 1
                if item and policy.state(item)=='original':
                    h = item['source_quality'].get('h')
                    if h:
                        self.sources[h] = item
                if item and policy.cached_choice(item, self.opts) in ('keep','preview'):
                    self.satisfied.add(fid)
                    self.cache_hits += 1
                    continue
                if not item or (policy.needs_check(item, self.opts) and self.engine.has_login):
                    pending.append(fid)
            # Missing first, then known resamples, then the other candidate pages.
            def priority(fid):
                item = self.data['pages'].get(str(fid))
                if not item:
                    return 0
                return {'resampled':1, 'reencoded':2}.get(policy.source_state(item),3)
            pending.sort(key=priority)
            self._overview(pending)
            self.meter = TransferMeter()
            self.clock_start = time.monotonic()
            self.pending_total = len(pending)
            self.offset = 0
            while self.offset < len(pending):
                self.check()
                part = pending[self.offset:self.offset+32]
                missing = [n for n in part if str(n) not in self.data['pages']]
                if missing:
                    part = missing
                else:
                    window = self.budget.check_window(self.opts)
                    admitted = []
                    for fid in part:
                        if fid in self.cache or window is None or window > 0:
                            admitted.append(fid)
                            if window is not None and fid not in self.cache:
                                window -= 1
                        else:
                            break
                    if not admitted:
                        for fid in pending[self.offset:]:
                            self.issues[str(fid)] = '站点配额耗尽' if self.budget.quota else '本轮预算已用完，延后画质检查'
                        self.count['deferred'] += len(pending)-self.offset
                        break
                    part = admitted
                self.batch(part)
                self.offset += len(part)
                self.done = 0
                # Do not accumulate duplicate-page references or queue another
                # window before a finite upgrade budget has been consumed.
                if self.copies or self.budget.maximum is not None or self.budget.cap is not None:
                    self.finish_transfers()
            self.finish_transfers()
            self.rescue('gallery')
            self.revisit_copies()
            if self.can_rescue('batch') and getattr(self.engine,'_dispatch_batch_repairs',False):
                self.task._batch_repair = self
                self.manifest_stamp = self._manifest_stamp()
            if self.started_jobs:
                self.progress('原图下载与升级', True)
        finally:
            self.aborting = True
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.aborting = False
            self.log.clear_download(self)
            self.clear_scratch()
            self.task._quality_pages = {}
            self.task._quality = None
            self.task._local_gallery_html = ''
            self.task._quality_urls = {}
            self.cache.clear()
            self.plans.clear()
            self.report(ids)
        self.check()
        if getattr(self.task,'_batch_repair',None):
            return
        if hasattr(self.task, '_foreground_started') and not self.task._quality_result['missing']:
            self.budget.durations.append(time.perf_counter()-self.task._foreground_started)
            del self.budget.durations[:-8]
        self.task._last_verified_count = len(self.data['pages'])
        if self.task._quality_result['missing']:
            raise PageError('未完成页 %s；已保存有效图片' % self.task._quality_result['missing'])

    def can_rescue(self, scope):
        return ((self.retryable or self.retry_metadata) and self.opts['retry_failed_pages_after_'+scope]
                and self.opts[scope+'_retry_rounds'] and self.budget.remaining()!=0
                and not self.engine.site_gate.stopped and not self.cancelled())

    def rescue(self, scope):
        for n in range(self.opts[scope+'_retry_rounds']):
            if not self.can_rescue(scope):
                break
            jobs,self.retryable = self.retryable,{}
            metadata,self.retry_metadata = self.retry_metadata,{}
            self.log.info('[失败页补救] %s末尾第 %d 轮，仅处理 %d 页',
                          '画廊' if scope=='gallery' else '批次',n+1,len(jobs)+len(metadata))
            for fid,url in metadata.items():
                self.check()
                try:
                    page=self.describe(fid,url or self.listing([fid]).get(fid))
                except Retryable as exc:
                    self.retry_metadata[fid]=url
                    self.issue(fid,str(exc))
                except (Unavailable,Limit) as exc:
                    self.issue(fid,str(exc))
                else:
                    self.issues.pop(str(fid),None)
                    self.plan(fid,page)
                    if fid in self.plans:
                        self.actions[fid]=self._action(fid)
                        jobs[fid]=(page,Attempt())
            for fid,(page,state) in sorted(jobs.items()):
                self.check()
                self.plans[fid] = page
                # One transfer per extra round, retaining the original refresh and byte limits.
                state.rescue = True
                state.refresh = (state.refresh or time.monotonic()-page.fetched >=
                                 self.opts['background_metadata_ttl_seconds'])
                self.attempts[fid] = state
                self.started_jobs += 1
                self.count[scope+'_rescues'] += 1
                self.transfers[self.pool.submit(self.download,fid,state)] = fid
                while self.transfers:
                    self.check()
                    self._drain(True)
            self.finish_transfers()

    def _manifest_stamp(self):
        info = (self.folder/MANIFEST).stat()
        return info.st_size,info.st_mtime_ns,info.st_ino

    def resume_batch(self):
        from .verification import selected, finish
        task = self.task
        task._batch_repair = None
        self.check()
        if (self._manifest_stamp()!=self.manifest_stamp or (self.folder/upgrade.JOURNAL).exists()
                or Path(task.get_fpath())!=self.folder):
            raise PageError('补救前画廊状态发生变化，请重新校验')
        ids = [i for i in range(1,self.data['total']+1) if selected(task,i)]
        self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='quality-repair')
        try:
            self.rescue('batch')
            self.revisit_copies()
        finally:
            self.aborting = True
            self.pool.shutdown(wait=True,cancel_futures=True)
            self.aborting = False
            self.log.clear_download(self)
            self.clear_scratch()
            self.count['accepted'] = 0
            self.report(ids)
            self.plans.clear()
            self.retryable.clear()
            self.retry_metadata.clear()
        self.check()
        if task._quality_result['missing']:
            raise PageError('补救后仍有缺页，详见本轮报告')
        finish(task)

    def discard_scratch(self, fid):
        raw = upgrade.scratch(self.folder,fid)
        raw.unlink(missing_ok=True)
        raw.with_suffix('.resume').unlink(missing_ok=True)
        if hasattr(self,'completed_scratch'):
            self.completed_scratch.discard(fid)

    def clear_scratch(self):
        # Only one page can own a promotion journal. Keep its source, but
        # release other workers' uncommitted files so a retry can use 'xb'.
        marker = self.folder/upgrade.JOURNAL
        protected = None
        if marker.exists():
            try:
                protected = json.loads(marker.read_text('utf8'))['page']
                if type(protected) is not int:
                    return
            except (OSError, KeyError, ValueError, TypeError):
                return
        for fid in self.touched:
            if fid == protected:
                continue
            if fid in getattr(self,'completed_scratch',()):
                continue
            self.discard_scratch(fid)
            if self.opts['image_format'] != 'original':
                upgrade.scratch(self.folder, fid, 'final').unlink(missing_ok=True)

    def _drain(self, block=False):
        """Only this coordinator validates files, changes mappings and commits."""
        for fid, due in list(self.delayed.items()):
            self.check()
            if due <= time.monotonic():
                del self.delayed[fid]
                self.transfers[self.pool.submit(self.download, fid, self.attempts[fid])] = fid
        if not self.transfers:
            if block and self.delayed:
                time.sleep(min(.2,max(0,min(self.delayed.values())-time.monotonic())))
                self.progress('等待重试')
            return
        ready, _ = wait(self.transfers, timeout=.25 if block else 0, return_when=FIRST_COMPLETED)
        for future in ready:
            self.check()
            fid = self.transfers.pop(future)
            page = self.plans[fid]
            try:
                evidence = future.result()
                if isinstance(evidence, Retry):
                    self.delayed[fid] = time.monotonic()+evidence.delay
                    self.count['retries'] += int(bool(evidence.delay))
                    continue
                self.accept(fid, evidence)
                if self.attempts[fid].attempt>1 and str(fid) not in self.issues:
                    self.log.activity('恢复','[网络恢复] 第 %d 页已接收并通过校验',fid)
            except (InterruptedError, SiteStopped):
                raise
            except (OSError,Conflict,Unavailable,TransferFailure) as exc:
                self.page_failure(fid,exc)
            self.count['refreshes'] += self.attempts.pop(fid).refreshes
            self.finished_jobs += 1
            if page.digest:
                self.inflight.discard(page.digest)
            del self.plans[fid]
        if block:
            self.progress('原图下载与升级')

    def page_failure(self,fid,exc):
        retry = isinstance(exc,(Retryable,TransferFailure))
        if isinstance(exc,OSError) and not isinstance(exc,TransferFailure):
            if (self.folder/upgrade.JOURNAL).exists():
                raise exc
            busy = getattr(exc,'winerror',None) in (32,33)
            if not busy and not isinstance(exc,FileExistsError):
                raise exc
            reason = '文件被占用' if busy else '文件名冲突，未覆盖原文件'
            retry = busy
            diagnostic(self.opts,'page_storage',exc,gid=str(self.task.gid),page=fid,errno=exc.errno)
        else:
            reason = str(exc)
        self.issues[str(fid)] = reason
        if retry and fid in self.attempts:
            self.retryable[fid] = self.plans[fid],self.attempts[fid]
        existing = str(fid) in self.data['pages']
        report = self.log.warning if existing else self.log.error
        report('[%s失败] 第 %d 页 · %s · %s',self.actions.get(fid,'本地复用'),fid,reason,
               '保留已有图片' if existing else '待补齐')

    def _schedule(self, fid):
        page = self.plans[fid]
        if page.digest and (page.digest in self.sources or page.digest in self.inflight):
            self._explain(fid,page,duplicate=True)
            self.copies.append(fid)
            return
        if page.digest and self.opts['image_format']=='original':
            self.inflight.add(page.digest)
        self.actions[fid] = self._action(fid)
        self._explain(fid,page)
        self.attempts[fid] = Attempt()
        self.transfers[self.pool.submit(self.download, fid, self.attempts[fid])] = fid
        self.started_jobs += 1
        if self.started_jobs == 1:
            self.progress('画质检查', True)

    def batch(self, pending):
        last = time.monotonic()
        dirty = False
        try:
            for fid, page in self.probe(pending):
                old = self.data['pages'].get(str(fid))
                before = old.get('source_quality') if old else None
                self.plan(fid, page)
                if old and old.get('source_quality') != before:
                    dirty = True
                if fid in self.plans:
                    self._schedule(fid)
                self._drain()
                while len(self.transfers)+len(self.delayed) >= self.queue_limit:
                    self.check()
                    self._drain(True)
                if dirty and time.monotonic()-last > 5:
                    atomic_json(self.folder/MANIFEST, self.data)
                    dirty = False
                    last = time.monotonic()
        finally:
            # A promotion journal owns recovery until the transaction is complete.
            if dirty and not (self.folder/upgrade.JOURNAL).exists():
                atomic_json(self.folder/MANIFEST, self.data)

    def finish_transfers(self):
        while self.transfers or self.delayed:
            self.check()
            self._drain(True)
        for fid in self.copies:
            self.check()
            page = self.plans[fid]
            source = self.sources.get(page.digest)
            if not source:
                self.pending_copies[fid]=page
                self.issue(fid, '重复页原图尚未完成')
                continue
            try:
                self.copy_page(fid,page,source)
            except (Conflict,FileExistsError) as exc:
                self.page_failure(fid,exc)
        for fid in self.copies:
            self.plans.pop(fid, None)
        self.copies.clear()

    def revisit_copies(self):
        for fid,page in list(self.pending_copies.items()):
            if page.digest in self.sources:
                self.plans[fid]=self.pending_copies.pop(fid)
                self.copies.append(fid)
        if self.copies:
            self.finish_transfers()

    def copy_page(self,fid,page,source):
        path = local_path(self.folder, source['file'])
        upgrade.verified(path, source['sha256'], self.session)
        part = Partial(self.folder,self.task.gid,fid,page,page.preview,self.opts,self.check,self.log)
        if part.offset:
            part.discard()
        if not part.complete:
            with path.open('rb') as src, part.raw.open('xb') as dst:
                self.touched.add(fid)
                for block in iter(lambda: src.read(1048576), b''):
                    self.check()
                    part.sha1.update(block)
                    dst.write(block)
        if part.sha1.hexdigest() != page.digest:
            raise ValueError('重复页原图内容不匹配')
        self.accept(fid, page.evidence('o','hash'))

    def report(self, ids):
        states = Counter()
        missing = []
        for fid in ids:
            item = self.data['pages'].get(str(fid))
            if item is None:
                missing.append(fid)
                continue
            states[policy.state(item)] += 1
            if fid in self.satisfied:
                self.count['accepted'] += 1
            elif not policy.confirmed(item):
                reason = '未确认原图'
                if (self.cancelled() or self.engine.site_gate.stopped) and policy.cached_choice(item, self.opts) == 'original':
                    reason = {'resampled':'缩放版待升级', 'reencoded':'同尺寸转码版待升级'}.get(
                        policy.source_state(item), reason)
                self.issues.setdefault(str(fid), reason + '，已保留现有文件')
        self.log.info('本地写入：已补缺 %d，已修复 %d，已升级 %d。仅统计校验通过并提交的页面。',
                      self.count['filled'],self.count['repaired'],self.count['upgraded'])
        self.log.info('已确认原图免查询 %d，复用缓存 %d，下载任务已处理 %d/%d',
                      self.count['confirmed_reused'],self.cache_hits,self.finished_jobs,self.started_jobs)
        self.log.info('同尺寸转码 %d，满足版本偏好 %d，查询 %d，复用证据 %d，延后 %d',
                      states['reencoded'], self.count['accepted'], self.count['queried'],
                      self.cache_hits, self.count['deferred'])
        result = dict(states=states, missing=missing, issues=self.issues, counts=self.count,
                      metadata_reused=self.cache_hits, mode=self.opts['download_quality'],
                      total=len(ids), strict=self.strict, reused=len(ids)-len(missing)-self.count['added']-self.count['upgraded'])
        if self.cancelled() or self.engine.site_gate.stopped:
            self.log.info('画质检查中断：已确认原图 %d，已升级 %d，本地缺页 %d，画质待处理 %d，已排队未完成 %d。下次按清单恢复。',
                          states['original'], self.count['upgraded'],len(missing),
                          len(self.issues.keys()-{str(n) for n in missing}),self.started_jobs-self.finished_jobs)
        self.task._quality_result = result
        self.task._last_verified_count = len(self.data['pages'])
        self.log.info('画质统计：原图 %d，缩放 %d，未确认 %d，转换 %d，升级 %d，新增 %d，保留原文件 %d',
                      states['original'], states['resampled'], states['unknown'], states['converted'],
                      self.count['upgraded'], self.count['added'], result['reused'])
        if self.issues:
            self.log.warning('画质仍需处理 %d 页，详见本轮报告', len(self.issues))
