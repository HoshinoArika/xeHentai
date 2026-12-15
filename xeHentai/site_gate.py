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
from .errors import SiteStopped, classify, fingerprint, diagnostic, ip_ban_seconds, response_features


def _retry_after(value, now):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        if value:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0, math.ceil(date.timestamp()-now))
            except (TypeError, ValueError, OverflowError):
                pass
    return None


def _limit_info(response, now, default):
    """Return (delay, safe reason). Never log raw notices or inspect image data."""
    retry = response.headers.get('Retry-After')
    code = response.status_code
    header_limit = code == 429 or (code == 503 and retry)
    hint = _retry_after(retry, now) if retry else None
    if (code in (200,403,429,503) and
            not response.headers.get('content-type','').lower().startswith('image/') and
            response.content_length <= 16384 and (response.content_length or response.raw is None)):
        text = response.text.lower()
        # A normal gallery can contain comments quoting an entire ban notice.
        if not re.search(r'id=["\x27]gn["\x27]', text):
            seconds = ip_ban_seconds(text,getattr(response,'url',None))
            if seconds is not None:
                reason = 'IP 临时限制'
                if seconds:
                    reason += '，网站提示 %d 秒' % seconds
                if hint is not None and (not seconds or hint > seconds):
                    reason += '，Retry-After 指定 %d 秒' % hint
                    return hint, reason
                if seconds:
                    return seconds, reason
                return default, reason+'，未提供有效时长，按配置退避'
            if not header_limit and re.search(r'temporarily blocked|too many requests|excessive (?:page ?loads|requests)', text):
                seconds = sum(int(n)*{'day':86400,'hour':3600,'minute':60,'second':1}[unit]
                              for n,unit in re.findall(r'\b(\d{1,8})\s*(day|hour|minute|second)s?\b', text))
                return seconds or default, '网站临时限制'
    if header_limit:
        if hint is not None:
            return hint, '网站临时限制，Retry-After 指定 %d 秒' % hint
        return default, '网站临时限制，未提供有效时长，按配置退避'
    return None, ''


def cooldown(response, now, default):
    return _limit_info(response, now, default)[0]


def log_statistics(log, values):
    if not values:
        return
    def count(key):
        return int(values.get(key,0))
    if count('recovery_removed_files'):
        log.info('[下载恢复清理] 已删除 %d 个失效断点文件（%d 字节），单独统计，不计入画廊清理',
                 count('recovery_removed_files'),count('recovery_removed_bytes'))
    total = sum(count(kind+'_requests') for kind in ('gallery','listing','mpv','page','image','other'))
    log.info('[网络统计] 请求 %d · 图片 %d · 重定向 %d · 重试 %d · 地址刷新 %d · 续传 %d · 复用 %d 字节',
             total,count('image_requests'),count('redirects'),count('retry_requests'),
             count('address_refreshes'),count('resumed_transfers'),count('resumed_bytes'))
    log.info('[网络统计] 连接及传输异常 %d · 网络等待 %d 次 · 明确网站限制 %d 次 · 全局暂停 %d 次 · 恢复 %d 次',
             count('network_errors'),count('network_pauses'),count('site_limit_events'),
             count('pause_count'),count('resume_count'))
    log.info('[等待统计] 本轮站点暂停 %.2f 秒；请求累计等待（可重叠）限速 %.2f 秒、排队 %.2f 秒、网络退避 %.2f 秒、站点 %.2f 秒',
             values.get('waiting_seconds',0),values.get('request_rate_wait_seconds',0),
             values.get('request_queue_wait_seconds',0),values.get('request_network_wait_seconds',0),
             values.get('request_site_wait_seconds',0))


