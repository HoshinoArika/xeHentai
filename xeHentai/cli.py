#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

from __future__ import absolute_import
import os
import sys
import time
import argparse
from threading import Thread, Event
from .i18n import i18n
from .core import xeHentai
from .const import *
from .version import display
from .util import logger

from . import configuration as config_loader

def start(profile=None):
    opt=parse_opt(profile) if profile is not None else parse_opt()
    if opt.show_config:
        import json
        print(json.dumps(dict(config=config_loader.grouped(config_loader.redact(vars(opt))),sources=opt._config_origins,file=opt.config_file),ensure_ascii=False,indent=2))
        return
    if opt.prepare_launcher:
        from .run_history import prepare_launcher
        prepare_launcher(vars(opt),opt.prepare_launcher)
        return
    if opt.finish_launcher:
        from .run_history import finish_launcher
        finish_launcher(vars(opt),opt.finish_launcher,opt.run_exit_code)
        return
    preview=opt.preview_names or opt.preview_image_names or opt.replay_log or (opt.cleanup_existing and opt.dry_run)
    if preview or (opt.compact_manifests and opt.dry_run):return _start(opt)
    from .run_history import operation
    name='manifest' if opt.compact_manifests else ('cleanup' if opt.cleanup_existing else ('check' if opt.check_only else ('rename' if opt.rename_existing else 'download')))
    with operation(vars(opt),name):return _start(opt)


def _start(opt):
    if getattr(opt,'replay_log',None):
        log=logger.Logger()
        try:log.replay_diagnostics(opt.replay_log)
        except OSError as exc:
            log.error('Cannot read historical log: %s',exc)
            sys.exit(1)
        return
    if opt.compact_manifests:
        from .manifest import compact_tree
        import json
        try:rows=compact_tree(opt.dir,vars(opt),opt.dry_run,set(opt.gallery_id or []))
        except (KeyboardInterrupt,InterruptedError):sys.exit(130)
        except (OSError,ValueError,RuntimeError) as exc:
            print('Manifest maintenance stopped: '+str(exc),file=sys.stderr);sys.exit(1)
        print(json.dumps(rows,ensure_ascii=False,indent=2))
        sys.exit(0 if rows and all(row['status'] in ('passed','preview') for row in rows) else 1)
    if opt.cleanup_existing:
        from .gallery_cleanup import cleanup_existing
        from .run_history import report_root
        from .verification import write_report
        from .integrity import output_lock
        from pathlib import Path
        import json
        log=logger.Logger()
        if not Path(opt.dir).is_dir():
            log.error('下载目录不存在，未创建目录：%s',opt.dir)
            sys.exit(1)
        if not opt.dry_run:log.set_logfile(opt.log_path)
        from contextlib import nullcontext
        try:
            with (nullcontext() if opt.dry_run else output_lock(Path(opt.dir))):
                if not opt.dry_run and not opt.legacy_cleanup_audit:
                    from .legacy_records import collect
                    collect(opt.dir,vars(opt))
                rows=cleanup_existing(opt.dir,vars(opt),log,set(opt.gallery_id or []),opt.dry_run)
            if not opt.dry_run:write_report(opt.dir,rows,options=vars(opt))
            from .cleanup_log import totals
            totals(log,rows)
        except (OSError,ValueError) as exc:
            log.error('清理未完成：%s',exc)
            sys.exit(1)
        except (KeyboardInterrupt,InterruptedError):
            log.warning('清理已取消；画廊中的清理记录和校验进度保留，下次可恢复。')
            sys.exit(130)
        finally:log.cleanup()
        if not sys.stdout.isatty():print(json.dumps(rows,ensure_ascii=False,indent=2))
        sys.exit(0 if rows and all(row['status'] in ('passed','partial') for row in rows) else 1)
    if opt.preview_image_names or opt.rename_existing:
        from .image_names import preview_directory, migrate_directory
        from .integrity import output_lock
        from pathlib import Path
        import json
        if opt.preview_image_names:
            print(json.dumps(preview_directory(opt.dir, vars(opt)), ensure_ascii=False, indent=2))
            return
        log=logger.Logger()
        log.set_logfile(opt.log_path)
        log.set_console_details(opt.log_console_details)
        try:
            with output_lock(Path(opt.dir)):
                rows=migrate_directory(opt.dir,vars(opt),log)
        except (KeyboardInterrupt, InterruptedError):
            log.warning('本地重命名已取消；重新运行同一命令可恢复。')
            sys.exit(130)
        print(json.dumps(rows,ensure_ascii=False,indent=2))
        sys.exit(0 if rows and all(row['status']=='passed' for row in rows) else 1)
    if opt.preview_names:
        from .verification import preview_names
        print(__import__('json').dumps(preview_names(opt.dir, vars(opt)), ensure_ascii=False, indent=2))
        return
    if opt.check_only:
        from .verification import check_directory
        from .integrity import output_lock
        from pathlib import Path
        log=logger.Logger()
        log.set_logfile(opt.log_path)
        try:
            with output_lock(Path(opt.dir)):
                from .legacy_records import collect
                collect(opt.dir,vars(opt))
                results = check_directory(opt.dir, vars(opt), log.info)
        except KeyboardInterrupt:
            print('Verification interrupted; completed results checkpointed for resume.', flush=True)
            sys.exit(130)
        finally:log.cleanup()
        print(__import__('json').dumps(results, ensure_ascii=False, indent=2))
        sys.exit(0 if results and all(r['status'] == 'passed' for r in results) else 1)
    xeH = xeHentai(configuration=vars(opt))
    if opt.auto_update != "off":
        check_update(xeH.logger, {
            "auto_update": opt.auto_update,
            "update_beta_channel": opt.update_beta_channel,
        })
    if opt.daemon:
        if opt.interactive:
            xeH.logger.warning(i18n.XEH_OPT_IGNORING_I)
        if os.name == "posix":
            pid = os.fork()
            if pid == 0:
                sys.stdin.close()
                sys.stdout = open("/dev/null", "w")
                sys.stderr = open("/dev/null", "w")
                return main(xeH, opt)
        elif os.name == "nt":
            return xeH.logger.error(i18n.XEH_PLATFORM_NO_DAEMON % os.name)
        else:
            return xeH.logger.error(i18n.XEH_PLATFORM_NO_DAEMON % os.name)
        xeH.logger.info(i18n.XEH_DAEMON_START % pid)
    else:
        main(xeH, opt)

