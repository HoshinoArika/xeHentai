#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import re
import sys
import math
import json
import time
import traceback
from pathlib import Path
from .task import Task
from .gallery_roots import LibraryChanged
from . import util
from . import proxy
from . import filters
from .rpc import RPCServer
from .i18n import i18n
from .util import logger
from .const import *
from .version import display
from .worker import *
from queue import Queue, Empty

from . import configuration as config_loader
from .errors import PageError, SiteStopped, report_internal, diagnostic

class xeHentai(object):
    def __init__(self, configuration=None):
        self.verstr = display()
        self.logger = logger.Logger()
        self._exit = False
        self._user_cancelled = False
        self._cleanup_lock = RLock()
        self._state_lock = RLock()
        self.tasks = Queue() # for queueing, stores gid only
        self.last_task_guid = None
        self._all_tasks = {} # for saving states
        self._all_threads = [[] for i in range(20)]
        self.cfg = config_loader.load()[0] if configuration is None else config_loader.resolve(configuration)
        from .site_gate import SiteGate
        self.site_gate = SiteGate(self.cfg)
        self.site_gate.logger = self.logger
        self._pause_reason = ''
        self.proxy = None
        self.cookies = {"nw": "1"}
        self.headers = {
            'User-Agent': util.make_ua(),
            'Accept-Charset': 'utf-8;q=0.7,*;q=0.7',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Connection': 'keep-alive'
        }
        self.has_login = False
        from .check_engine import VerificationRuntime
        self._verification_runtime=VerificationRuntime()
        self._prechecker=None
        self._library = None
        self.load_session()
        self.rpc = None

    def update_config(self, **cfg_dict):
        updates = {k:v for k, v in cfg_dict.items() if k not in ('ignored_errors',)}
        from .check_engine import settings
        settings(dict(self.cfg, **updates))
        from .naming import settings as naming_settings
        naming_settings(dict(self.cfg, **updates))
        from .image_names import settings as image_name_settings
        image_name_settings(dict(self.cfg, **updates))
        from .precheck import settings as precheck_settings
        precheck_settings(dict(self.cfg, **updates))
        config_loader.validate(dict(self.cfg, **updates))
        changed_rate = any(self.cfg.get(k) != v and (k.startswith('quality_request_') or
                           k in ('quality_adaptive_rate','request_rate_limit_enabled')) for k,v in updates.items())
        if any(k in updates and updates[k] != self.cfg.get(k) for k in ('dir','finished_dir','pending_delete_dir')):
            from .gallery_roots import enabled
            if self.rpc and (enabled(self.cfg) or enabled(updates)):
                raise ValueError('多目录运行中不能切换根目录，请修改配置并重新启动')
            if self._library and self._prechecker:
                raise ValueError('后台预检查期间不能切换画廊根目录')
            self._library = None
        self.cfg.update(updates)
        if changed_rate:
            self.site_gate.configure()
        # merge ignored errors list
        if 'ignored_errors' in cfg_dict and cfg_dict['ignored_errors']:
            self.cfg['ignored_errors'] = list(set(self.cfg['ignored_errors'] + cfg_dict['ignored_errors']))
        self.logger.set_level(logger.Logger.WARNING - self.cfg['log_verbose'])
        self.logger.verbose("cfg %s" % config_loader.redact(self.cfg))
        if cfg_dict.get('proxy'):
            if not self.proxy: # else we keep it None
                self.proxy = proxy.Pool()
            for p in self.cfg['proxy']:
                try:
                    self.proxy.add_proxy(p)
                except Exception as ex:
                    self.logger.warning(traceback.format_exc())
            self.logger.debug(i18n.PROXY_CANDIDATE_CNT % len(self.proxy.proxies))
        if cfg_dict.get('dir') and not os.path.exists(cfg_dict['dir']):
            try:
                os.makedirs(cfg_dict['dir'])
            except OSError as ex:
                self.logger.error(i18n.ERR_CANNOT_CREATE_DIR % cfg_dict['dir'])
        if not self.rpc and self.cfg['rpc_port'] and self.cfg['rpc_interface']:
            self.rpc = RPCServer(self, (self.cfg['rpc_interface'], int(self.cfg['rpc_port'])),
                secret = None if 'rpc_secret' not in self.cfg else self.cfg['rpc_secret'],
                open_browser = False if 'rpc_open_browser' not in self.cfg else self.cfg['rpc_open_browser'],
                logger = self.logger)
            if not RE_LOCAL_ADDR.match(self.cfg['rpc_interface']) and \
                not self.cfg['rpc_secret']:
                self.logger.warning(i18n.RPC_TOO_OPEN % self.cfg['rpc_interface'])
            self.rpc.start()
        self.logger.set_logfile(self.cfg['log_path'])
        self.logger.set_mirror(self.cfg.get('log_mirror'))
        self.logger.set_additional_files([self.cfg.get('_launcher_capture'),self.cfg.get('_launcher_script_log')])
        self.logger.set_console_details(self.cfg.get('log_console_details',False))
        self.logger.live_download = self.cfg.get('live_download_status', True)
        return ERR_NO_ERROR, ""

    def _get_httpreq(self, proxy_policy):
        request = HttpReq(self.headers, logger=self.logger, proxy=self.proxy, proxy_policy=proxy_policy, retry=self.cfg["request_retries"], timeout=self.cfg["metadata_timeout_seconds"])
        request.site_gate = self.site_gate
        request._exit = lambda unused: self._exit >= XEH_STATE_FULL_EXIT
        if self.cfg.get("run_directory"):
            request.debug_path=os.path.join(self.cfg["run_directory"],"debug.htm")
        return request

    def _get_httpworker(self, tid, task_q, flt, suc, fail, keep_alive, proxy_policy, timeout, stream_mode, lowspeed_threshold, task_logger=None):
        worker = HttpWorker(tid, task_q, flt, suc, fail,
            headers = self.headers, proxy = self.proxy, logger = task_logger or self.logger,
            keep_alive = keep_alive, proxy_policy = proxy_policy, timeout = timeout, stream_mode = stream_mode,
            lowspeed_threshold = lowspeed_threshold, retry=self.cfg["worker_request_retries"])
        worker.site_gate = self.site_gate
        worker._exit=lambda unused:self._exit >= XEH_STATE_FULL_EXIT
        return worker

    def library(self):
        from .gallery_roots import enabled, Library
        if enabled(self.cfg) and self._library is None:
            self._library = Library(self.cfg, self.logger, lambda: self._exit >= XEH_STATE_FULL_EXIT)
        return self._library

    def _route_task(self, task):
        library = self.library()
        if not library or not getattr(task, 'gid', None):
            return False
        task._library = library
        try:
            if library.excludes(task.gid,refresh=True):
                task.skipped = True
                task.state = TASK_STATE_FINISHED
                task.logger.activity('待删除','[待删除 · 已跳过] 不检查、不下载、不删除 | URL: %s', task.url)
                return True
        except (OSError, ValueError) as exc:
            task._last_error = '待删除目录无法确认，暂停处理：' + str(exc)
            task._pending_status = 'paused'
            task.state = TASK_STATE_PAUSED
            task.logger.warning('%s | URL: %s', task._last_error, task.url)
            return True
        return False

    def add_task(self, url, **cfg_dict):
        url = url.strip()
        cfg = {k:v for k, v in self.cfg.items() if k in (
            "dir", "finished_dir", "pending_delete_dir", "download_ori", "download_thread_cnt", "scan_thread_cnt",
            "manifest_compression_level", "manifest_max_decoded_mib",
            "run_directory", "launcher_joined", "runtime_enabled", "cleanup_temp_after_success", "original_backup_policy", "keep_check_cache_after_success",
            "verify_scheduler", "verify_background_share_percent", "verify_workload_aware", "verify_memory_pressure_guard",
            "show_verification_resources", "show_animation_progress",
            "verify_auto_parallel_core_limit", "verify_auto_io_thread_limit", "verify_progress_interval_seconds", "verify_checkpoint_interval_seconds",
            "background_metadata_ttl_seconds", "background_request_retries", "background_timeout_seconds",
            "image_name_mode", "image_index_width", "check_image_names", "rename_existing_images",
            "proxy_image", "proxy_image_only", "ignored_errors", "low_speed_threshold",
            "gallery_name", "gallery_name_conflict", "name_list_separator", "name_max_values", "name_aliases_file",
            "smb_dir_name_max_utf8_bytes", "directory_name_auto_retry",
            "name_truncate", "name_truncate_mode", "dir_name_max_utf8_bytes", "file_name_max_utf8_bytes", "path_max_utf16_units",
            "verify_io_threads", "verify_prefetch_mib", "verify_pipeline", "verify_mode", "verify_cores", "verify_cpu_list", "verify_level", "verify_originals", "verify_images", "image_format", "image_quality", "rename_ori", "make_archive", "delete_task_files", "jpn_title", "download_range", "download_timeout")}
        from .config import CONFIG
        cfg.update({k:self.cfg[k] for group in ('quality','request_control','cleanup') for k in CONFIG[group]})
        cfg.update({key:self.cfg[key] for key in CONFIG['network'] if key != 'proxy'})
        from .gallery_roots import enabled
        if (self.library() or enabled(cfg_dict)) and any(k in cfg_dict and cfg_dict[k] != self.cfg[k]
                                  for k in ('dir','finished_dir','pending_delete_dir')):
            raise ValueError('多目录模式下不能为单个任务改写根目录')
        cfg.update(cfg_dict)
        if 'download_ori' in cfg_dict and 'download_quality' not in cfg_dict:
            cfg['download_quality']='prefer-original' if cfg['download_ori'] else 'standard'
        t = Task(url, cfg, self.logger)
        t.logger=self.logger.bind_task(t)
        t._verification_runtime=self._verification_runtime
        if t.guid in self._all_tasks:
            if self._all_tasks[t.guid].state in (TASK_STATE_FINISHED, TASK_STATE_FAILED):
                self.logger.debug(i18n.TASK_PUT_INTO_WAIT % t.guid)
                self._all_tasks[t.guid].state = TASK_STATE_WAITING
                self._all_tasks[t.guid].cleanup()
            return 0, t.guid
        self._all_tasks[t.guid] = t
        if not re.match(r"^%s/[^/]+/\d+/[^/]+/*#*$" % RESTR_SITE, url):
            t.set_fail(ERR_URL_NOT_RECOGNIZED)
        elif self._route_task(t):
            return 0, t.guid
        elif not self.has_login and re.match(r"^https*://exhentai\.org", url):
            t.set_fail(ERR_CANT_DOWNLOAD_EXH)
        else:
            if cfg['download_ori'] and not self.has_login:
                self.logger.warning(i18n.XEH_DOWNLOAD_ORI_NEED_LOGIN)
            self.tasks.put(t.guid)
            return 0, t.guid
        t.log_error()
        return t.failcode, None

    def del_task(self, guid):
        if guid not in self._all_tasks:
            return ERR_TASK_NOT_FOUND, None
        if TASK_STATE_PAUSED< self._all_tasks[guid].state < TASK_STATE_FINISHED:
            return ERR_DELETE_RUNNING_TASK, None
        self._all_tasks[guid].cleanup(before_delete=True)
        del self._all_tasks[guid]
        return ERR_NO_ERROR, ""

    def pause_task(self, guid):
        if guid not in self._all_tasks:
            return ERR_TASK_NOT_FOUND, None
        t = self._all_tasks[guid]
        if t.state in (TASK_STATE_PAUSED, TASK_STATE_FINISHED, TASK_STATE_FAILED):
            return ERR_TASK_CANNOT_PAUSE, None
        if t._monitor:
            t._monitor._exit = lambda x: True
        t.state = TASK_STATE_PAUSED
        return ERR_NO_ERROR, ""

    def resume_task(self, guid):
        if guid not in self._all_tasks:
            return ERR_TASK_NOT_FOUND, None
        t = self._all_tasks[guid]
        if TASK_STATE_PAUSED< t.state < TASK_STATE_FINISHED:
            return ERR_TASK_CANNOT_RESUME, None
        if getattr(t, 'skipped', False):
            return ERR_TASK_CANNOT_RESUME, None
        if hasattr(t, '_verifier'):
            t._verifier.close()
            del t._verifier
        if t.state in (TASK_STATE_PAUSED, TASK_STATE_FAILED):
            t.reset_pending_images()
            if getattr(t,'_library',None):
                for key in ('_pending_status','_verified_path','_gallery_index'):
                    if hasattr(t,key):delattr(t,key)
                t.config['dir'] = self.cfg['dir']
        t.state = max(t.state, TASK_STATE_WAITING)

        self.tasks.put(guid)
        return ERR_NO_ERROR, ""

    def _do_task(self, task_guid):
        task = self._all_tasks[task_guid]
        task._verification_runtime=self._verification_runtime
        if getattr(task, 'skipped', False):return
        if getattr(task, '_library', None):
            task._library.bind(task)
        task._site_gate=self.site_gate
        from .quality import active, Pipeline
        if active(task.config):
            task._quality = Pipeline(self, task, task.logger)
        if task.state == TASK_STATE_WAITING:
            task.state = TASK_STATE_GET_META
        req = self._get_httpreq(util.get_proxy_policy(task.config))
        req.logger=task.logger
        from .local_adoption import resolve_web_names
        task._local_mapping_resolver=lambda folder,pages,unknown:resolve_web_names(task,req,folder,pages,unknown)
        def metadata_filter(response,suc,fail):
            if response.status_code==200:task._local_gallery_html=response.text
            return filters.flt_metadata(response,suc,fail)
        if not task.page_q:
            task.page_q = Queue() # per image page queue
        if not task.img_q:
            task.img_q = Queue() # (image url, savepath) queue
        monitor_started = False
        while self._exit < XEH_STATE_FULL_EXIT:
            # wait for threads from former task to stop
            if self._all_threads[task.state]:
                self.logger.verbose("wait %d threads in state %s" % (
                    len(self._all_threads[task.state]), task.state))
                for t in self._all_threads[task.state]:
                    t.join()
                self._all_threads[task.state] = []
                if task.state == TASK_STATE_SCAN_IMG and task.config.get('verify_images', True):
                    # Previous queued task may have filled this gallery while we waited.
                    task.scan_downloaded()
                    if task.state == TASK_STATE_FINISHED:
                        if task.config['make_archive']:
                            task.make_archive()
                        self.logger.info(i18n.TASK_FINISHED % task.guid)
                        task.cleanup()
                        break
                    pending = []
                    while not task.page_q.empty():
                        pending.append(task.page_q.get(False))
                    for page_url in pending:
                        task.put_page_queue(page_url)
                # check again before we bring up new threads
                continue
            if task.state >= TASK_STATE_SCAN_IMG and not monitor_started:
                self.logger.verbose("state %d >= %d, bring up montior" % (task.state, TASK_STATE_SCAN_IMG))
                # bring up the monitor here, ahead of workers
                mon = Monitor(req, self.proxy, task.logger, task, ignored_errors=task.config['ignored_errors'],
                    exit_check=lambda unused:self._exit >= XEH_STATE_FULL_EXIT)
                _ = ['down-%d' % (i + 1) for i in range(task.config['download_thread_cnt'])]
                if task.state >= TASK_STATE_SCAN_IMG:
                    _ += ['scan-%d' % (i + 1) for i in range(task.config['scan_thread_cnt'])]
                mon.set_vote_ns(_)
                self._monitor = mon
                task._monitor = mon
                mon.start()
                # put in the lowest state
                self._all_threads[TASK_STATE_SCAN_IMG].append(mon)
                monitor_started = True

            if task.state == TASK_STATE_GET_META: # grab meta data
                task._unavailable_local = None
                try:
                    prepared=getattr(task,'_prepared_metadata',None)
                    failure=getattr(task,'_prepared_failure',None)
                    if prepared:
                        task.url,meta=prepared
                        task.update_meta(meta)
                        del task._prepared_metadata
                        r=None
                    elif failure:
                        task.url,code=failure
                        task.set_fail(code)
                        del task._prepared_failure
                        r=None
                    else:
                        r = req.request("GET", task.url,
                            metadata_filter,
                            lambda x:task.update_meta(x),
                            lambda x:task.set_fail(x))
                except proxy.PoolException as ex:
                    task.state = TASK_STATE_FAILED
                    task.failcode = ERR_CONNECTION_ERROR
                    task.log_error('Proxy unavailable; task stopped safely for resume: %s' % str(ex))
                    break
                except (InterruptedError,SiteStopped,PageError):
                    raise
                except Exception as ex:
                    report_internal(task,ex)
                    task.state = TASK_STATE_FAILED
                    break
                if task.failcode in (ERR_ONLY_VISIBLE_EXH, ERR_GALLERY_REMOVED, ERR_GALLERY_UNAVAILABLE) and self.has_login and \
                        task.migrate_exhentai():
                    self.logger.info('%s | URL: %s',i18n.TASK_MIGRATE_EXH % task_guid,task.url)
                    self.tasks.put(task_guid)
                    break
                elif task.failcode in (ERR_GALLERY_REMOVED, ERR_GALLERY_UNAVAILABLE):
                    from .unavailable import handle
                    task._checking_unavailable = True
                    try:
                        if self._exit >= XEH_STATE_FULL_EXIT:
                            raise InterruptedError('local verification cancelled')
                        handle(task)
                    finally:
                        task._checking_unavailable = False
                elif task.failcode == ERR_IP_BANNED:
                    task.log_error(i18n.c(ERR_IP_BANNED) % r)
                    task.state = TASK_STATE_FAILED
                    break

            elif task.state == TASK_STATE_SCAN_PAGE:
                # else:
                # scan by our own, should not be here currently
                # start backup thread
                task.scan_downloaded()
                if getattr(task,'_batch_repair',None):
                    self.tasks.put(task_guid)
                    return
                if task.state == TASK_STATE_FINISHED:
                    if task.config['make_archive']:
                        task.make_archive()
                    self.logger.info(i18n.TASK_FINISHED % task.guid)
                    task.cleanup()
                    break
                if not task.meta['use_multipage_viewer']:
                    for x in range(0,
                        int(math.ceil(1.0 * task.meta['total'] / int(task.meta['thumbnail_cnt'])))):
                        r = req.request("GET",
                            "%s/?p=%d" % (task.url, x),
                            filters.flt_pageurl,
                            lambda x: task.put_page_queue(x),
                            lambda x: task.set_fail(x))
                        if task.failcode:
                            break
                elif task.meta['finished'] < task.meta['total']:
                    # use multipage viewer
                    r = req.request("GET",
                        task.mpv_url(),
                        filters.flt_pageurl_mpv,
                        lambda x: task.put_page_queue(x),
                        lambda x: task.set_fail(x))
            elif task.state == TASK_STATE_SCAN_IMG:
                task.log_stage('download','3/4 补齐缺失图片')
                # print here so that see it after we can join former threads
                getattr(task.logger,'detail',task.logger.info)(i18n.TASK_TITLE % (
                    task_guid, task.meta['title']))
                self.logger.info(i18n.TASK_WILL_DOWNLOAD_CNT % (
                    task_guid, task.meta['total'] - task.meta['finished'],
                    task.meta['total']))
                # spawn thread to scan images
                for i in range(task.config['scan_thread_cnt']):
                    tid = 'scan-%d' % (i + 1)
                    _ = self._get_httpworker(tid, task.page_q,
                        filters.flt_imgurl_wrapper(task.config['download_ori'] and self.has_login),
                        lambda x, tid = tid: (task.put_img_queue(*x),
                            mon.vote(tid, 0)),
                        lambda x, tid = tid: (
                            mon.vote(tid, x[0]),
                            task.logger.warn(i18n.XEH_SCAN_FAILED % (tid, x[1], i18n.c(x[0]))),
                        ),
                        mon.wrk_keepalive,
                        util.get_proxy_policy(task.config),
                        10,
                        False,
                        None, task.logger)
                        # we don't need proxy_image in the scan thread
                        # we use default timeout in the scan thread
                    self._all_threads[TASK_STATE_SCAN_IMG].append(_)
                    _.start()
                # A scan worker may already have committed the last local
                # duplicate or reported a disk failure before downloads start.
                with task._f_lock:
                    if task.state != TASK_STATE_SCAN_IMG:
                        break
                    task.state = TASK_STATE_DOWNLOAD
                continue
            elif task.state == TASK_STATE_SCAN_ARCHIVE:
                task.state = TASK_STATE_DOWNLOAD - 1
            elif task.state == TASK_STATE_DOWNLOAD:
                def received(result, tid):
                    chunks, requested, final = result
                    link = task.image_request_url(requested, final)
                    if task.save_file(requested, final, chunks):
                        page, name = task.get_fname(task.get_imghash(link))
                        getattr(task.logger, 'debug_detail', task.logger.debug)(
                            i18n.XEH_FILE_DOWNLOADED.format(tid, page, name))
                        mon.vote(tid, 0)

                def retry(result, tid):
                    code, requested, final = result
                    link = task.image_request_url(requested, final)
                    task.logger.warning(i18n.XEH_DOWNLOAD_HAS_ERROR % (
                        tid, task.get_imgfid(link), i18n.c(code)))
                    task.put_page_queue_retry(link)
                    mon.vote(tid, code)

                # spawn thread to download all urls
                for i in range(task.config['download_thread_cnt']):
                    tid = 'down-%d' % (i + 1)
                    _ = self._get_httpworker(tid, task.img_q,
                        filters.download_file_wrapper(task.config['dir']),
                        lambda x, tid=tid: received(x, tid),
                        lambda x, tid=tid: retry(x, tid),
                        mon.wrk_keepalive,
                        util.get_proxy_policy(task.config),
                        task.config['download_timeout'],
                        True,
                        task.config['low_speed_threshold'] * 1024, task.logger
                        )
                    _.on_bytes = mon.transfer.add
                    self._all_threads[TASK_STATE_DOWNLOAD].append(_)
                    _.start()
                # spawn archiver if we need
                if task.config['make_archive']:
                    if self._all_threads[TASK_STATE_MAKE_ARCHIVE]:
                        self._all_threads[TASK_STATE_MAKE_ARCHIVE][0].join()
                        self._all_threads[TASK_STATE_MAKE_ARCHIVE] = []
                    _a = ArchiveWorker(task.logger, task,exit_check=lambda unused:self._exit >= XEH_STATE_FULL_EXIT,
                        user_cancelled=lambda:self._user_cancelled)
                    self._all_threads[TASK_STATE_MAKE_ARCHIVE].append(_a)
                    _a.start()
                # break current task loop
                break

            if task.failcode:
                task.log_error()
                # wait all threads to finish
                break
            else:
                task.state += 1

    def _pause_batch(self, reason):
        self._pause_reason = reason
        self.site_gate.reason = reason
        self.site_gate.stopped = True
        self.logger.warning('[批次暂停] %s。已提交的页面保留，重新运行原入口恢复。',reason)
        for item in self._all_tasks.values():
            if item.state in (TASK_STATE_FINISHED,TASK_STATE_FAILED):
                continue
            item._pending_status = 'paused' if hasattr(item,'_foreground_started') else 'deferred'
            item._last_error = reason
        self._term_threads()

    def _task_loop(self):
        self._dispatch_batch_repairs = True
        if self.cfg.get('background_precheck_enabled') and len(self._all_tasks)>1:
            if self.cfg.get('verify_images',True):
                from .precheck import Prechecker
                try:self._prechecker=Prechecker(self)
                except Exception as exc:
                    self.logger.warning('后台预检查无法启动，本批沿用原下载流程：%s',exc)
            else:self.logger.warning('后台预检查需要 verify_images=True；本次沿用原下载模式。')
        task_guid = None
        cnt = 0
        while not self._exit:
            if self.site_gate.stopped:
                self._pause_batch(self.site_gate.reason or '网站响应异常')
                break
            # get a new task
            if cnt == 10:
                self.save_session()
                cnt = 0
            try:
                _ = self.tasks.get(False)
                self.last_task_guid = task_guid
                task_guid = _
            except Empty:
                time.sleep(1)
                cnt += 1
                continue
            else:
                task = self._all_tasks[task_guid]
                if TASK_STATE_PAUSED < task.state < TASK_STATE_FINISHED:
                    if self.cfg.get('sequential_galleries') or self._prechecker:
                        self._join_all()
                        for threads in self._all_threads:threads.clear()
                        if self._exit>=XEH_STATE_FULL_EXIT:break
                        if not TASK_STATE_PAUSED<task.state<TASK_STATE_FINISHED:continue
                    if self._prechecker:
                        try:
                            self._prechecker.note_foreground(self._all_tasks.get(self.last_task_guid))
                        except Exception as exc:
                            if self._library:self._library.invalidate()
                            else:self._prechecker.index.built=False
                            self.logger.warning('本地目录索引更新失败，将重新识别：%s',exc)
                        if self._library or Path(task.config['dir']).resolve()==self._prechecker.index.root:
                            task._gallery_index=self._prechecker.index
                            task._background_manager=self._prechecker
                    task._last_log_phase=None
                    if self.cfg.get('batch_progress'):
                        position=list(self._all_tasks).index(task_guid)+1
                        self.logger.gallery_heading(position,len(self._all_tasks),task.url)
                    task._foreground_started=__import__('time').perf_counter()
                    repair=getattr(task,'_batch_repair',None)
                    if repair:
                        task.log_stage('download','批次末尾补救未完成页面')
                    else:
                        task.log_stage('metadata','1/4 读取画廊信息')
                    task.logger.info('%s | URL: %s',i18n.TASK_START % task_guid,task.url)
                    self.save_session()
                    cnt = 0
                    from .verification import progress_rows
                    try:
                        if self._route_task(task):
                            progress_rows([task], 'skipped' if task.skipped else 'paused', self.cfg)
                            continue
                        progress_rows([task],'running',self.cfg)
                        if repair:
                            repair.resume_batch()
                            task.state = TASK_STATE_FINISHED
                            if task.config['make_archive']:
                                task.make_archive()
                            task.cleanup()
                            continue
                        if self._prechecker:self._prechecker.take(task)
                        if task.state==TASK_STATE_PAUSED:
                            for name in ('_prepared_metadata','_prepared_failure'):
                                if hasattr(task,name):delattr(task,name)
                            task.cleanup()
                            continue
                        if self._prechecker:self._prechecker.schedule_after(task)
                        self._do_task(task_guid)
                    except LibraryChanged as exc:
                        if not self._route_task(task):
                            self._pause_batch(str(exc))
                        task.cleanup()
                    except SiteStopped as exc:
                        if not self._user_cancelled:
                            self._pause_batch(str(exc))
                        task.cleanup()
                        break
                    except PageError as exc:
                        task.state = TASK_STATE_FAILED
                        task.log_error(str(exc))
                        task.cleanup()
                    except InterruptedError as exc:
                        if task.state == TASK_STATE_PAUSED:
                            task.cleanup()
                            continue
                        if self._exit == XEH_STATE_FULL_EXIT and self._user_cancelled:
                            task.mark_cancelled()
                        else:
                            task.state = TASK_STATE_FAILED
                            diagnostic(self.cfg,'unexpected_interruption',exc)
                            task.log_error('意外 I/O 中断 (unexpected I/O interruption)，请检查存储和运行记录')
                        task.cleanup()
                    except OSError as exc:
                        diagnostic(self.cfg,'storage',exc,errno=exc.errno,winerror=getattr(exc,'winerror',None))
                        if exc.errno in (28,30,5) or getattr(exc,'winerror',None) in (53,59,64,67,112,121,1231):
                            self._pause_batch('下载存储不可用或空间不足，请检查原路径后恢复')
                        else:
                            task.state = TASK_STATE_FAILED
                            task.log_error('文件操作失败，系统错误码 %s' % (getattr(exc,'winerror',None) or exc.errno))
                        task.cleanup()
                    except Exception as exc:
                        task.state = TASK_STATE_FAILED
                        report_internal(task,exc)
                        task.cleanup()
                    finally:
                        status = getattr(task,'_pending_status',None)
                        if task.state==TASK_STATE_FAILED:
                            status='failed'
                        elif getattr(task,'_batch_repair',None):
                            status='pending'
                        if status:
                            try:
                                progress_rows([task],status,self.cfg)
                            except OSError as exc:
                                diagnostic(self.cfg,'progress_report',exc)
                                self.logger.warning('本轮报告暂时无法写入，任务状态保留在日志中')
        self._cleanup()

    def _request_soft_exit(self):
        with self._state_lock:
            if self._exit == XEH_STATE_RUNNING:
                self._exit = XEH_STATE_SOFT_EXIT

    def _term_threads(self):
        # Publish stop state and worker exits before waking verification waiters.
        with self._state_lock:
            if self._exit == XEH_STATE_CLEAN: return
            self._exit = XEH_STATE_FULL_EXIT
        if self._prechecker:self._prechecker.cancel()
        for l in self._all_threads:
            for p in l:
                p._exit = lambda x:True
        for task in list(self._all_tasks.values()):
            if task.state in (TASK_STATE_FINISHED,TASK_STATE_FAILED) and not getattr(task, '_checking_unavailable', False):
                continue
            task._verification_cancel_requested=True
            if self._user_cancelled: task._cancelled_by_user=True
            if hasattr(task, '_verifier'):
                task._verifier.request_cancel()

    def _cleanup(self):
        with self._cleanup_lock:
            if self._exit == XEH_STATE_CLEAN: return
            return self._cleanup_impl()

    def _cleanup_impl(self):
        with self._state_lock:
            if self._exit == XEH_STATE_RUNNING: self._exit = XEH_STATE_SOFT_EXIT
        self.save_session()
        self._join_all()
        if self._prechecker:self._prechecker.close()
        for task in list(self._all_tasks.values()):
            if hasattr(task, '_verifier'):
                task._verifier.close()
        if self.rpc:
            self.rpc._exit = lambda _: True
            self.rpc.join()
        self._verification_runtime.close()
        self.logger.clear_download(self.site_gate)
        try:
            self.site_gate.write_stats()
            if self.cfg.get('network_statistics_enabled') and not self.cfg.get('launcher_joined'):
                from .site_gate import log_statistics
                log_statistics(self.logger,self.site_gate.snapshot())
        except (OSError,ValueError):
            self.logger.warning('本轮网络统计保存失败')
        if self.site_gate.next:
            self.site_gate.save_batch()
        # save it again in case we miss something
        self.save_session()
        with self._state_lock:
            self.logger.info(i18n.XEH_LOOP_FINISHED)
            self.logger.cleanup()
            self._exit = XEH_STATE_CLEAN

    def _join_all(self):
        for l in self._all_threads:
            for p in l:
                p.join()

    def save_session(self):
        target=self.cfg.get("session_path") or "h.json"
        with open(target, "w") as f:
            try:
                f.write(json.dumps({
                    'tasks':{} if not self.cfg['save_tasks'] else
                        {k: v.to_dict() for k,v in self._all_tasks.items() if not getattr(v,"skipped",False)},
                    'cookies':self.cookies}))
            except Exception as ex:
                self.logger.warning(i18n.SESSION_WRITE_EXCEPTION % traceback.format_exc())
                return ERR_SAVE_SESSION_FAILED, str(ex)
        return ERR_NO_ERROR, None

    def load_session(self):
        target=self.cfg.get("session_path") or "h.json"
        if os.path.exists(target):
            with open(target) as f:
                try:
                    j = json.loads(f.read())
                except Exception as ex:
                    self.logger.warning(i18n.SESSION_LOAD_EXCEPTION % traceback.format_exc())
                    return ERR_SAVE_SESSION_FAILED, str(ex)
                else:
                    for _ in j['tasks'].values():
                        _t = Task("", {}, self.logger).from_dict(_)
                        _t.logger=self.logger.bind_task(_t)
                        from .gallery_roots import enabled
                        reroute = enabled(self.cfg) or enabled(_t.config)
                        if reroute:
                            _t.config.pop('_primary_dir', None)
                            for key in ('dir', 'finished_dir', 'pending_delete_dir'):
                                _t.config[key] = self.cfg[key]
                            if self._route_task(_t):
                                self._all_tasks[_t.guid] = _t
                                continue
                        from .config import CONFIG
                        _t.config.update({k:self.cfg[k] for group in ('quality','request_control','cleanup') for k in CONFIG[group]})
                        for key in CONFIG['network']:
                            if key != 'proxy':
                                _t.config.setdefault(key, self.cfg[key])
                        _t.config['download_ori']=self.cfg['download_ori']
                        # Older normal-image queues used short keys that cannot
                        # safely identify a specific rendition after upgrading.
                        legacy_keys = (not _t.config.get('download_ori') and
                                       any(len(key) == 10 for key in _t.reload_map))
                        if (TASK_STATE_PAUSED <= _t.state < TASK_STATE_FINISHED and
                                (reroute or _t.config.get('verify_images', True) or legacy_keys or
                                 _t.state in (TASK_STATE_PAUSED, TASK_STATE_WAITING))):
                            if _t.state != TASK_STATE_PAUSED:
                                _t.state = TASK_STATE_WAITING
                            _t.reset_pending_images()
                        elif not reroute and 'filelist' in _t.meta:
                            _t.scan_downloaded()
                                #_t.meta['has_ori'] and task.config['download_ori'])
                        # since we don't block on scan_img state, an unempty page_q
                        # indicates we should start from scan_img state,
                        if _t.state == TASK_STATE_DOWNLOAD and _t.page_q:
                            _t.state = TASK_STATE_SCAN_IMG
                        self._all_tasks[_['guid']] = _t
                        self.tasks.put(_['guid'])
                    if self._all_tasks:
                        self.logger.info(i18n.XEH_LOAD_TASKS_CNT % len(self._all_tasks))
                    self.cookies.update(j['cookies'])
                    if self.cookies:
                        self.headers.update({'Cookie':util.make_cookie(self.cookies)})
                        self.has_login = 'ipb_member_id' in self.cookies and 'ipb_pass_hash' in self.cookies
        _1xcookie = os.path.join(FILEPATH, ".ehentai.cookie")# 1.x cookie file
        if not self.has_login and os.path.exists(_1xcookie):
            with open(_1xcookie) as f:
                try:
                    cid, cpw = f.read().strip().split(",")
                    self.cookies.update({'ipb_member_id':cid, 'ipb_pass_hash':cpw})
                    self.headers.update({'Cookie':util.make_cookie(self.cookies)})
                    self.has_login = True
                    self.logger.info(i18n.XEH_LOAD_OLD_COOKIE)
                except:
                    pass

        return ERR_NO_ERROR, None

    def login_exhentai(self, name, pwd):
        if 'ipb_member_id' in self.cookies and 'ipb_pass_hash' in self.cookies:
            return
        self.logger.debug(i18n.XEH_LOGIN_EXHENTAI)
        logindata = {
            'UserName':name,
            'returntype':'8',
            'CookieDate':'1',
            'b':'d',
            'bt':'pone',
            'PassWord':pwd
        }
        req = self._get_httpreq(util.get_proxy_policy(self.cfg))
        req.request("POST", "https://forums.e-hentai.org/index.php?act=Login&CODE=01",
            filters.login_exhentai,
            lambda x:(
                setattr(self, 'cookies', x),
                setattr(self, 'has_login', True),
                self.headers.update({'Cookie':util.make_cookie(self.cookies)}),
                self.save_session(),
                self.logger.info(i18n.XEH_LOGIN_OK)),
            lambda x:(self.logger.warning(str(x)),
                self.logger.info(i18n.XEH_LOGIN_FAILED)),
            logindata)
        return ERR_NO_ERROR, self.has_login

    def set_cookie(self, cookie):
        self.cookies.update(util.parse_cookie(cookie))
        self.headers.update({'Cookie':util.make_cookie(self.cookies)})
        if 'ipb_member_id' in self.cookies and 'ipb_pass_hash' in self.cookies:
            self.has_login = True
        return ERR_NO_ERROR, None
