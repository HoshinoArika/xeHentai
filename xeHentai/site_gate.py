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


class SiteStopped(RuntimeError):
    pass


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
        self.path = self.batch = None
        if opts.get('run_directory'):
            self.batch = Path(opts['run_directory'])/'work'/'site-attempts.json'
            if self.batch.is_file():
                self.attempts = json.loads(self.batch.read_text('utf8'))['attempts']
        if opts.get('runtime_enabled') or opts.get('run_directory'):
            self.path = Path(opts['runtime_dir'])/'site-wait.json'
            if self.path.is_file():
                data = json.loads(self.path.read_text('utf8'))
                self.until = data['until']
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
            atomic_json(self.path, dict(until=self.until))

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

    def enter(self, req, paced):
        req._site_paced = paced
        key = 'background' if getattr(req,'_background',False) and not self.opts['share_request_rate_limit'] else 'main'
        last = None
        while True:
            if getattr(req,'_exit',lambda r:False)(req):
                raise InterruptedError('site wait cancelled')
            with self.lock:
                now = self.now()
                if self.stopped:
                    raise SiteStopped('网站已限制访问，本轮停止请求')
                wait = max(0, self.until-now)
                if self.until:
                    if not self.probe and (not self.opts['auto_resume_after_site_limit'] or self.attempts >= self.opts['site_limit_max_resume_attempts']):
                        self.stopped = True
                        raise SiteStopped('网站限制，已保存恢复时间，本轮停止请求')
                    if self.probe:
                        wait = max(wait, .25)
                if paced and self.opts['request_rate_limit_enabled']:
                    wait = max(wait, self.next.get(key,0)-now)
                if wait <= 0:
                    if self.until:
                        self.attempts += 1
                        self.save_batch()
                        self.probe = id(req)
                    if paced and self.opts['request_rate_limit_enabled']:
                        self.next[key] = now + self.interval
                    return
                if self.until and (last is None or now-last >= 5):
                    last = now
                    req.logger.info('网站限制等待恢复，剩余 %d 秒', math.ceil(wait))
            self.sleep(min(wait,.25))

    def complete(self, req, response=None):
        """Single trial after cooldown. A failed trial cannot release all waiting workers."""
        with self.lock:
            probe = self.probe == id(req)
            if probe:
                self.probe = 0
            delay = None if response is None else cooldown(
                response, self.now(), self.opts['site_limit_default_wait_seconds'] * 2**min(4, self.attempts))
            if delay is not None:
                self._adjust(True)
                self.until = max(self.until, self.now()+delay+self.opts['site_limit_extra_wait_seconds'])
                self.save()
                req.logger.warning('网站临时限制，暂停新请求 %d 秒', math.ceil(self.until-self.now()))
                return True
            if getattr(req,'_site_paced',False) and (not self.until or probe):
                if response is None or response.status_code in (403, 408) or response.status_code >= 500:
                    self._adjust(True)
                elif response.status_code == 200:
                    self._adjust(False)
            if probe:
                if response is None or not 200 <= response.status_code < 400:
                    self.stopped = True
                    raise SiteStopped('网站恢复探测未成功，本轮暂停')
                self.until = 0
                self.save()
                req.logger.info('网站恢复响应，继续未完成任务')
            return False