class SiteGate:
    def __init__(self, opts, clock=time.time, sleep=time.sleep):
        self.opts, self.now, self.sleep = opts, clock, sleep
        self.lock = threading.Lock()
        self.until = self.attempts = self.probe = 0
        self.kind = 'site'
        self.streak = self.site_attempts = 0
        self.recent_failure = None
        self.next = {}
        self.slots = {}
        self.rate_epoch = 0
        self.adaptive = opts.get('quality_adaptive_rate', False) and opts['request_rate_limit_enabled']
        self.interval = opts['quality_request_interval']
        self.stable = 0
        self.stopped = False
        self.reason = ''
        self.bad = deque()
        self.image_bad = deque()
        self.transport_failures = deque(maxlen=256)
        self.service_wait = {}
        self.network_until = self.outages = 0
        self.stable_since = self.now()
        self.observations = deque(maxlen=256)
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
                if self.until:
                    self.kind = data.get('kind','site')
                    self.streak = data.get('streak',0)
                    # A manual restart after the episode's retry ceiling may
                    # probe again, but never before the stored deadline.
                    if (self.kind=='unknown' and self.streak>=self.ceiling()
                            and not (self.batch and self.batch.is_file())):
                        self.streak=0
                    # Elapsed time before this engine started belongs to an earlier run.
                    self.wait_started = self.now()
                self.reason = data.get('reason','网站临时限制') if self.until else ''
                if self.until and self.adaptive:
                    self.interval = min(opts['quality_request_max_interval'],max(self.interval,data.get('interval',0)))
                if self.until and (not opts['auto_resume_after_site_limit'] or not self.ceiling()):
                    if self.until <= self.now():
                        self.until = 0
                        self.save()
        if self.batch and self.batch.is_file():
            batch = json.loads(self.batch.read_text('utf8'))
            self.site_attempts = batch.get('site_attempts',self.attempts)
            self.next = batch.get('next',{})
            self.slots = batch.get('slots',{})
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
            atomic_json(self.path, dict(until=self.until,reason=self.reason,interval=self.interval,
                                        attempts=self.attempts,started=self.wait_started,
                                        kind=self.kind,streak=self.streak))

    def save_batch(self):
        if self.batch:
            atomic_json(self.batch,dict(attempts=self.attempts,site_attempts=self.site_attempts,next=self.next,slots=self.slots,
                                        interval=self.interval,stable=self.stable))

    def _immediate(self):
        return (self.opts['adaptive_rate_recovery_enabled'] and
                self.opts['adaptive_recovery_mode']=='immediate')

    def needs_image_validation(self, req):
        """Only recovery candidates need an extra decode before the normal commit."""
        with self.lock:
            return self.probe==id(req) or (
                self.adaptive and self._immediate() and not self.until and
                self.interval>self.opts['quality_request_interval'] and
                getattr(req,'_rate_epoch',None)==self.rate_epoch)

    def _restore_rate(self, req):
        """Remove only adaptive delay. Preserve per-kind floors and explicit deadlines."""
        if not self.adaptive or not self._immediate():
            return
        base = self.opts['quality_request_interval']
        old = self.interval
        self.interval, self.stable, self.stable_since = base, 0, self.now()
        for key,(start,floor) in self.slots.items():
            self.next[key] = start + max(base,floor)
        if old != base:
            self.stats['immediate_rate_resets'] += 1
            req.logger.info('[限速恢复] 有效响应已确认，请求间隔 %.3f → %.3f 秒',old,base)
        self.save_batch()

    def _adjust(self, failed):
        if not self.adaptive:
            return
        if failed:
            self.rate_epoch += 1
            self.stable = 0
            self.stable_since = self.now()
            self.interval = min(self.opts['quality_request_max_interval'],
                                max(self.opts['quality_request_interval'], self.interval * 1.5))
            for key in self.next:
                self.next[key] = max(self.next[key], self.now() + self.interval)
            return
        if not self.opts['adaptive_rate_recovery_enabled']:
            return
        # Require a sustained sequence of successes. Idle time alone never reduces spacing.
        if not self.stable:
            self.stable_since = self.now()
        self.stable += 1
        if self.stable >= 3 and self.now()-self.stable_since >= self.opts['adaptive_recovery_window_seconds']:
            self.stable = 0
            base = self.opts['quality_request_interval']
            if self.interval > base:
                self.interval = max(base, round(self.interval * .65, 3))
            else:
                self.interval = max(self.opts['quality_request_min_interval'], round(self.interval-.05, 3))

    def add(self, name, value=1):
        with self.lock:
            self.stats[name] += value

    def identify(self, req, host):
        # In-memory per-run salt shared by legacy BAT children. Never persist hosts.
        import hashlib
        with self.lock:
            salt = str(self.batch or id(self))
            req._service = hashlib.sha256((salt+'|'+(host or '')).encode()).hexdigest()[:12]
            req._stage_start = self.now()

    def _service_stat(self, req, key):
        host = getattr(req, '_service', None)
        if host and self.opts['network_host_statistics']:
            self.stats['service_'+host+'_'+key] += 1

    def _stage(self, req, category):
        kind = getattr(req,'_site_kind','other')
        self._service_stat(req, category)
        if self.opts['network_stage_diagnostics'] and hasattr(req,'_stage_start'):
            self.stats[kind+'_response_seconds'] += max(0, self.now()-req._stage_start)

    def stream_failed(self, req, cause):
        with self.lock:
            if getattr(req,'_site_epoch',self.epoch) == self.epoch:
                self._network_error(req, cause, stream=True)

    def _network_error(self, req, cause, stream=False):
        now = self.now()
        kind = getattr(req, '_site_kind','other')
        service = getattr(req,'_service','unknown')
        opts = self.opts
        self.stats['network_errors'] += 1
        self.stats[cause+'_failures'] += 1
        if stream:
            self._service_stat(req, 'failures')
        else:
            self._stage(req, 'failures')
        failures = self.transport_failures
        cutoff = now - opts['site_anomaly_window_seconds']
        while failures and failures[0][0] < cutoff:
            failures.popleft()
        failures.append((now, service, kind, cause))
        # Keep HTTP content anomalies independent of ordinary socket errors.
        if kind != 'image' or not opts['separate_image_network_errors']:
            if getattr(req,'_rate_epoch',self.rate_epoch)==self.rate_epoch:
                self._adjust(True)
        if not opts['site_anomaly_detection']:
            return
        threshold = opts['site_anomaly_threshold']
        count = sum(1 for _,h,k,_ in failures if h==service and k==kind)
        initial, maximum = opts['network_retry_wait_seconds'], opts['network_retry_max_wait_seconds']
        if count >= threshold:
            delay = min(maximum, initial * 2**min(10, count-threshold))
            self.service_wait[service,kind] = now + delay
        # Only correlated connectivity loss across services or repeated proxy
        # unavailability should block unrelated traffic. Never create a site ban.
        broad = len({h for _,h,_,_ in failures}) > 1 and len({k for _,_,k,_ in failures}) > 1
        if len(failures) >= threshold and (broad or all(c=='proxy' for _,_,_,c in failures)):
            wait = min(maximum, initial * 2**min(10,self.outages))
            self.outages += 1
            self.network_until = now + wait
            self.stats['network_pauses'] += 1
            self.stats['network_wait_seconds'] += wait  # legacy counter of scheduled waits
            req.logger.warning('[网络等待] 多次连接失败，%d 秒后检查网络恢复状态',wait)

    def _success(self, req, image=False):
        kind = getattr(req,'_site_kind','other')
        self.stats[kind+'_successes'] += 1
        self._service_stat(req, 'successes')
        if self.opts['separate_image_network_errors']:
            self.transport_failures = deque((f for f in self.transport_failures
                                             if (f[2]=='image') != image), maxlen=256)
        else:
            self.transport_failures.clear()
        self.service_wait.pop((getattr(req,'_service','unknown'),kind),None)
        if self.outages and self.now() >= self.network_until:
            self.outages = 0
            self.stats['network_recoveries'] += 1
            req.logger.info('[网络恢复] 请求已成功，继续处理')
        bad = self.image_bad if image else self.bad
        if len(bad)>1 and self.opts['merge_repeated_errors']:
            req.logger.info('[响应恢复] 此前合并了 %d 次异常',len(bad))
        bad.clear()
        if (getattr(req, '_site_paced',False) and not self.until and
                getattr(req,'_rate_epoch',self.rate_epoch)==self.rate_epoch):
            if self._immediate() and self.interval > self.opts['quality_request_interval']:
                self._restore_rate(req)
            else:
                self._adjust(False)

    def snapshot(self):
        with self.lock:
            values = Counter(self.stats)
            if self.until:
                values['waiting_seconds'] += max(0,min(self.until,self.now())-self.wait_started)
            return values

    def write_stats(self):
        if not self.batch or not self.opts.get('network_statistics_enabled',True):
            return
        target = self.batch.parent.parent/'network_summary.json'
        values = self.snapshot()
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
        if getattr(req, '_rendition', None):
            self.stats[req._rendition+'_requests'] += 1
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

    def ceiling(self):
        return self.opts['unknown_response_max_resume_attempts' if self.kind=='unknown'
                         else 'site_limit_max_resume_attempts']

    def used(self):
        return self.streak if self.kind=='unknown' else self.site_attempts

    def status_text(self):
        left = max(0,math.ceil(self.until-self.now()))
        eta = time.strftime('%H:%M:%S',time.localtime(self.until))
        return '%s | 剩余 %d:%02d | %s 恢复检查 | 尝试 %d/%d' % (
            self.reason,left//60,left%60,eta,self.used(),self.ceiling())

    def _status(self, req, now):
        if now-self.last_status < self.opts['site_wait_progress_seconds']:
            return
        self.last_status = now
        message = '[等待恢复] ' + self.status_text()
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
        service = (getattr(req,'_service','unknown'), kind)
        ticket = (int(bg and self.opts['background_request_priority']=='low'),req,service)
        def priority(item):
            return -1 if getattr(item[1],'_foreground_priority',lambda:False)() else item[0]
        req._gate_state = '请求排队'
        elapsed = Counter()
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
                                              self.used() >= self.ceiling()):
                            self.stopped = True
                            raise SiteStopped(self.reason+'，已保存等待时间，本轮停止请求')
                        if self.probe and self.probe != id(req):
                            wait = max(wait,.25)
                        if wait:
                            self._status(req,now)
                    if paced and self.opts['request_rate_limit_enabled']:
                        wait = max(wait,self.next.get(key,0)-now)
                    if not self.until:
                        wait = max(wait, self.network_until-now, self.service_wait.get(service,0)-now)
                    eligible = (t for t in self.waiters if self.until or self.service_wait.get(t[2],0)<=now)
                    if not self.probe and min(eligible,key=priority,default=None) is not ticket:
                        wait = max(wait,.05)
                    if wait <= 0:
                        if self.until and not self.probe:
                            self.attempts += 1
                            if self.kind=='site':
                                self.site_attempts += 1
                            self.stats['waiting_seconds'] += max(0,self.until-self.wait_started)
                            self.wait_started = self.until
                            self.save_batch()
                            self.probe = id(req)
                            req.logger.info('[恢复检查] 仅放行一个请求，等待有效内容')
                        if paced and self.opts['request_rate_limit_enabled']:
                            spacing = max(self.interval,self.opts.get(field) or 0)
                            self.slots[key] = (now,self.opts.get(field) or 0)
                            self.next[key] = now+spacing
                        req._rate_epoch = self.rate_epoch
                        req._gate_state = '等待网页响应'
                        if getattr(req,'_background',False):
                            if not hasattr(req,'_gate_totals'):req._gate_totals = Counter()
                            req._gate_totals.update(elapsed)
                        req._site_epoch = self.epoch
                        req._stage_start = now
                        self._record(req,now)
                        self._service_stat(req, 'requests')
                        return
                    if self.until:
                        phase,label = 'site','站点暂停或单请求恢复'
                    elif max(self.network_until,self.service_wait.get(service,0))>now:
                        phase,label = 'network','网络退避'
                    elif paced and self.opts['request_rate_limit_enabled'] and self.next.get(key,0)>now:
                        phase,label = 'rate','请求间隔'
                    else:
                        phase,label = 'queue','请求排队'
                    req._gate_state = '%s（间隔 %.3f 秒）'%(label,self.interval)
                self.sleep(min(wait,.25))
                elapsed[phase] += max(0,self.now()-now)
        finally:
            with self.lock:
                self.waiters.remove(ticket)
                for phase,seconds in elapsed.items():
                    self.stats['request_'+phase+'_wait_seconds'] += seconds

    def _pause(self,req,delay,reason,kind='site',adjust=True):
        if self.until and self.probe != id(req):
            # Several in-flight requests may see one notice. Only a longer
            # explicit deadline can change the outstanding recovery.
            deadline = self.now()+delay+self.opts['site_limit_extra_wait_seconds']
            if kind=='site' and deadline>self.until:
                self.until,self.kind,self.reason = deadline,kind,reason
                self.epoch += 1
                self.probe = 0
                self.save()
                log = getattr(self,'logger',None) or req.logger
                log.warning('[等待更新] 收到更长的网站限制，%s',self.status_text())
            return True
        if self.probe == id(req):
            self.stats['failed_probes'] += 1
            self.streak = self.streak+1 if kind==self.kind else 0
        elif not self.until:
            self.streak = 0
            if kind=='unknown' and self.recent_failure:
                when,count = self.recent_failure
                if self.now()-when < self.opts['site_anomaly_window_seconds']:
                    self.streak = count
        extra = self.opts['site_limit_extra_wait_seconds']
        if kind=='unknown':
            extra = 0
            delay = min(self.opts['unknown_response_max_wait_seconds'],
                        self.opts['unknown_response_initial_wait_seconds']*2**min(20,self.streak))
        deadline = self.now()+delay+extra
        # A late in-flight response may extend a cooldown but never shorten it.
        if deadline >= self.until:
            self.kind,self.reason = kind,reason
        self.wait_started = self.now()
        self.probe = 0
        self.epoch += 1
        self.bad.clear()
        self.image_bad.clear()
        if adjust:self._adjust(True)
        self.until = max(self.until,deadline)
        self.stats['pause_count'] += 1
        self.last_status = float('-inf')
        self.save()
        log = getattr(self,'logger',None) or req.logger
        log.warning('[全局暂停] %s，暂停前后台新请求 %d 秒，已完成的页面保留 | 额外等待 %d 秒 | %s 恢复检查',
                    self.reason,math.ceil(self.until-self.now()),extra,
                    time.strftime('%H:%M:%S',time.localtime(self.until)))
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
        repeats=0
        if tag:
            self.observations.append((now,tag))
            repeats=sum(1 for when,key in self.observations
                        if key==tag and now-when<=opts['site_anomaly_window_seconds'])
        diagnostic(opts,category,status=status,size=size,kind=getattr(req,'_site_kind','other'),
                   **response_features(response,opts,req,repeats),
                   fingerprint=tag[:opts['diagnostic_preview_max_bytes']] if tag and opts['diagnostic_response_preview'] else None)
        bad = self.image_bad if getattr(req,'_site_kind','') == 'image' else self.bad
        cutoff = now-opts['site_anomaly_window_seconds']
        while bad and bad[0][0] < cutoff:
            bad.popleft()
        bad.append((now,category))
        n = len(bad)
        why = {'invalid':'返回内容不符合预期','network':'网络连接失败','server':'服务器异常'}[category]
        if n==1 or not opts['merge_repeated_errors'] or bad[-2][1]!=category:
            req.logger.warning('[响应异常] %s，HTTP %d，%d B，连续 %d 次',why,status,size,n)
        if probe or (opts['site_anomaly_detection'] and opts['site_pause_unknown_response'] and
                     n >= opts['site_anomaly_threshold']):
            event = '恢复检查未通过' if probe else '连续 %d 次异常'%n
            return self._pause(req,default,'%s，%s，HTTP %d · %d B，未知响应保护' %
                               (event,why,status,size),'unknown',adjust=probe or n==1)
        if n==1 and (bad is self.bad or not opts['separate_image_network_errors']):
            self._adjust(True)
        return False

    def complete(self, req, response=None):
        """Return True to retry the same request after the gate has granted permission."""
        with self.lock:
            if hasattr(req,'_gate_totals') and isinstance(req._gate_totals,Counter):
                req._gate_totals['http'] += max(0,self.now()-req._stage_start)
            probe = self.probe == id(req)
            depth = (self.streak+int(probe)) if self.kind=='site' else 0
            default = self.opts['site_limit_default_wait_seconds'] * 2**min(4,depth)
            delay, reason = _limit_info(response,self.now(),default) if response is not None else (None, '')
            if delay is not None:
                self.stats['site_limit_events'] += 1
                diagnostic(self.opts,'site_limit',status=response.status_code,delay=delay,
                           **response_features(response,self.opts,req,0))
                return self._pause(req,delay,reason)
            if getattr(req,'_site_epoch',self.epoch) != self.epoch:
                # No pre-pause response may clear the cooldown. Preserve valid
                # in-flight data, and defer invalid pages until the next grant.
                return response is not None and classify(response,getattr(req,'_site_kind','other')) in ('invalid','server')
            if response is None:
                self._network_error(req, getattr(req, '_failure_kind','connection'))
                if probe:
                    return self._pause(req,default,'恢复检查连接失败，网络保护','unknown',adjust=False)
                return False
            kind = getattr(req,'_site_kind','other')
            category = classify(response,kind,self.opts['site_response_validation'] or
                                (probe and self.opts['site_resume_validation']))
            req._site_category = category
            self._stage(req, 'headers' if category=='image' else category)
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
                    return self._pause(req,default,'恢复检查未获得有效页面','unknown')
                return False
            if category=='image' and probe:
                # A header alone does not confirm that the stream contains an image.
                return False
            if category=='valid':
                self._success(req)
            if probe:
                self._resume(req)
            return False

    def _resume(self, req):
        if self._immediate():
            self.recent_failure = None
            self._restore_rate(req)
        elif self.kind=='unknown':
            self.recent_failure = self.now(),self.streak+1
        self.kind,self.streak = 'site',0
        self.probe = self.until = 0
        self.reason = ''
        self.bad.clear()
        self.stats['resume_count'] += 1
        self.save()
        log = getattr(self,'logger',None) or req.logger
        log.info('[恢复成功] 已验证响应内容，继续未完成任务，当前请求间隔 %.3f 秒',self.interval)

    def release(self,req,verified=False):
        """Never leave other threads waiting for a cancelled probe or broken redirect."""
        with self.lock:
            if (verified and getattr(req,'_site_category',None)=='image' and
                    getattr(req,'_site_epoch',self.epoch)==self.epoch):
                self._success(req, image=True)
                req._site_category = None
            if self.probe != id(req):
                return
            if verified:
                self._resume(req)
            else:
                self._pause(req,self.opts['site_limit_default_wait_seconds'],'恢复检查未完成','unknown')
