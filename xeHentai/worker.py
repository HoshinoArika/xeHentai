#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import re
import math
from collections import deque
import time
import random
import requests
from requests.adapters import HTTPAdapter
import traceback
from threading import Thread, RLock
from . import util
from .errors import request_kind, SiteStopped, transport_error, diagnostic, transport_kind, TransferFailure
from .const import *
from .i18n import i18n
from .proxy import PoolException, LowSpeedException
if PY3K:
    from queue import Queue, Empty
    from urllib.parse import urlparse, urlunparse
else:
    from Queue import Queue, Empty
    from urlparse import urlparse, urlunparse

# pinfo = {'http':'socks5://127.0.0.1:16963', 'https':'socks5://127.0.0.1:16963'}

class _FakeResponse(object):
    def __init__(self, url):
        self.status_code = 600
        self.content = None
        self.url = self._real_url = url
        self.headers = {}

class FallbackIpAdapter(HTTPAdapter):
    def __init__(self, ip_map=FALLBACK_IP_MAP, **kwargs):
        self.ip_map = ip_map
        kwargs.update({'max_retries': 1})
        requests.adapters.HTTPAdapter.__init__(self, **kwargs)

    # override
    def get_connection(self, url, proxies=None):
        if not proxies:
            parsed = urlparse(url)
            _hostname = parsed.hostname
            _scheme = parsed.scheme
            if _hostname in self.ip_map:
                _parsed = list(parsed)
                # alter the hostname
                _hostname = '%s%s' % (random.choice(self.ip_map[_hostname]),
                                        (":%d" % parsed.port) if parsed.port else "")
                _scheme = 'https'
            return self.poolmanager.connection_from_host(_hostname, parsed.port, scheme=_scheme,
                                                            pool_kwargs={'assert_hostname': parsed.hostname})
        else:
            # fallback
            return requests.adapters.HTTPAdapter.get_connection(self, url, proxies)
    
    def add_headers(self, request, **kwargs):
        if not request.headers.get('Host'):
            parsed = urlparse(request.url)
            request.headers['Host'] = parsed.hostname
    
    def cert_verify(self, conn, url, verify, cert):
        # let the super run verify process
        if url.startswith('http://'):
            url = "https://%s" % url[7:]
        return requests.adapters.HTTPAdapter.cert_verify(self, conn, url, verify, cert)

def _buffer_stream_notice(response):
    """Inspect short text in place of an image before taking the shared gate lock."""
    if (response.status_code not in (200, 403, 429, 503) or
            not response.headers.get('content-type', '').lower().startswith(('text/', 'application/xhtml')) or
            response.headers.get('content-length') or response.raw is None):
        return
    data = bytearray()
    try:
        for chunk in response.iter_content(4096):
            if len(data) + len(chunk) > 16384:
                # Unknown-length text cannot be used as an image. Keep the normal
                # invalid-response handling without loading an unbounded body.
                response.close()
                return
            data.extend(chunk)
    except BaseException:
        response.close()
        raise
    # iter_content consumed the stream. Restore it for classification/diagnostics.
    response._content = bytes(data)