def check_update(l, cfg):
    from .updater.updater import check_update
    t = Thread(name="updater", target=check_update, args=(l, cfg))
    t.daemon = True
    t.start()
    return t

def main(xeH, opt):
    from .integrity import output_lock
    from pathlib import Path
    with output_lock(Path(opt.dir)):
        from .legacy_records import collect
        collect(opt.dir,vars(opt))
        return _main(xeH, opt)


def _main(xeH, opt):
    xeH.update_config(**vars(opt))
    log = xeH.logger
    log.info(i18n.XEH_STARTED % xeH.verstr)
    if opt.cookie:
        xeH.set_cookie(opt.cookie)
    if opt.username and opt.key and not xeH.has_login:
        xeH.login_exhentai(opt.username, opt.key)
    initial_dir = os.path.abspath(opt.dir)
    if opt.interactive and not opt.daemon:
        try:
            r = interactive(xeH)
            opt.__dict__.update(r)
            xeH.update_config(**r)
        except (KeyboardInterrupt, SystemExit):
            log.info(i18n.XEH_CLEANUP)
            xeH._cleanup()
            return

    if os.path.abspath(opt.dir) != initial_dir:
        from .integrity import output_lock
        from pathlib import Path
        with output_lock(Path(opt.dir)):
            return _run_tasks(xeH, opt)
    return _run_tasks(xeH, opt)


def _write_batch_result(xeH,opt,interrupted):
    target=getattr(opt,'batch_result_file',None)
    if not target:return
    from pathlib import Path
    from .integrity import atomic_json
    tasks=list(xeH._all_tasks.values())
    from .outcomes import task_rows
    outcomes=task_rows(xeH,vars(opt),interrupted)
    failed=[row['url'] for row in outcomes if row['status']=='failed']
    pending=[row['url'] for row in outcomes if row['status'] in ('paused','deferred','not-started','interrupted')]
    atomic_json(Path(target),dict(total=len(tasks),successful=len(tasks)-len(failed)-len(pending),failed=len(failed),
        paused=bool(getattr(xeH,'_pause_reason','')),pending=len(pending),pending_urls=pending,
        failed_urls=failed,interrupted=interrupted,cancelled_by_user=getattr(xeH,'_user_cancelled',False),
        pool_creations=xeH._verification_runtime.created,outcomes=outcomes))


