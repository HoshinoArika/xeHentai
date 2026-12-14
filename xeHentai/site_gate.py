"""One clock per engine for website cooldowns, including redirects and retries."""
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import re
import threading
import time
from .integrity import atomic_json


from collections import Counter, deque
from .errors import SiteStopped, classify, fingerprint, diagnostic


def cooldown(response, now, default):
    """Return seconds, or None for a normal response. Never read an image stream."""
    retry = response.headers.get('Retry-After')
    if response.status_code == 429 or (response.status_code == 503 and retry):
        try:
            return max(0, int(retry))
        except (TypeError, ValueError):
            if retry:
                try:
                    date = parsedate_to_datetime(retry)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    return max(0, math.ceil(date.timestamp()-now))
                except (TypeError, ValueError, OverflowError):
                    pass
        return default
    if response.status_code not in (200,403,503):
        return None
    if response.headers.get('content-type','').lower().startswith('image/'):
        return None
    if response.content_length > 16384 or (not response.content_length and response.raw is not None):
        return None
    text = response.text.lower()
    if not re.search(r'your ip address has been temporarily banned|temporarily blocked|too many requests|excessive (?:page ?loads|requests)', text):
        return None
    seconds = sum(int(n)*{'day':86400,'hour':3600,'minute':60,'second':1}[unit]
                  for n,unit in re.findall(r'\b(\d+)\s*(day|hour|minute|second)s?\b', text))
    return seconds or default