class HttpReq(object):
    def __init__(self, headers = {}, proxy = None, proxy_policy = None, retry = 10, timeout = 20, logger = None, tname = "main"):
        self.session = requests.Session()
        self.session.headers = headers
        for u in ('forums.e-hentai.org', 'e-hentai.org', 'exhentai.org'):
            self.session.mount('http://%s' % u, FallbackIpAdapter())
            self.session.mount('https://%s' % u, FallbackIpAdapter())
        self.session.mount('http://', HTTPAdapter(max_retries=0))
        self.retry = retry
        self.timeout = timeout
        self.proxy = proxy
        self.proxy_policy = proxy_policy
        self.logger = logger
        self.tname = tname

    def request(self, method, url, _filter, suc, fail, data=None, stream_cb=None):
        gate = getattr(self,'site_gate',None)
        self._site_kind = request_kind(url,stream_cb is not None)
        self._site_invalid = 0
        self._site_retry = getattr(self, "_retrying_transfer", False)
        self._site_category = None
        try:
            return self._request(method,url,_filter,suc,fail,data,stream_cb)
        finally:
            if gate:
                gate.release(self)

    def _request(self,method,url,_filter,suc,fail,data,stream_cb):
        retry = 0
        url_history = [url]
        while retry < self.retry:
            if getattr(self, '_exit', lambda unused:False)(self): return None
            if getattr(self, '_keepalive', None) and self._keepalive(self): return None
            try:
                headers = {}
                if getattr(self, '_quality_request', False):
                    host = urlparse(url).hostname
                    if host not in ('exhentai.org','e-hentai.org','g.e-hentai.org'):
                        if not stream_cb:
                            return _filter(_FakeResponse(url_history[0]), suc, fail)
                        for field in list(self.session.headers):
                            if field.lower() in ('cookie','authorization'):
                                self.session.headers.pop(field)
                # if proxy_policy is set and match current url, use proxy
                if self.proxy and self.proxy_policy and self.proxy_policy.match(url):
                    f, __not_good = self.proxy.proxied_request(self.session)
                else:
                    f = self.session.request
                gate = getattr(self, 'site_gate', None)
                if gate:
                    gate.identify(self, urlparse(url).hostname)
                    gate.enter(self,True)
                    self._site_retry = True
                try:
                    r = f(method, url, allow_redirects=False, data=data,
                          timeout=self.timeout, stream=stream_cb is not None)
                    if gate and stream_cb:
                        _buffer_stream_notice(r)
                except requests.RequestException as exc:
                    if gate:
                        self._failure_kind = transport_kind(exc)
                        details = {}
                        if gate.opts['network_stage_diagnostics']:
                            details = dict(phase='response', cause=self._failure_kind,
                                           proxy_enabled=bool(self.proxy),
                                           elapsed=round(gate.now()-self._stage_start,3),
                                           page=getattr(self,'_page',None))
                            if gate.opts['network_host_statistics']:
                                details['service'] = self._service
                        diagnostic(gate.opts,'transport',exc,kind=self._site_kind,**details)
                        if gate.complete(self):
                            continue
                    raise
            except requests.RequestException as ex:
                if getattr(self,'_quality_request',False) and stream_cb:
                    failure = TransferFailure(transport_kind(ex),transport_error(ex))
                    failure.recorded = bool(gate)
                    raise failure from ex
                message='[网络异常] %s 请求 %d/%d：%s' % (method,retry+1,self.retry,transport_error(ex))
                message += ' ('+type(ex).__name__+')'
                detail = message
                if not gate and self._site_kind=='other' and not urlparse(url).query and not urlparse(url).username:
                    import re
                    if re.fullmatch(r'[a-zA-Z ]{1,64}',str(ex)):
                        detail += ' '+url+' '+str(ex)
                compact=getattr(self.logger,'compact_warning',None)
                if compact:
                    compact(detail,console_message=message)
                else:self.logger.warning(message)
                time.sleep(random.random() + 0.618)
            else:
                if str(r.headers.get('content-length','')).isdigit():
                    r.content_length = int(r.headers.get('content-length'))
                elif not stream_cb or isinstance(getattr(r, "_content", None), bytes):
                    r.content_length = len(r.content)
                else:
                    r.content_length = 0
                r._real_url = url_history[0] if stream_cb else url_history[-1]
                if gate:
                    try:
                        limited = gate.complete(self, r)
                    except BaseException:
                        if r.raw is not None:
                            r.close()
                        raise
                    if limited:
                        self._site_invalid += 1
                        if r.raw is not None:
                            r.close()
                        continue
                log_url = '<quality>' if getattr(self, '_quality_request', False) else ('<image>' if stream_cb else url)
                self.logger.verbose("%s-%s %s %s %d %d" % (i18n.THREAD, self.tname, method, log_url, r.status_code, r.content_length))
                # if it's a redirect, 3xx
                if r.status_code > 300 and r.status_code < 400:
                    _new_url = r.headers.get("location")
                    if _new_url:
                        url_history.append(url)
                        if len(url_history) > DEFAULT_MAX_REDIRECTS:
                            self.logger.warning("%s-%s %s %s: too many redirects" % (i18n.THREAD, self.tname, method, log_url))
                            return _filter(_FakeResponse(url_history[0]), suc, fail)
                        from urllib.parse import urljoin
                        if getattr(self, '_quality_request', False) and getattr(r,'raw',None) is not None:
                            r.close()
                        self._site_retry = False  # a normal redirect is not a retry
                        url = urljoin(url, _new_url)
                        continue
                # The shared gate handles temporary bans before dispatch to filters.
                r.encoding = "utf-8"
                # r._text_bytes = r.text.encode("utf-8")
                r.iter_content_cb = stream_cb
                r._stats_gate = gate
                r._xeh_debug_path=getattr(self,"debug_path","debug.htm")

                if stream_cb and r.status_code == 206 and 'Range' not in self.session.headers:
                    if r.raw is not None:
                        r.close()
                    return _filter(_FakeResponse(url_history[0]),suc,fail)
                r._quality_stream = bool(stream_cb and getattr(self,'_quality_request',False))
                try:
                    result = _filter(r, suc, fail)
                except (requests.RequestException, TransferFailure) as exc:
                    if gate and stream_cb:
                        gate.stream_failed(self,transport_kind(exc))
                    raise
                if gate and stream_cb and self._site_category == 'image':
                    gate.release(self,verified=getattr(r,'_payload_complete',False))
                return result
            retry += 1
        return _filter(_FakeResponse(url_history[0]), suc, fail)