def _write_task_outcome(xeH,opt,interrupted,show_summary=True):
    failed=[t for t in xeH._all_tasks.values() if t.state!=TASK_STATE_FINISHED]
    if opt.verify_images:
        from .verification import write_report
        from datetime import datetime,timezone
        checked_at=datetime.now(timezone.utc).isoformat()
        user_cancel=interrupted and getattr(xeH,'_user_cancelled',False)
        rows=[dict(gid=str(getattr(t,'gid','')),url=t.url,
            status='interrupted' if user_cancel and t.state!=TASK_STATE_FAILED else 'failed',checked_at=checked_at,
            title=getattr(t,'_display_title',''),input_url=getattr(t,'input_url',t.url),
            error=getattr(t,'_last_error','Task interrupted; rerun to resume' if user_cancel and t.state!=TASK_STATE_FAILED else 'Task did not finish; consult task log'),
            images_complete=bool(getattr(t,'_current_images_complete',False)),
            valid=getattr(t,'_last_verified_count',None),total=t.meta.get('total',getattr(t,'_verification',{}).get('total')),
            phase='not-started' if user_cancel and not t.meta and t.state!=TASK_STATE_FAILED else getattr(t,'_last_log_phase',None),
            quality=getattr(t,'_quality_result',None),
            errors=getattr(t,'_verification',{}).get('errors',{}),
            source_errors=getattr(t,'_verification',{}).get('source_errors',{})) for t in failed]
        from .unavailable import add_to_row
        for task,row in zip(failed,rows):
            add_to_row(task, row)
            if getattr(task,'_pending_status',None):
                row.update(status=task._pending_status,error=task._last_error)
        if rows:write_report(opt.dir,rows,merge=True,options=vars(opt))
    from .run_history import failed_path
    with failed_path(opt.dir,vars(opt)).open('w',encoding='utf-8') as stream:
        stream.write(''.join(t.url+'\n' for t in failed if not getattr(t,'_pending_status',None)
                             and (not interrupted or t.state==TASK_STATE_FAILED)))
    from .outcomes import task_rows
    from .run_history import report_root
    pending = [r['url'] for r in task_rows(xeH,vars(opt),interrupted)
               if r['status'] in ('paused','deferred','interrupted','not-started') or
               (r['status']=='warning' and (r.get('quality') or {}).get('issues'))]
    if pending or getattr(opt,'run_directory',None):
        mode = 'a' if getattr(opt,'launcher_joined',False) and not getattr(opt,'batch_reuse',True) else 'w'
        with (report_root(opt.dir,vars(opt))/'pending_urls.txt').open(mode,encoding='utf8') as stream:
            stream.writelines(url+'\n' for url in pending)
    _write_batch_result(xeH,opt,interrupted)
    if show_summary and getattr(xeH,'logger',None) is not None and not getattr(opt,'launcher_joined',False):
        from .outcomes import task_rows,print_summary
        print_summary(xeH.logger,task_rows(xeH,vars(opt),interrupted))
    return failed


def _run_tasks(xeH, opt):
    log = xeH.logger
    try:
        if getattr(opt,'manifest_auto_compact',False):
            from .manifest import automatic
            automatic(opt.dir,vars(opt),log)
        if opt.urls:
            if getattr(opt,'batch_progress',False):log.stage('批次准备：检查链接并建立任务队列')
            for u in opt.urls:
                xeH.add_task(u.strip())
            from .verification import progress_rows
            progress_rows(xeH._all_tasks.values(),'pending',vars(opt))
            if getattr(opt,'batch_progress',False):log.stage('批次执行')
            # Thread(target = lambda:(time.sleep(0.618), setattr(xeH, "_exit", XEH_STATE_SOFT_EXIT))).start()
        task_done=Event()
        def run_loop():
            try:xeH._task_loop()
            finally:task_done.set()
        task_thread = Thread(target=run_loop, name="main")
        task_thread.start()
        while xeH._exit < XEH_STATE_CLEAN:
            # if specify urls, finished this task and exit xeHentai
            if opt.urls and not [k for k, v in xeH._all_tasks.items() if TASK_STATE_WAITING <= v.state < TASK_STATE_FINISHED]:
                xeH._request_soft_exit()
            time.sleep(1)
    except KeyboardInterrupt:
        with xeH._state_lock:
            completed=xeH._exit == XEH_STATE_CLEAN
            if not completed:
                xeH._user_cancelled = True
                log.info(i18n.XEH_CLEANUP)
        if completed:
            if 'task_thread' in locals(): task_thread.join()
            failed=_write_task_outcome(xeH,opt,False,show_summary=False)
            sys.exit(1 if failed else 0)
        xeH._term_threads()
    except Exception as ex:
        from .errors import diagnostic
        frames=diagnostic(vars(opt),'batch',ex)
        log.error('批次异常 %s，请检查运行目录和诊断日志%s',type(ex).__name__,
                  '\n'+frames if getattr(opt,'console_show_traceback',False) and frames else '')
        xeH._term_threads()
    else:
        failed = _write_task_outcome(xeH,opt,False)
        sys.exit(3 if getattr(xeH,'_pause_reason','') else (1 if failed else 0))
    # Keep the output lock until the task loop and workers have actually stopped.
    # Repeated Ctrl+C must not bypass cleanup or release the directory early.
    while True:
        try:
            if 'task_thread' in locals():
                task_done.wait()
                task_thread.join()
            xeH._cleanup()
            break
        except KeyboardInterrupt:
            xeH._user_cancelled=True
            xeH._term_threads()
    cancelled = bool(getattr(xeH,'_user_cancelled',False))
    _write_task_outcome(xeH,opt,cancelled)
    sys.exit(130 if cancelled else 1)

