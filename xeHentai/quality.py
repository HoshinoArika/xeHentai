"""Quality processing in the existing task, after local verification."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from html import unescape
from pathlib import Path
from threading import Lock, BoundedSemaphore
from urllib.parse import urljoin, urlsplit
import hashlib
import json
import lzma
import re
import shutil
import time

from . import quality_evidence
from .site_gate import SiteStopped
from . import filters, util, quality_policy as policy, quality_upgrade as upgrade
from .const import ERR_QUOTA_EXCEEDED, RE_IMGHASH, XEH_STATE_FULL_EXIT, TASK_STATE_PAUSED
from .integrity import MANIFEST, atomic_json, local_path
from .worker import TransferMeter, speed_checker


class Unavailable(Exception):
    """Diagnostic safe for display, no temporary addresses."""


class Expired(Unavailable):
    pass


class Limit(Unavailable):
    pass


class Budget:
    """One foreground writer per launcher; sequential BAT children share a ledger."""
    def __init__(self, options):
        self.lock = Lock()
        self.slots = BoundedSemaphore(max(1, options['download_thread_cnt']))
        self.metadata = BoundedSemaphore(options['quality_metadata_threads'])
        self.path = None
        self.count = self.used = self.checks = 0
        self.check_cap = options['max_quality_checks_per_run']
        self.inventory = None
        self.bad_pages = 0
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

    def exhausted(self):
        with self.lock:
            self.quota = True
            self.save()

    def observe_page(self, ok):
        with self.lock:
            self.bad_pages = 0 if ok else self.bad_pages + 1
            if self.bad_pages >= 3:
                raise SiteStopped('连续无法识别图片页，暂停画质查询，请检查登录或网站提示')

    def import_verified(self, data, options, log):
        if not options.get('quality_evidence_file'):
            return 0
        with self.lock:
            if self.inventory is None:
                try:
                    self.inventory = quality_evidence.load(options['quality_evidence_file'])
                except (OSError, ValueError, TypeError, KeyError, EOFError, lzma.LZMAError) as exc:
                    self.inventory = {}
                    log.warning('离线画质记录不可用，保留已有清单：%s', type(exc).__name__)
            return quality_evidence.apply(data, options, self.inventory)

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
        self.count = Counter()
        self.sources = {}
        self.cache_hits = 0
        self.strict = self.opts['download_quality']=='original-only'

    def cancelled(self):
        return (self.engine._exit >= XEH_STATE_FULL_EXIT or self.task.state == TASK_STATE_PAUSED or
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
            with self.budget.slots:
                self.check()
                yield req
        finally:
            req.session.close()

    def failed(self, result):
        code = result[0] if isinstance(result, tuple) else result
        if code == ERR_QUOTA_EXCEEDED:
            self.budget.exhausted()
            raise Limit('站点配额不足')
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
                with self.budget.metadata, self.request() as req:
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
        if self.budget.bad_pages >= 3:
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
                raise Unavailable('图片页不可用或登录失效')
            if re.search(r'please (?:log|sign) in to (?:view|continue)|<form[^>]+(?:captcha|challenge-form)', response.text, re.I):
                self.engine.site_gate.stopped = True
                raise SiteStopped('请先在浏览器确认登录或完成站点验证')
            def ready(result):
                found.append(policy.describe(response.text, url, result[0], result[2], self.task.gid, fid))
            def invalid(code):
                self.budget.observe_page(False)
                fail(code)
            filters.flt_imgurl_wrapper(False)(response, ready, invalid)

        with self.budget.metadata, self.request() as req:
            req.request('GET', url, receive, None, self.failed)
        if not found:
            self.check()
            raise Unavailable('无法识别图片页')
        self.budget.observe_page(True)
        return found[0]

    def progress(self, phase, force=False):
        now = time.monotonic()
        if not force and now-self.last_draw < .48:
            return
        self.last_draw = now
        recent, avg, idle = self.meter.sample()
        text = '[GID:%s] %s %d/%d' % (self.task.gid, phase, self.done, self.total)
        if phase == '原图下载与升级':
            text += ' | 近5秒 %s/s | 平均 %s/s' % (util.human_size(recent), util.human_size(avg))
            if idle is not None and idle >= 2:
                text += ' | 已%d秒未收数据' % idle
        else:
            if hasattr(self, 'pending_total'):
                text = '[GID:%s] %s %d/%d' % (self.task.gid, phase, self.offset+self.done, self.pending_total)
            text += ' | 待升级 %d | 待确认 %d' % (self.count['planned'], len(self.issues))
        live = self.stop is None and getattr(self.log, 'show_download', lambda *a:False)(self, text)
        if force or now-self.last_log >= 5:
            self.last_log = now
            self.log.info(text.split('] ',1)[1], _console=not live)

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
                ready, _ = wait(pending, timeout=.5, return_when=FIRST_COMPLETED)
                for future in ready:
                    fid = pending.pop(future)
                    self.done += 1
                    try:
                        value = future.result()
                    except (InterruptedError, SiteStopped):
                        raise
                    except Exception as exc:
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
                    self.total=len(ids)
                    self.done=0
                    self.progress('画质索引')
                urls = future.result()
        return self.parallel(ids, lambda fid:self.describe(fid, urls.get(fid)),
                             self.opts['quality_metadata_threads'], '画质检查')

    def transfer(self, fid, page, url, existing):
        self.check()
        raw = upgrade.scratch(self.folder, fid)
        self.touched.add(fid)
        slow = speed_checker()
        sha1 = hashlib.sha1(usedforsecurity=False)
        received = 0

        def block(data):
            nonlocal received
            self.check()
            self.meter.add(len(data))
            slow.check(len(data))
            if 0 < slow.calc(full=True) < self.opts['low_speed_threshold'] * 1024:
                raise Unavailable('连接速度过低')
            received += len(data)
            sha1.update(data)

        def save(result):
            with raw.open('xb') as stream:
                for chunk in result[0]():
                    stream.write(chunk)

        def receive(response, suc, fail):
            try:
                if response.status_code == 509 or '/509.gif' in response.url:
                    self.failed(ERR_QUOTA_EXCEEDED)
                if response.status_code in (403,410) and url == page.full:
                    raise Expired('原图临时地址失效')
                if response.status_code != 200 or 'text/' in response.headers.get('content-type',''):
                    raise Unavailable('HTTP %d 或返回非图片' % response.status_code)
                if existing:
                    if response.content_length <= 0:
                        raise Limit('未知文件大小，保留已有图片')
                    self.budget.reserve(amount=response.content_length)
                filters.download_file_wrapper(str(self.folder))(response, suc, fail)
                if received != response.content_length:
                    raise Unavailable('图片接收不完整')
                final = response.url
                hashes = RE_IMGHASH.findall(final)
                if hashes and hashes[-1][0] != sha1.hexdigest():
                    raise Unavailable('图片内容哈希不符')
                if url == page.full and (final == page.preview or re.search(r'[/&?;]xres=\d+', final)):
                    raise Unavailable('原图重定向到了普通版本')
            finally:
                if getattr(response, 'raw', None) is not None:
                    response.close()

        with self.request(binary=True) as req:
            req.request('GET', url, receive, save, self.failed, stream_cb=block)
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

    def download(self, fid, refreshed=False):
        page = self.plans[fid]
        existing = str(fid) in self.data['pages']
        if existing and not refreshed:
            self.budget.reserve(page=True)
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
        reason = '没有可验证的原图链接或未登录'
        for url in urls:
            for attempt in range(self.engine.cfg['worker_request_retries']):
                self.check()
                try:
                    return self.transfer(fid, page, url, existing)
                except (InterruptedError, SiteStopped):
                    raise
                except Expired:
                    if refreshed:
                        reason = '刷新后原图仍不可用'
                        break
                    self.log.warning('原图地址失效，按页刷新一次 #%d',fid)
                    replacement = self.describe(fid, self.listing([fid]).get(fid))
                    if existing:
                        if (not replacement.full and not replacement.digest
                                or replacement.choice(self.opts,True) != 'original'
                                or replacement.dimensions != page.dimensions):
                            raise Unavailable('原图信息已变化，保留当前文件')
                    self.plans[fid] = replacement
                    return self.download(fid, refreshed=True)
                except Limit:
                    if not existing and url == page.full and self.preview_allowed and self.opts['original_quota_policy'] != 'stop':
                        break
                    raise
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
                    self.log.warning('下载图片 #%d 第%d次请求出错：%s', fid, attempt+1, reason)
                    upgrade.scratch(self.folder, fid).unlink(missing_ok=True)
        raise Unavailable(reason)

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
            self.issue(fid, '校验未通过：%s' % exc)
            return
        changed = upgrade.commit(self.task, fid, page.name, evidence, self.session)
        saved = self.data['pages'][str(fid)]
        self.task.renamed_map[fid] = saved['file']
        self.task._flist_done.add(fid)
        self.task.meta['finished'] = len(self.task._flist_done)
        if not old:
            self.count['added'] += 1
        elif changed:
            self.count['upgraded'] += 1
        if evidence['s'] != 'o' and page.choice(self.opts,False) == 'preview':
            self.satisfied.add(fid)
        elif evidence['s'] != 'o':
            self.issues[str(fid)] = '已回退普通图，未确认原图'
            self.count['fallback'] += 1
        if page.digest and policy.state(saved)=='original':
            self.sources[page.digest] = saved

    def execute(self, session):
        from .verification import selected
        self.folder, self.data, self.session = Path(self.task.get_fpath()), self.task._verification, session
        self.plans = {}
        self.task.log_stage('download','3/4 画质检查与图片补齐')
        ids = [i for i in range(1, self.data['total']+1) if selected(self.task, i)]
        self.log.info('下载质量 %s | 已有图片 %s | 缩放版 %s | 同尺寸版 %s', self.opts['download_quality'],
                      self.opts['existing_image_upgrade'], self.opts['resampled_image_policy'], self.opts['reencoded_image_policy'])
        try:
            imported = self.budget.import_verified(self.data, self.opts, self.log)
            if imported:
                self.count['imported'] = imported
                atomic_json(self.folder/MANIFEST, self.data)
                self.log.info('复用经 full 校验的离线画质记录 %d 页', imported)
            pending = []
            for fid in ids:
                item = self.data['pages'].get(str(fid))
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
            self.meter = TransferMeter()
            self.pending_total = len(pending)
            self.offset = 0
            while self.offset < len(pending):
                self.check()
                self.plans.clear()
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
        finally:
            self.log.clear_download(self)
            if not (self.folder/upgrade.JOURNAL).exists():
                for fid in self.touched:
                    upgrade.scratch(self.folder, fid).unlink(missing_ok=True)
                    if self.opts['image_format'] != 'original':
                        upgrade.scratch(self.folder, fid, 'final').unlink(missing_ok=True)
            self.task._quality_pages = {}
            self.task._quality = None
            self.task._local_gallery_html = ''
            self.task._quality_urls = {}
            self.cache.clear()
            self.plans.clear()
            self.report(ids)
        self.check()
        self.task._last_verified_count = len(self.data['pages'])
        if self.task._quality_result['missing']:
            raise ValueError('未完成页 %s；已保存有效图片' % self.task._quality_result['missing'])

    def batch(self, pending):
        last = time.monotonic()
        dirty = False
        try:
            for fid, page in self.probe(pending):
                self.plan(fid, page)
                dirty = True
                if time.monotonic()-last > 5:
                    atomic_json(self.folder/MANIFEST, self.data)
                    dirty = False
                    last = time.monotonic()
        finally:
            if dirty:
                atomic_json(self.folder/MANIFEST, self.data)
        jobs, copies, seen = [], [], set(self.sources)
        for fid in sorted(self.plans):
            page = self.plans[fid]
            if page.digest and page.digest in seen:
                copies.append(fid)
            else:
                jobs.append(fid)
                if page.digest and self.opts['image_format']=='original':
                    seen.add(page.digest)
        for fid, evidence in self.parallel(jobs, self.download, self.opts['download_thread_cnt'], '原图下载与升级'):
            self.accept(fid, evidence)
        for fid in copies:
            self.check()
            page = self.plans[fid]
            source = self.sources.get(page.digest)
            if not source:
                self.issue(fid, '重复页原图尚未完成')
                continue
            path = local_path(self.folder, source['file'])
            upgrade.verified(path, source['sha256'], self.session)
            self.touched.add(fid)
            with path.open('rb') as src, upgrade.scratch(self.folder, fid).open('xb') as dst:
                shutil.copyfileobj(src, dst)
            if digest(upgrade.scratch(self.folder, fid), self.check) != page.digest:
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
                self.issues.setdefault(str(fid), '未确认原图，已保留现有文件')
        self.log.info('同尺寸转码 %d，满足版本偏好 %d，查询 %d，复用证据 %d，延后 %d',
                      states['reencoded'], self.count['accepted'], self.count['queried'],
                      self.cache_hits + self.count['imported'], self.count['deferred'])
        result = dict(states=states, missing=missing, issues=self.issues, counts=self.count,
                      metadata_reused=self.cache_hits, mode=self.opts['download_quality'],
                      total=len(ids), strict=self.strict, reused=len(ids)-len(missing)-self.count['added']-self.count['upgraded'])
        self.task._quality_result = result
        self.log.info('画质统计：原图 %d，缩放 %d，未确认 %d，转换 %d，升级 %d，新增 %d，复用 %d',
                      states['original'], states['resampled'], states['unknown'], states['converted'],
                      self.count['upgraded'], self.count['added'], result['reused'])
        if self.issues:
            self.log.warning('画质仍需处理 %d 页，详见本轮报告', len(self.issues))