# speed statistics with ring buffer
class TransferMeter:
    """Per-gallery payload bytes. Keep at most ~51 short buckets across workers."""
    def __init__(self):
        self.lock = RLock()
        self.started = time.monotonic()
        self.last = None
        self.total = 0
        self.buckets = deque()

    def _expire(self, now):
        while self.buckets and self.buckets[0][0] <= now - 5:
            self.buckets.popleft()

    def add(self, size):
        if not size:
            return
        with self.lock:
            now = self.last = time.monotonic()
            self.total += size
            self._expire(now)
            if not self.buckets or now - self.buckets[-1][0] >= 0.1:
                self.buckets.append([now, 0])
            self.buckets[-1][1] += size

    def sample(self):
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            elapsed = max(now - self.started, 0.001)
            recent = sum(size for _, size in self.buckets) / min(5, elapsed)
            return recent, self.total / elapsed, None if self.last is None else now - self.last


class speed_checker(object):
    def __init__(self, cnt=5):
        self.cnt = cnt
        self.speed_buffer = []
        self.reset()

    def check(self, l):
        self.current_bytes += l
        self.current_tm = time.time()
        if self.current_tm - self.last_tm > 1:
            self.speed_buffer.append((self.current_bytes-self.last_bytes)/(self.current_tm-self.last_tm))
            while len(self.speed_buffer) > self.cnt:
                self.speed_buffer.pop(0)
            self.last_tm = self.current_tm
            self.last_bytes = self.current_bytes
        return

    def exclude(self, seconds):
        self.last_tm += seconds
        if self.low_since is not None:
            self.low_since += seconds

    def too_slow(self, threshold, opts):
        if not threshold or opts.get('keep_progressing_downloads', True):
            return False
        if not 0 < self.calc(full=True) < threshold:
            self.low_since = None
            return False
        if self.low_since is None:
            self.low_since = time.monotonic()
        return time.monotonic()-self.low_since >= opts.get('low_speed_grace_seconds',30)

    def calc(self, full=False):
        if not self.current_tm or time.time() - self.current_tm > 2:
            return 0
        if len(self.speed_buffer) == 0:
            return 0
        elif full and len(self.speed_buffer) < self.cnt:
            return 0
        return sum(self.speed_buffer)/len(self.speed_buffer)

    def reset(self):
        self.low_since = None
        self.last_tm = time.time()
        self.last_bytes = 0
        self.current_bytes = 0
        self.current_tm = 0
        if self.speed_buffer:
            self.speed_buffer = []