''' -ro --redirect-norm   是否应用在线代理到已解析到的非原图，默认不启用
    -f  --force           即使超出配额也下载，默认为否
    -j  --no-jp-name      是否不使用日语命名，默认为否'''

def _parse_range(s):
    rg = []
    s = s.replace("，", ",")
    for r in s.split(','):
        r = r.strip()
        m = re.match(r'(\d+)(?:-(\d+))?$', r)
        if not m:
            raise argparse.ArgumentTypeError(logger.safestr(i18n.c(ERR_NOT_RANGE_FORMAT) % r))
        start = int(m.group(1))
        end = int(m.group(2) or start)
        if start < 1 or end < start:
            raise argparse.ArgumentTypeError('download range must start at 1 or above, with end >= start')
        rg.append((start, end))
    return sorted(rg)

class _AddToListAction(argparse.Action):
    ''' This action add a value 'add_value' to the list 'dest' '''
    def __init__(self, option_strings, dest, add_value=None, current=None, nargs=None, **kwargs):
        super(_AddToListAction, self).__init__(option_strings, dest, default=None, nargs=0, **kwargs)
        self.add_value = add_value
        # to use in formatting output
        self.current = current
    
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is None:
            setattr(namespace, self.dest, [])
        items = list(getattr(namespace, self.dest))
        items.append(self.add_value)
        setattr(namespace, self.dest, items)

def _parse_bool(value):
    if isinstance(value, bool):
        return value
    value = value.lower()
    if value in ('true', 'yes', '1'):
        return True
    if value in ('false', 'no', '0'):
        return False
    raise argparse.ArgumentTypeError('expected true/false, yes/no or 1/0')


def startup_profile():
    bootstrap=argparse.ArgumentParser(add_help=False)
    bootstrap.add_argument('--config',dest='config_file')
    bootstrap.add_argument('--prepare-launcher')
    bootstrap.add_argument('--run-directory')
    bootstrap.add_argument('--finish-launcher')
    bootstrap.add_argument('--auto-update', choices=('check','download','off'))
    bootstrap.add_argument('--update-beta-channel', type=_parse_bool)
    preliminary,_=bootstrap.parse_known_args()
    display_only=any(arg in ('-h','--help','--version','--replay-log') or arg.startswith('--replay-log=') for arg in sys.argv[1:])
    try:
        if not display_only and (preliminary.run_directory or preliminary.finish_launcher):
            from .run_history import load_snapshot
            _def,origins,selected=load_snapshot(preliminary.run_directory or preliminary.finish_launcher)
        else:
            _def,origins,selected=config_loader.load(None if display_only else preliminary.config_file,discover=not display_only,
                launcher=bool(preliminary.prepare_launcher and not display_only))
    except (ValueError,OSError,SyntaxError) as exc:bootstrap.error(str(exc))
    return preliminary,_def,origins,selected