class SiteGate:
    def __init__(self, opts, clock=time.time, sleep=time.sleep):
        self.opts, self.now, self.sleep = opts, clock, sleep
        self.lock = threading.Lock()
        self.until = self.attempts = self.probe = 0
        self.next = {}
        self.adaptive = opts.get('quality_adaptive_rate', False) and opts['request_rate_limit_enabled']
        self.interval = opts['quality_request_interval']
        self.stable = 0
        self.stopped = False
        self.reason = ''
        self.bad = deque()
        self.waiters = []
        self.epoch = 0
        self.last_status = self.last_log = float('-inf')
        self.stats = Counter()
        self.starts = deque()
        self.wait_started = self.now()
        self.last_start = {}
        self.fingerprints = Counter()
        self.path = self.batch = None
        if opts.get('run_directory'):
            self.batch = Path(opts['run_directory'])/'work'/'site-attempts.json'
            if self.batch.is_file():
                self.attempts = json.loads(self.batch.read_text('utf8'))['attempts']
        if opts.get('site_wait_persist',True) and (opts.get('runtime_enabled') or opts.get('run_directory')):
            self.path = Path(opts['runtime_dir'])/'site-wait.json'
            if self.path.is_file():
                data = json.loads(self.path.read_text('utf8'))
                self.until = data['until']
                self.reason = data.get('reason','网站临时限制') if self.until else ''
                if self.until and self.adaptive:
                    self.interval = min(opts['quality_request_max_interval'],max(self.interval,data.get('interval',0)))
                if self.until and (not opts['auto_resume_after_site_limit'] or not opts['site_limit_max_resume_attempts']):
                    if self.until <= self.now():
                        self.until = 0
                        self.save()
        if self.batch and self.batch.is_file():
            batch = json.loads(self.batch.read_text('utf8'))
            self.next = batch.get('next',{})
            if self.adaptive:
                self.interval = min(opts['quality_request_max_interval'],
                                    max(opts['quality_request_min_interval'], batch.get('interval',self.interval)))
                self.stable = batch.get('stable',0)
        if self.until and self.adaptive:
            self.interval = max(self.interval, opts['quality_request_interval'])
            self.stable = 0

    def configure(self):
        # RPC/CLI updates after engine construction must not drop a site cooldown.
        with self.lock:
            self.adaptive = self.opts['quality_adaptive_rate'] and self.opts['request_rate_limit_enabled']
            self.interval = self.opts['quality_request_interval']
            self.stable = 0

    def save(self):
        if self.path:
            atomic_json(self.path, dict(until=self.until,reason=self.reason,interval=self.interval,attempts=self.attempts))

    def save_batch(self):
        if self.batch:
            atomic_json(self.batch,dict(attempts=self.attempts,next=self.next,interval=self.interval,stable=self.stable))

    def _adjust(self, failed):
        if not self.adaptive:
            return
        if failed:
            self.stable = 0
            self.interval = min(self.opts['quality_request_max_interval'],
                                max(self.opts['quality_request_interval'], self.interval * 1.5))
            for key in self.next:
                self.next[key] = max(self.next[key], self.now() + self.interval)
        else:
            self.stable += 1
            if self.stable >= 60:
                self.stable = 0
                self.interval = max(self.opts['quality_request_min_interval'], round(self.interval-.05, 3))

    def write_stats(self):
        if not self.batch or not self.opts.get('network_statistics_enabled',True):
            return
        target = self.batch.parent.parent/'network_summary.json'
        values = Counter(self.stats)
        if self.until:
            values['waiting_seconds'] += max(0,self.now()-self.wait_started)
        if target.exists():
            old = json.loads(target.read_text('utf8'))
            for k,v in old.items():
                if k == 'peak_per_minute':
                    values[k] = max(v,values[k])
                elif not k.endswith('_average_seconds'):
                    values[k] += v
        for k in list(values):
            if k.endswith('_gap_count'):
                key = k[:-10]
                values[key+'_average_seconds'] = round(values[key+'_gap_seconds']/values[k],3)
        atomic_json(target,dict(values))

    def _record(self, req, now):
        kind = getattr(req,'_site_kind','other')
        self.stats[kind+'_requests'] += 1
        if getattr(req,'_background',False):
            self.stats['background_requests'] += 1
        if getattr(req,'_site_retry',False):
            self.stats['retry_requests'] += 1
        while self.starts and self.starts[0] <= now-60:
            self.starts.popleft()
        self.starts.append(now)
        self.stats['peak_per_minute'] = max(self.stats['peak_per_minute'],len(self.starts))
        if kind in self.last_start:
            self.stats[kind+'_gap_seconds'] += now-self.last_start[kind]
            self.stats[kind+'_gap_count'] += 1
        self.last_start[kind] = now

    def _status(self, req, now):
        if now-self.last_status < self.opts['site_wait_progress_seconds']:
            return
        self.last_status = now
        message = '[等待恢复] %s，剩余 %d 秒，恢复尝试 %d/%d' % (
            self.reason, max(0,math.ceil(self.until-now)),self.attempts,self.opts['site_limit_max_resume_attempts'])
        log = getattr(self,'logger',None) or req.logger
        live = getattr(log,'show_download',lambda *a:False)(self,message,'等待')
        if not live or now-self.last_log >= self.opts['site_wait_log_interval_seconds']:
            self.last_log = now
            log.info(message, _console=not live)

    def enter(self, req, paced):
        req._site_paced = paced
        bg = getattr(req,'_background',False)
        key = 'background' if bg and not self.opts['share_request_rate_limit'] else 'main'
        kind = getattr(req,'_site_kind','other')
        field = {'gallery':'metadata_request_interval','listing':'metadata_request_interval',
                 'mpv':'metadata_request_interval','image':'image_request_interval'}.get(kind)
        ticket = (int(bg and self.opts['background_request_priority']=='low'),object())
        with self.lock:
            self.waiters.append(ticket)
        try:
            while True:
                if getattr(req,'_exit',lambda r:False)(req):
                    raise InterruptedError('site wait cancelled')
                with self.lock:
                    now = self.now()
                    if self.stopped:
                        raise SiteStopped(self.reason or '网站暂不可用，已保存进度')
                    wait = max(0,self.until-now)
                    if self.until:
                        if not self.probe and (not self.opts['auto_resume_after_site_limit'] or
                                              self.attempts >= self.opts['site_limit_max_resume_attempts']):
                            self.stopped = True
                            raise SiteStopped(self.reason+'，已保存等待时间，本轮停止请求')
                        if self.probe and self.probe != id(req):
                            wait = max(wait,.25)
                        if wait:
                            self._status(req,now)
                    if paced and self.opts['request_rate_limit_enabled']:
                        wait = max(wait,self.next.get(key,0)-now)
                    if not self.probe and min(self.waiters,key=lambda t:t[0]) is not ticket:
                        wait = max(wait,.05)
                    if wait <= 0:
                        if self.until and not self.probe:
                            self.attempts += 1
                            self.save_batch()
                            self.probe = id(req)
                            req.logger.info('[恢复检查] 仅放行一个请求，等待有效内容')
                        if paced and self.opts['request_rate_limit_enabled']:
                            spacing = max(self.interval,self.opts.get(field) or 0)
                            self.next[key] = now+spacing
                        req._site_epoch = self.epoch
                        self._record(req,now)
                        return
                self.sleep(min(wait,.25))
        finally:
            with self.lock:
                self.waiters.remove(ticket)

    def _pause(self,req,delay,reason):
        self.reason = reason
        if not self.until:
            self.wait_started = self.now()
        self.probe = 0
        self.epoch += 1
        self.bad.clear()
        self._adjust(True)
        self.until = max(self.until,self.now()+delay+self.opts['site_limit_extra_wait_seconds'])
        self.stats['pause_count'] += 1
        self.last_status = float('-inf')
        self.save()
        log = getattr(self,'logger',None) or req.logger
        log.warning('[全局暂停] %s，暂停前后台新请求 %d 秒，已完成的页面保留',
                    reason,math.ceil(self.until-self.now()))
        return True

    def _anomaly(self, req, response, category, probe, default):
        now = self.now()
        opts = self.opts
        self.stats[category+'_errors'] += 1
        tag = fingerprint(response,opts)
        if tag:
            self.fingerprints[tag] += 1
            if self.fingerprints[tag]>1:
                self.stats['repeated_responses'] += 1
        size = getattr(response,'content_length',0)
        status = getattr(response,'status_code',0)
        diagnostic(opts,category,status=status,size=size,kind=getattr(req,'_site_kind','other'),
                   fingerprint=tag[:opts['diagnostic_preview_max_bytes']] if tag and opts['diagnostic_response_preview'] else None)
        cutoff = now-opts['site_anomaly_window_seconds']
        while self.bad and self.bad[0][0] < cutoff:
            self.bad.popleft()
        self.bad.append((now,category))
        n = len(self.bad)
        why = {'invalid':'返回内容不符合预期','network':'网络连接失败','server':'服务器异常'}[category]
        if n==1 or not opts['merge_repeated_errors'] or self.bad[-2][1]!=category:
            req.logger.warning('[响应异常] %s，HTTP %d，%d B，连续 %d 次',why,status,size,n)
        if probe or (opts['site_anomaly_detection'] and opts['site_pause_unknown_response'] and
                     n >= opts['site_anomaly_threshold']):
            return self._pause(req,default,'恢复检查未通过' if probe else '连续 %d 次异常，%s，原因待确认'%(n,why))
        self._adjust(True)
        return False

    def complete(self, req, response=None):
        """Return True to retry the same request after the gate has granted permission."""
        with self.lock:
            probe = self.probe == id(req)
            default = self.opts['site_limit_default_wait_seconds'] * 2**min(4,self.attempts)
            delay = None if response is None else cooldown(response,self.now(),default)
            if delay is not None:
                self.stats['site_limit_events'] += 1
                return self._pause(req,delay,'网站临时限制')
            if getattr(req,'_site_epoch',self.epoch) != self.epoch:
                # No pre-pause response may clear the cooldown. Preserve valid
                # in-flight data, and defer invalid pages until the next grant.
                return response is not None and classify(response,getattr(req,'_site_kind','other')) in ('invalid','server')
            if response is None:
                return self._anomaly(req,None,'network',probe,default)
            kind = getattr(req,'_site_kind','other')
            category = classify(response,kind,self.opts['site_response_validation'] or
                                (probe and self.opts['site_resume_validation']))
            req._site_category = category
            if category=='authentication':
                self.probe = 0
                self.reason = '请在浏览器确认登录或完成验证后重新运行'
                self.stopped = True
                raise SiteStopped(self.reason)
            if category == 'redirect':
                self.stats['redirects'] += 1
                return False
            if category in ('invalid','server'):
                paused = self._anomaly(req,response,category,probe,default)
                return paused or (self.opts['site_anomaly_detection'] and
                                  self.opts['site_pause_unknown_response'] and
                                  getattr(req,'_site_invalid',0)+1 < self.opts['site_anomaly_threshold'])
            if category in ('resource','quota','removed'):
                if probe:
                    return self._pause(req,default,'恢复检查未获得有效页面')
                return False
            if category=='image' and probe:
                # A header alone does not confirm that the stream contains an image.
                return False
            if category=='valid':
                if self.bad and len(self.bad)>1 and self.opts['merge_repeated_errors']:
                    req.logger.info('[响应恢复] 此前合并了 %d 次异常',len(self.bad))
                self.bad.clear()
                if getattr(req,'_site_paced',False):
                    self._adjust(False)
            if probe:
                self._resume(req)
            return False

    def _resume(self, req):
        self.probe = self.until = 0
        self.reason = ''
        self.bad.clear()
        self.stats['resume_count'] += 1
        self.stats['waiting_seconds'] += max(0,self.now()-self.wait_started)
        self.save()
        log = getattr(self,'logger',None) or req.logger
        log.info('[恢复成功] 已验证响应内容，继续未完成任务')

    def release(self,req,verified=False):
        """Never leave other threads waiting for a cancelled probe or broken redirect."""
        with self.lock:
            if self.probe != id(req):
                return
            if verified:
                self._resume(req)
            else:
                self._pause(req,self.opts['site_limit_default_wait_seconds'],'恢复检查未完成')