class HttpWorker(Thread, HttpReq):
    def __init__(self, tname, task_queue, flt, suc, fail, headers={}, proxy=None, proxy_policy=None,
            retry=3, timeout=10, logger=None, keep_alive=None, stream_mode=False, lowspeed_threshold=None):
        """
        Construct a new 'HttpWorker' obkect

        :param tname: The name of this http worker
        :param task_queue: The task Queue instance
        :param flt: the filter function
        :param suc: the function to call when succeeded
        :param fail: the function to call when failed
        :param headers: custom HTTP headers
        :param proxy: proxy dict
        :param proxy_policy: a function to determine whether proxy should be used
        :param retry: retry count
        :param timeout: timeout in seconds
        :param logger: the Logger instance
        :param keep_alive: the callback to send keep alive
        :param stream_mode: set the request to use stream mode, keep_alive will be called every iteration
        :return: returns nothing
        """
        HttpReq.__init__(self, headers, proxy, proxy_policy, retry, timeout, logger, tname = tname)
        Thread.__init__(self, name = tname)
        self.daemon = True
        self.task_queue = task_queue
        self.logger = logger
        self._keepalive = keep_alive
        self._exit = lambda x: False
        self.flt = flt
        self.f_suc = suc
        self.f_fail = fail
        self.stream_mode = stream_mode
        self.stream_speed = None
        self.on_bytes = None
        self.lowspeed_threshold = lowspeed_threshold
        # if we don't checkin in this zombie_threshold time, monitor will regard us as zombie
        self.zombie_threshold = timeout * (retry + 1) * 2 + 10
        self.run_once = False

    def _finish_queue(self, *args):
        # exit if current queue is finished
        return self.run_once and self.task_queue.empty()

    def run(self):
        self.logger.verbose("t-%s start" % self.name)
        _stream_cb = None
        if self.stream_mode:
            self.stream_speed = speed_checker()
            def f(d):
                if self.on_bytes:
                    self.on_bytes(len(d))
                self.stream_speed.check(len(d))
                if self.lowspeed_threshold:
                    speed = self.stream_speed.calc(full=True)
                    if self.stream_speed.too_slow(self.lowspeed_threshold, getattr(getattr(self,'site_gate',None),'opts',{})):
                        raise LowSpeedException("")
                self._keepalive(self)
            _stream_cb = f
        while not self._keepalive(self) and not self._exit(self):
            try:
                url = self.task_queue.get(False)
            except Empty:
                # set back to 0 when waiting
                if self.stream_speed:
                    self.stream_speed.reset()
                time.sleep(1)
                continue
            self.run_once = True
            try:
                self.request("GET", url, self.flt, self.f_suc, self.f_fail, stream_cb=_stream_cb)
            except SiteStopped:
                break
            except PoolException as ex:
                self.logger.warning("%s-%s %s" % (i18n.THREAD, self.tname, str(ex)))
                break
            except LowSpeedException as ex:
                self.logger.warning(i18n.THREAD_SPEED_TOO_LOW % (
                    self.tname,
                    util.human_size(self.stream_speed.calc(full=True)),
                    util.human_size(self.lowspeed_threshold),
                ))
                self.flt(_FakeResponse(url), self.f_suc, self.f_fail)
            except Exception as ex:
                if isinstance(ex,InterruptedError) and self._exit(self): break
                diagnostic(getattr(getattr(self,'site_gate',None),'opts',{}),'worker',ex)
                self.logger.warning('[请求异常] %s %s',self.tname,transport_error(ex))
                self.flt(_FakeResponse(url), self.f_suc, self.f_fail)
        # notify monitor the last time
        self.logger.verbose("t-%s exit" % self.name)
        self._keepalive(self, _exit = True)

class ArchiveWorker(Thread):
    # this worker is not managed by monitor
    def __init__(self, logger, task, exit_check = None, user_cancelled=None):
        Thread.__init__(self, name = "archiver%s" % task.guid)
        self.daemon = True
        self.logger = logger
        self.task = task
        self._exit = exit_check if exit_check else lambda x: False
        self._user_cancelled=user_cancelled or (lambda:getattr(task,'_cancelled_by_user',False))

    def _mark_cancelled(self):
        if self._user_cancelled():
            if self.task.state==TASK_STATE_FINISHED:self.task.state=TASK_STATE_MAKE_ARCHIVE
            self.task.mark_cancelled()

    def run(self):
        while self.task.state < TASK_STATE_FINISHED:
            if self._exit(self) or self.task.state in (TASK_STATE_PAUSED, TASK_STATE_FAILED):
                if self._exit(self):self._mark_cancelled()
                return
            time.sleep(1)
        if self._exit(self):self._mark_cancelled();return
        self.logger.info(i18n.TASK_START_MAKE_ARCHIVE % self.task.guid)
        self.task.state = TASK_STATE_MAKE_ARCHIVE
        t = time.time()
        try:
            pth = self.task.make_archive()
        except Exception as ex:
            if isinstance(ex,InterruptedError) and self._exit(self) and self._user_cancelled():
                self._mark_cancelled()
            else:
                self.task.state = TASK_STATE_FAILED
                self.task.log_error(i18n.c(ERR_CANNOT_MAKE_ARCHIVE) % traceback.format_exc())
        else:
            self.task.state = TASK_STATE_FINISHED
            self.logger.info(i18n.TASK_MAKE_ARCHIVE_FINISHED % (self.task.guid, pth, time.time() - t))