def parse_opt(profile=None):
    preliminary,_def,origins,selected=profile or startup_profile()
    if not PY3K:
        for k in ('dir', 'log_path'):
            _def[k] = _def[k].decode('utf-8')
    parser = argparse.ArgumentParser(description = i18n.XEH_OPT_DESC, epilog = i18n.XEH_OPT_EPILOG, add_help = False)
    # the followings are handled in cli
    parser.add_argument('-u', '--username', help = i18n.XEH_OPT_u)
    parser.add_argument('-k', '--key', help = i18n.XEH_OPT_k)
    parser.add_argument('-c', '--cookie', help = i18n.XEH_OPT_c)
    parser.add_argument('-i', '--interactive', action = 'store_true', default = False,
                        help = i18n.XEH_OPT_i)
    parser.add_argument('--daemon', action = 'store_true', default = _def['daemon'],
                        help = i18n.XEH_OPT_daemon)
    # the followings are passed to xeHentai
    parser.add_argument('urls', metavar = 'url', type = str, nargs = '*',
                        help = i18n.XEH_OPT_URLS)
    parser.add_argument('-d', '--dir', default = os.path.abspath(_def['dir']),
                        help = i18n.XEH_OPT_d)
    from .quality_policy import MODES, POLICIES, LIMITS
    parser.add_argument('--download-quality', choices=MODES)
    for key in ('resampled-image-policy','reencoded-image-policy'):
        parser.add_argument('--'+key, choices=POLICIES)
    for key in LIMITS:
        parser.add_argument('--'+key.replace('_','-'), type=lambda s: None if s.lower() in ('none','unlimited') else int(s))
    parser.add_argument('--quality-request-interval', type=float)
    parser.add_argument('--quality-adaptive-rate', type=_parse_bool)
    parser.add_argument('--quality-request-min-interval', type=float)
    parser.add_argument('--quality-request-max-interval', type=float)
    parser.add_argument('--existing-image-upgrade', choices=('off','smart','force'))
    for key in ('quality-metadata-check','background-quality-check','allow-preview-fallback','keep-previous-image',
                'continue-quality-check-after-budget','request-rate-limit-enabled',
                'share-request-rate-limit','auto-resume-after-site-limit'):
        parser.add_argument('--'+key, type=_parse_bool)
    for key in ('quality-metadata-threads','quality-recheck-days','quality-check-lookahead',
                'site-limit-extra-wait-seconds','site-limit-default-wait-seconds','site-limit-max-resume-attempts'):
        parser.add_argument('--'+key, type=int)
    parser.add_argument('--original-quota-policy', choices=('pause-upgrade','stop'))
    parser.add_argument('-o', '--download-ori',
                        action = 'store_true', default = _def['download_ori'],
                        help = i18n.XEH_OPT_o)
    parser.add_argument('-j', '--jpn-title', type = _parse_bool, metavar = "BOOL", default = _def['jpn_title'],
                        dest = 'jpn_title', help = i18n.XEH_OPT_j)
    parser.add_argument('-r', '--rename-ori', type = _parse_bool, metavar = "BOOL", default = _def['rename_ori'],
                        help = i18n.XEH_OPT_r)

    parser.add_argument('-p', '--proxy', action = 'append', default = _def['proxy'],
                        help = i18n.XEH_OPT_p)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--proxy-image', action = 'store_true', default = _def['proxy_image'],
                        help = i18n.XEH_OPT_proxy_image)
    group.add_argument('--proxy-image-only', action = 'store_true', default = _def['proxy_image_only'],
                        help = i18n.XEH_OPT_proxy_image_only)
    parser.add_argument('--rpc-interface', metavar = "ADDR", default = _def['rpc_interface'],
                        help = i18n.XEH_OPT_rpc_interface)
    parser.add_argument('--rpc-port', type = int, metavar = "PORT", default = _def['rpc_port'],
                        help = i18n.XEH_OPT_rpc_port)
    parser.add_argument('--rpc-secret', metavar = "...", default = _def['rpc_secret'],
                        help = i18n.XEH_OPT_rpc_secret)
    parser.add_argument('--rpc-open-browser', type = _parse_bool, metavar = "BOOL", default = _def['rpc_open_browser'],
                        help = i18n.XEH_OPT_rpc_open_browser)
    parser.add_argument('--delete-task-files', type = _parse_bool, metavar = "BOOL", default = _def['delete_task_files'],
                        dest = 'delete_task_files', help = i18n.XEH_OPT_delete_task_files)
    parser.add_argument('-a', '--archive', type = _parse_bool, metavar = "BOOL", default = _def['make_archive'],
                        dest = 'make_archive', help = i18n.XEH_OPT_a)
    parser.add_argument('--download-range', type = _parse_range, metavar = "a-b,c-d,e", default = None,
                        dest = 'download_range', help = i18n.XEH_OPT_download_range)
    parser.add_argument('-t', '--thread', type = int, metavar = 'N',
                        default = _def['download_thread_cnt'], dest = 'download_thread_cnt',
                        help = i18n.XEH_OPT_t)
    parser.add_argument('--timeout', type = int, metavar = "N", default = _def['download_timeout'],
                        dest = 'download_timeout', help = i18n.XEH_OPT_timeout)
    parser.add_argument('--low-speed-threshold', type = int, metavar = "N", default = _def['low_speed_threshold'],
                        dest = 'low_speed_threshold', help = i18n.XEH_OPT_low_speed)
    parser.add_argument('-f', '--force', action = _AddToListAction,
                        current = ERR_QUOTA_EXCEEDED in _def['ignored_errors'],
                        add_value = ERR_QUOTA_EXCEEDED, dest='ignored_errors',
                        help = i18n.XEH_OPT_f)
    parser.add_argument('--auto-update', default = _def['auto_update'], choices = ("check", "download", "off"),
                        dest = 'auto_update', help = i18n.XEH_OPT_auto_update)
    parser.add_argument('--update-beta-channel', type = _parse_bool, metavar = "BOOL", default = _def['update_beta_channel'],
                        dest = 'update_beta_channel', help = i18n.XEH_OPT_update_beta_channel)

    parser.add_argument('-l', '--logpath', metavar = '/path/to/eh.log',
                        dest = 'log_path', default = os.path.abspath(_def['log_path']), help = i18n.XEH_OPT_l)

    parser.add_argument('-v', '--verbose', action = 'count', default = _def['log_verbose'],
                        help = i18n.XEH_OPT_v)
    parser.add_argument('-h','--help', action = 'help', help = i18n.XEH_OPT_h)
    parser.add_argument('--version', action = 'version',
                        version = '%s v%s' % (SCRIPT_NAME, display()),
                        help = i18n.XEH_OPT_version)
    parser.add_argument('--urls-file', help='Read additional URLs, one per line')
    parser.add_argument('--no-urls-file',dest='urls_file',action='store_const',const=None,help='Ignore configured URL list; use explicit URLs only')
    parser.add_argument('--cookie-file', help='Read cookie locally without putting it on command line')
    parser.add_argument('--image-name-mode', choices=('page','original','id-index-original'),default=_def.get('image_name_mode'),help='Explicit mode overrides --rename-ori; omitted preserves original behavior')
    parser.add_argument('--image-index-width',type=int,default=_def['image_index_width'])
    parser.add_argument('--check-image-names',type=_parse_bool,default=_def['check_image_names'],help='Inspect existing mapped filenames before download; default false')
    parser.add_argument('--rename-existing-images',type=_parse_bool,default=_def['rename_existing_images'],help='Migrate valid existing files when filename inspection is enabled; default true')
    offline_names=parser.add_mutually_exclusive_group()
    offline_names.add_argument('--preview-image-names',action='store_true',help='Offline filename plan from manifests; no image reads or changes')
    offline_names.add_argument('--rename-existing',action='store_true',help='Offline validate and migrate mapped images; requires --check-image-names True')
    parser.add_argument('--verify-images', type=_parse_bool, default=_def['verify_images'])
    parser.add_argument('--image-format', choices=('original', 'jpg', 'png', 'webp'), default=_def['image_format'])
    parser.add_argument('--image-quality', type=int, choices=range(1, 101), default=_def['image_quality'])
    parser.add_argument('--check-only', action='store_true', help='Offline validation; no network requests')
    parser.add_argument('--verify-mode', choices=('serial', 'parallel'), default=_def['verify_mode'])
    parser.add_argument('--verify-cores', type=int, default=_def.get('verify_cores'))
    parser.add_argument('--verify-cpu-list', default=_def.get('verify_cpu_list'), help='Logical CPU IDs, e.g. 0,2,4,6')
    parser.add_argument('--verify-level', choices=('full', 'hash', 'quick'), default=_def['verify_level'])
    parser.add_argument('--verify-io-threads',type=int,default=_def.get('verify_io_threads'))
    parser.add_argument('--verify-prefetch-mib',type=int,default=_def['verify_prefetch_mib'],
        help='In-flight compressed image RAM budget in MiB (1..4096); default 512; not total process memory')
    parser.add_argument('--verify-scheduler', choices=('adaptive','legacy'), help='shared rolling or exclusive batch verification')
    parser.add_argument('--verify-background-share-percent', type=int, help='target background share when both queues are ready (0..100)')
    parser.add_argument('--verify-workload-aware', type=_parse_bool, help='interleave expensive images and small files')
    parser.add_argument('--verify-memory-pressure-guard', type=_parse_bool, help='reduce concurrency on low available RAM')
    parser.add_argument('--show-verification-resources', type=_parse_bool, help='show shared worker activity')
    parser.add_argument('--show-animation-progress', type=_parse_bool, help='show decoded frame count')
    parser.add_argument('--unavailable-gallery-local-policy', choices=('off','check','verified-duplicates'),
                        help='local handling after confirmed gallery removal')
    parser.add_argument('--verify-pipeline',type=_parse_bool,default=_def['verify_pipeline'])
    parser.add_argument('--log-mirror',default=_def.get('log_mirror'),help='Mirror live native records to an additional file')
    parser.add_argument('--live-download-status',dest='live_download_status',type=_parse_bool,
                        help='Refresh one download status line in an interactive terminal (true/false)')
    parser.add_argument('--console-details',dest='log_console_details',type=_parse_bool,default=_def['log_console_details'])
    parser.add_argument('--adaptive-recovery-mode',choices=('immediate','gradual'))
    for key in ('background-independent-local-check','background-local-check-during-site-wait',
                'foreground-precheck-priority'):
        parser.add_argument('--'+key,type=_parse_bool)
    for key in ('background-directory-lookahead','background-manifest-lookahead','background-metadata-lookahead',
                'background-local-workers','background-metadata-workers'):
        parser.add_argument('--'+key,type=int)
    parser.add_argument('--background-precheck-enabled',type=_parse_bool,default=_def['background_precheck_enabled'])
    parser.add_argument('--background-precheck-lookahead',type=int,default=_def['background_precheck_lookahead'])
    parser.add_argument('--background-precheck-log',default=_def.get('background_precheck_log'),help='Separate background log; never foreground/mirror log')
    parser.add_argument('--sequential-galleries',type=_parse_bool,default=_def['sequential_galleries'])
    parser.add_argument('--replay-log',help='Replay historical WARN/ERROR with original timestamps and native terminal colors; no download')
    parser.add_argument('--batch-progress',action='store_true',help='Per-URL progress in a single original-entry process')
    parser.add_argument('--batch-result-file',help='Atomic batch summary for the full launcher')
    parser.add_argument('--verify-originals', type=_parse_bool, default=_def['verify_originals'])
    from .naming import DEFAULTS as naming_defaults
    parser.add_argument('--gallery-name', default=_def['gallery_name'],
                        help='Gallery folder template; default: {title}')
    parser.add_argument('--gallery-name-conflict', choices=('error','suffix-id'), default=_def['gallery_name_conflict'])
    parser.add_argument('--name-list-separator', default=_def['name_list_separator'])
    parser.add_argument('--name-max-values', type=int, default=_def['name_max_values'])
    parser.add_argument('--name-aliases-file', default=_def.get('name_aliases_file'))
    parser.add_argument('--name-truncate', type=_parse_bool, default=_def['name_truncate'])
    parser.add_argument('--name-truncate-mode', choices=('prefix','keep-id'), default=_def['name_truncate_mode'])
    parser.add_argument('--dir-name-max-utf8-bytes', type=int, default=_def['dir_name_max_utf8_bytes'])
    parser.add_argument('--smb-dir-name-max-utf8-bytes', type=lambda s: None if s.lower()=='none' else int(s),
                        default=_def['smb_dir_name_max_utf8_bytes'], help='SMB directory byte cap, or None to inherit')
    parser.add_argument('--directory-name-auto-retry', type=_parse_bool, default=_def['directory_name_auto_retry'])
    parser.add_argument('--file-name-max-utf8-bytes', type=int, default=_def['file_name_max_utf8_bytes'])
    parser.add_argument('--path-max-utf16-units', type=int, default=_def['path_max_utf16_units'])
    parser.add_argument('--preview-names', action='store_true', help='Offline naming preview of existing manifests; no image reads')
    parser.add_argument('--config',dest='config_file')
    parser.add_argument('--show-config',action='store_true',help='Print effective grouped configuration and source; no cookies/network/output writes')
    parser.add_argument('--runtime-enabled',type=_parse_bool)
    parser.add_argument('--runtime-dir')
    parser.add_argument('--keep-recent-runs',dest='log_keep_recent_runs',type=int)
    parser.add_argument('--clean-temp-after-success',dest='cleanup_temp_after_success',type=_parse_bool)
    parser.add_argument('--original-backup-policy',choices=('always','converted-only','never'))
    parser.add_argument('--compact-manifests',action='store_true',help='Offline metadata-only manifest compaction; no image reads or HTTP')
    parser.add_argument('--cleanup-superseded-images',type=_parse_bool)
    parser.add_argument('--legacy-cleanup-policy',choices=('report','duplicates','verified','complete'))
    parser.add_argument('--cleanup-log-examples',type=int)
    parser.add_argument('--legacy-cleanup-audit',metavar='CSV',
                        help='Reviewed page hashes for --cleanup-existing --gallery-id; use --dry-run first')
    parser.add_argument('--cleanup-existing',action='store_true',help='Offline full validation and manifest-owned temporary cleanup')
    parser.add_argument('--gallery-id',action='append',help='Limit offline cleanup to these gallery IDs')
    parser.add_argument('--dry-run',action='store_true',help='Preview cleanup; no gallery/image/cache writes')
    parser.add_argument('--prepare-launcher',metavar='BRIDGE',help=argparse.SUPPRESS)
    parser.add_argument('--finish-launcher',metavar='RUN_DIR',help=argparse.SUPPRESS)
    parser.add_argument('--run-directory',help=argparse.SUPPRESS)
    parser.add_argument('--run-exit-code',type=int,default=0,help=argparse.SUPPRESS)
    parser.set_defaults(**_def)
    if any(arg.split('=',1)[0] in ('-p','--proxy') for arg in sys.argv[1:]):parser.set_defaults(proxy=[])
    args = parser.parse_args()
    args.config_file=selected
    args._config_origins=origins
    args.log_verbose=args.verbose
    if isinstance(args.download_range,str):
        try:args.download_range=_parse_range(args.download_range)
        except argparse.ArgumentTypeError as exc:parser.error(str(exc))
    args.dir=os.path.abspath(args.dir)
    for action in parser._actions:
        if any(arg.split('=',1)[0] in action.option_strings for arg in sys.argv[1:]):origins[action.dest]='command-line'
    old_flag = origins.get('download_ori') == 'command-line'
    new_flag = origins.get('download_quality') == 'command-line'
    if old_flag and new_flag and args.download_quality == 'standard':
        parser.error('conflicting --download-ori and --download-quality standard')
    if old_flag and not new_flag:
        args.download_quality = 'prefer-original'
        origins['download_quality'] = 'command-line'
    args.download_ori = args.download_quality != 'standard'
    if new_flag:
        origins['download_ori'] = 'command-line'
    if args.replay_log:
        return args  # Historical display must not read Cookie/URL files or validate download settings.
    if args.legacy_cleanup_audit and (not args.cleanup_existing or not args.gallery_id):
        parser.error('--legacy-cleanup-audit requires --cleanup-existing and --gallery-id')
    if (args.dry_run or args.gallery_id) and not args.cleanup_existing and not args.compact_manifests:
        parser.error('--dry-run and --gallery-id require --cleanup-existing or --compact-manifests')
    from .check_engine import settings
    try:
        if preliminary.run_directory and not args.finish_launcher:
            from .run_history import apply_launcher_context
            apply_launcher_context(vars(args),origins)
        config_loader.validate(vars(args))
        settings(vars(args))
        from .naming import settings as naming_settings
        naming_settings(vars(args))
        from .image_names import settings as image_name_settings
        image_name_settings(vars(args))
        from .precheck import settings as precheck_settings
        precheck_settings(vars(args))
        if args.rename_existing and not args.check_image_names:
            raise ValueError("--rename-existing requires --check-image-names True")
        if sum(bool(x) for x in (args.rename_existing,args.preview_image_names,args.cleanup_existing,args.check_only,args.preview_names,args.compact_manifests))>1:
            raise ValueError("select only one offline operation")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.cookie_file and not args.cookie and not args.check_only and not args.preview_names and not args.preview_image_names and not args.rename_existing and not args.cleanup_existing and not args.compact_manifests and not args.show_config and not args.prepare_launcher and not args.finish_launcher:
        with open(args.cookie_file, encoding='utf-8-sig') as f:
            args.cookie = f.read().strip()
    if args.urls_file and not args.check_only and not args.preview_names and not args.preview_image_names and not args.rename_existing and not args.cleanup_existing and not args.compact_manifests and not args.show_config and not args.prepare_launcher and not args.finish_launcher:
        with open(args.urls_file, encoding='utf-8-sig') as f:
            args.urls.extend(line.strip() for line in f if line.strip() and not line.lstrip().startswith('#'))

    return args

def interactive(xeH):
    def _readline(x, default = ""):
        if default:
            x = x % default
        _ = input(logger.safestr(x)) if PY3K else raw_input(logger.safestr(x))
        _ = _ or default
        return _ if PY3K else _.decode(locale.getdefaultlocale()[1] or 'utf-8')

    if not xeH.has_login and _readline(i18n.PS_LOGIN) == 'y':
        uname = pwd = ""
        while not uname:
            uname = _readline(i18n.PS_USERNAME)
        while not pwd:
            pwd = _readline(i18n.PS_PASSWD)
        xeH.login_exhentai(uname, pwd)
    url = proxy = download_range = ""
    while not url:
        url = _readline(i18n.PS_URL)
    url = url.split(",")
    download_ori = _readline(i18n.PS_DOWNLOAD_ORI, 'y' if xeH.cfg['download_ori'] else 'n') == 'y'
    proxy = _readline(i18n.PS_PROXY).strip()
    proxy = [proxy] if proxy else xeH.cfg['proxy']
    __def_dir = os.path.abspath(xeH.cfg['dir'])
    # if not PY3K:
    #    __def_dir = __def_dir.decode(sys.getfilesystemencoding())
    _dir = _readline(i18n.PS_DOWNLOAD_DIR % __def_dir) or xeH.cfg['dir']
    rename_ori = _readline(i18n.PS_RENAME_ORI, 'y' if xeH.cfg['rename_ori'] else 'n') == 'y'
    make_archive = _readline(i18n.PS_MAKE_ARCHIVE, 'y' if xeH.cfg['make_archive'] else 'n') == 'y'
    jpn_title = _readline(i18n.PS_JPN_TITLE, 'y' if xeH.cfg['jpn_title'] else 'n') == 'y'
    while not download_range:
        _ = _readline(i18n.PS_DOWNLOAD_RANGE)
        if not _:
            download_range = []
            break
        try:
            download_range = _parse_range(logger.safestr(_))
        except argparse.ArgumentTypeError as ex:
            print(ex)
        else:
            break
    return {'urls': url, 'proxy': proxy, 'download_ori': download_ori, 'dir': _dir, 'rename_ori':rename_ori,
            'make_archive': make_archive, 'jpn_title': jpn_title, 'save_tasks': False,
            'download_range': download_range}