class Monitor(Thread):
    def __init__(self, req, proxy, logger, task, exit_check=None, ignored_errors=[]):
        Thread.__init__(self, name = "monitor%s" % task.guid)
        self.daemon = True
        # the count of votes per error code
        self.vote_result = {}
        # the error code to be ignored
        self.vote_cleared = set().union(ignored_errors)
        self.thread_last_seen = {}
        self.dctlock = RLock()
        self.votelock = RLock()
        self.thread_ref = {}
        self.thread_zombie = set()
        # HttpReq instance
        self.req = req
        # proxy.Pool instance
        self.proxy = proxy
        self.logger = logger
        self.task = task
        self._exit = exit_check if exit_check else lambda x: False
        self._cleaning_up = False
        self.download_speed = 0
        self.transfer = TransferMeter()
        if os.name == "nt":
            self.set_title = lambda s:os.system("TITLE %s" % (
                s if PY3K else s.encode(CODEPAGE, 'replace')))
        elif os.name == 'posix':
            import sys
            self.set_title = lambda s:sys.stdout.write("\033]2;%s\007" % (
                s if PY3K else s.encode(CODEPAGE, 'replace'))) if sys.stdout.isatty() else None

    def set_vote_ns(self, tnames):
        t = time.time()
        self.thread_last_seen = {k:t for k in tnames}

    def vote(self, tname, code):
        # thread_id, result_code
        self.votelock.acquire()
        if code != ERR_NO_ERROR:
            self.logger.verbose("t-%s vote:%s" % (tname, code))
        if code not in self.vote_result:
            self.vote_result[code] = 1
        else:
            self.vote_result[code] += 1
        self.votelock.release()

    def wrk_keepalive(self, wrk_thread, _exit = False):
        tname = wrk_thread.name
        if tname in self.thread_zombie:
            self.thread_zombie.remove(tname)
        # all image downloaded
        # task is finished or failed
        # monitor is exiting or worker notify its exit
        _ = self.task.meta['finished'] == self.task.meta['total'] or \
            self.task.state in (TASK_STATE_FINISHED, TASK_STATE_FAILED) or \
            self._exit("mon") or _exit
        # self.logger.verbose("mon#%s %s ask, %s, %s" % (self.task.guid, tname, _,
        #    self.thread_last_seen))
        if _ or not wrk_thread.is_alive():
            self.dctlock.acquire()
            if tname in self.thread_last_seen:
                del self.thread_last_seen[tname]
            if tname in self.thread_ref:
                del self.thread_ref[tname]
            self.dctlock.release()
        else:
            self.thread_last_seen[tname] = time.time()
            if tname not in self.thread_ref:
                self.thread_ref[tname] = wrk_thread
        return _

    # def _rescan_pages(self):
    #     # not using
    #     # throw away existing page urls
    #     while True:
    #         try:
    #             self.task.page_q.get(False)
    #         except Empty:
    #             break
    #     # put page into task.list_q
    #     [self.task.list_q.put("%s/?p=%d" % (self.task.url, x)
    #         for x in range(1, 1 + int(math.ceil(self.task.meta['total']/20.0))))
    #     ]
    #     print(self.task.list_q.qsize())

    def _check_vote(self):
        # if False and ERR_IMAGE_RESAMPLED in self.vote_result and ERR_IMAGE_RESAMPLED not in self.vote_cleared:
        #     self.logger.warning(i18n.TASK_START_PAGE_RESCAN % self.task.guid)
        #     self._rescan_pages()
        #     self.task.meta['has_ori'] = True
        #     self.vote_cleared.add(ERR_IMAGE_RESAMPLED)
        if ERR_QUOTA_EXCEEDED in self.vote_result and \
            ERR_QUOTA_EXCEEDED not in self.vote_cleared and \
            self.vote_result[ERR_QUOTA_EXCEEDED] >= len(self.thread_last_seen):
            self.task.log_error(i18n.TASK_STOP_QUOTA_EXCEEDED % self.task.guid)
            self.task.state = TASK_STATE_FAILED

    def _monitor_download(self):
        CHECK_INTERVAL = 10
        STUCK_INTERVAL = 90
        intv = 0
        self.set_title(i18n.TASK_START % self.task.guid)
        last_change = time.time()
        last_finished = -1
        while len(self.thread_last_seen) > 0:
            if self._exit('mon'):
                # Local duplicate processing can be cancelled before core starts
                # the download workers. Their reserved names can never check out.
                # Wait only for actual workers. Core still joins every thread.
                with self.dctlock:
                    active = any(t.is_alive() for t in self.thread_ref.values())
                if not active:
                    break
                time.sleep(0.1)
                continue
            gate = getattr(self.task,'_site_gate',None)
            if gate and gate.until:
                last_change = time.time()
                time.sleep(.25)
                continue
            intv += 1
            self._check_vote()
            total_speed = 0
            for k, last_seen in list(self.thread_last_seen.items()):
                _zombie_threshold = self.thread_ref[k].zombie_threshold if k in self.thread_ref else 30
                if time.time() - last_seen > _zombie_threshold:
                    if k in self.thread_ref and self.thread_ref[k].is_alive():
                        self.logger.warning(i18n.THREAD_MAY_BECOME_ZOMBIE % k)
                        self.thread_zombie.add(k)
                    else:
                        self.logger.warning(i18n.THREAD_SWEEP_OUT % k)
                    del self.thread_last_seen[k]
                # if thread is not a zombie, add to speed sum
                elif k in self.thread_ref and self.thread_ref[k].stream_speed:
                    total_speed += self.thread_ref[k].stream_speed.calc()
            # Keep the legacy per-thread estimate for the stall guard only.
            self.download_speed, average, idle = self.transfer.sample()
            progress = '%d/%d' % (self.task.meta['finished'], self.task.meta['total'])
            speed = util.human_size(self.download_speed) + '/s'
            wait = ('尚未收到图片数据' if idle is None else
                    '已%d秒未收数据' % idle if idle >= 2 else '')
            status = '[GID:%s] 进度 %s | 近5秒 %s' % (self.task.gid, progress, speed)
            if wait:
                status += ' | ' + wait
            status += ' | 平均 %s/s | 待取 %d' % (util.human_size(average), self.task.img_q.qsize())
            live = self.logger.show_download(self, status)
            if intv == CHECK_INTERVAL:
                _ = "%s %dR/%dZ, %s %dR/%dD, %s/s" % (
                    i18n.THREAD,
                    len(self.thread_last_seen), len(self.thread_zombie),
                    i18n.QUEUE,
                    self.task.img_q.qsize(),
                    self.task.meta['finished'],
                    util.human_size(self.download_speed))
                # Only the terminal line is volatile. Keep the timed records in all logs.
                self.logger.info('%s (近5秒接收) | 进度 %s | 平均 %s/s%s', _, progress,
                                 util.human_size(average), ' | ' + wait if wait else '',
                                 _console=not live)
                self.set_title(_)
                intv = 0
                # if not downloading any new images in 1.5 min, exit
                if last_finished != self.task.meta['finished']:
                    last_change = time.time()
                    last_finished = self.task.meta['finished']
                elif time.time() - last_change > STUCK_INTERVAL:
                    self.logger.info(i18n.TASK_UNFINISHED % (self.task.guid, self.task.get_fid_unfinished()))
                    if total_speed > 0:
                        # reset last_change
                        last_change = time.time()
                        self.logger.warning(i18n.TASK_SLOW % self.task.guid)
                    else:
                        self.logger.warning(i18n.TASK_STUCK % self.task.guid)
                        break
            time.sleep(0.5)

    def run(self):
        try:
            self._monitor_download()
        finally:
            self.logger.clear_download(self)
            self.download_speed = 0
        if self._exit('mon') and getattr(self.task,'_cancelled_by_user',False):
            self.task.mark_cancelled();self.task.cleanup();return
        if self.task.meta['finished'] == self.task.meta['total']:
            try:
                _err = self.task.rename_fname()
            except Exception as exc:
                if isinstance(exc,InterruptedError) and self._exit('mon') and getattr(self.task,'_cancelled_by_user',False):
                    self.task.mark_cancelled()
                else:
                    self.task.state = TASK_STATE_FAILED
                    from .errors import report_internal
                    report_internal(self.task,exc)
                self.task.cleanup()
                return
            if _err:
                self.logger.warning(i18n.XEH_RENAME_HAS_ERRORS % (
                    "\n".join(map(lambda x:"%s => %s : %s" % x, _err))
                ))
            self.set_title(i18n.TASK_FINISHED % self.task.guid)
            self.logger.info(i18n.TASK_FINISHED % self.task.guid)
            self.task.state = TASK_STATE_FINISHED
        if self.task.meta['finished'] != self.task.meta['total'] and not self._exit('mon'):
            self.task.state = TASK_STATE_FAILED
            if not getattr(self.task, '_duplicate_failed', False):
                self.task.log_error('Task incomplete; rerun to resume missing pages')
        self.task.cleanup()

if __name__ == '__main__':
    print(HttpReq().request("GET", "https://ipip.tk", lambda x:x, None, None))
