#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

from __future__ import absolute_import
import os
import time
import argparse
import traceback
from threading import Thread, Event
from .i18n import i18n
from .core import xeHentai
from .const import *
from .const import __version__
from .util import logger

from . import config as default_config
sys.path.insert(1, FILEPATH)
try:
    import config
except ImportError:
    config = default_config
sys.path.pop(1)

def start():
    opt = parse_opt()
    if getattr(opt,'replay_log',None):
        log=logger.Logger()
        try:log.replay_diagnostics(opt.replay_log)
        except OSError as exc:
            log.error('Cannot read historical log: %s',exc)
            sys.exit(1)
        return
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
        try:
            with output_lock(Path(opt.dir)):
                results = check_directory(opt.dir, vars(opt), lambda message: print(message, flush=True))
        except KeyboardInterrupt:
            print('Verification interrupted; completed results checkpointed for resume.', flush=True)
            sys.exit(130)
        print(__import__('json').dumps(results, ensure_ascii=False, indent=2))
        sys.exit(0 if results and all(r['status'] == 'passed' for r in results) else 1)
    xeH = xeHentai()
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
    failed=[task.url for task in tasks if task.state!=TASK_STATE_FINISHED]
    atomic_json(Path(target),dict(total=len(tasks),successful=len(tasks)-len(failed),failed=len(failed),
        failed_urls=failed,interrupted=interrupted,cancelled_by_user=getattr(xeH,'_user_cancelled',False),
        pool_creations=xeH._verification_runtime.created))


def _write_task_outcome(xeH,opt,interrupted):
    failed=[t for t in xeH._all_tasks.values() if t.state!=TASK_STATE_FINISHED]
    if opt.verify_images:
        from .verification import write_report
        from datetime import datetime,timezone
        checked_at=datetime.now(timezone.utc).isoformat()
        user_cancel=interrupted and getattr(xeH,'_user_cancelled',False)
        rows=[dict(gid=str(getattr(t,'gid','')),url=t.url,
            status='interrupted' if user_cancel and t.state!=TASK_STATE_FAILED else 'failed',checked_at=checked_at,
            error='Task interrupted; rerun to resume' if user_cancel and t.state!=TASK_STATE_FAILED else 'Task did not finish; consult task log',
            errors=getattr(t,'_verification',{}).get('errors',{}),
            source_errors=getattr(t,'_verification',{}).get('source_errors',{})) for t in failed]
        if rows:write_report(opt.dir,rows,merge=True)
    with open(os.path.join(opt.dir,'failed_urls.txt'),'w',encoding='utf-8') as stream:
        stream.write(''.join(t.url+'\n' for t in failed))
    _write_batch_result(xeH,opt,interrupted)
    return failed


def _run_tasks(xeH, opt):
    log = xeH.logger
    try:
        if opt.urls:
            if getattr(opt,'batch_progress',False):log.stage('批次准备：检查链接并建立任务队列')
            for u in opt.urls:
                xeH.add_task(u.strip())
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
            failed=_write_task_outcome(xeH,opt,False)
            sys.exit(1 if failed else 0)
        xeH._term_threads()
    except Exception as ex:
        log.error(i18n.XEH_CRITICAL_ERROR % traceback.format_exc())
        xeH._term_threads()
    else:
        failed = _write_task_outcome(xeH,opt,False)
        sys.exit(1 if failed else 0)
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
    _write_task_outcome(xeH,opt,True)
    # this is mandatory for ctrl+c kill
    sys.exit(130)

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


def parse_opt():
    _def = {k:v for k,v in default_config.__dict__.items() if not k.startswith("_")}
    _def.update({k:v for k,v in config.__dict__.items() if not k.startswith("_")})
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
                        version = '%s v%.3f%s' % (SCRIPT_NAME, __version__, '-dev' if DEVELOPMENT else ""),
                        help = i18n.XEH_OPT_version)
    parser.add_argument('--urls-file', help='Read additional URLs, one per line')
    parser.add_argument('--cookie-file', help='Read cookie locally without putting it on command line')
    parser.add_argument('--image-name-mode', choices=('page','original','id-index-original'),default=_def.get('image_name_mode'),help='Explicit mode overrides --rename-ori; omitted preserves original behavior')
    parser.add_argument('--image-index-width',type=int,default=_def.get('image_index_width',6))
    parser.add_argument('--check-image-names',type=_parse_bool,default=_def.get('check_image_names',False),help='Inspect existing mapped filenames before download; default false')
    parser.add_argument('--rename-existing-images',type=_parse_bool,default=_def.get('rename_existing_images',True),help='Migrate valid existing files when filename inspection is enabled; default true')
    offline_names=parser.add_mutually_exclusive_group()
    offline_names.add_argument('--preview-image-names',action='store_true',help='Offline filename plan from manifests; no image reads or changes')
    offline_names.add_argument('--rename-existing',action='store_true',help='Offline validate and migrate mapped images; requires --check-image-names True')
    parser.add_argument('--verify-images', type=_parse_bool, default=_def.get('verify_images', True))
    parser.add_argument('--image-format', choices=('original', 'jpg', 'png', 'webp'), default=_def.get('image_format', 'original'))
    parser.add_argument('--image-quality', type=int, choices=range(1, 101), default=_def.get('image_quality', 95))
    parser.add_argument('--check-only', action='store_true', help='Offline validation; no network requests')
    parser.add_argument('--verify-mode', choices=('serial', 'parallel'), default=_def.get('verify_mode', 'serial'))
    parser.add_argument('--verify-cores', type=int, default=_def.get('verify_cores'))
    parser.add_argument('--verify-cpu-list', default=_def.get('verify_cpu_list'), help='Logical CPU IDs, e.g. 0,2,4,6')
    parser.add_argument('--verify-level', choices=('full', 'hash', 'quick'), default=_def.get('verify_level', 'full'))
    parser.add_argument('--verify-io-threads',type=int,default=_def.get('verify_io_threads'))
    parser.add_argument('--verify-prefetch-mib',type=int,default=_def.get('verify_prefetch_mib',512),
        help='In-flight compressed image RAM budget in MiB (1..4096); default 512; not total process memory')
    parser.add_argument('--verify-pipeline',type=_parse_bool,default=_def.get('verify_pipeline',True))
    parser.add_argument('--log-mirror',default=_def.get('log_mirror'),help='Mirror live native records to an additional file')
    parser.add_argument('--console-details',dest='log_console_details',type=_parse_bool,default=_def.get('log_console_details',False))
    parser.add_argument('--background-precheck-enabled',type=_parse_bool,default=_def.get('background_precheck_enabled',False))
    parser.add_argument('--background-precheck-lookahead',type=int,default=_def.get('background_precheck_lookahead',3))
    parser.add_argument('--background-precheck-log',default=_def.get('background_precheck_log'),help='Separate background log; never foreground/mirror log')
    parser.add_argument('--sequential-galleries',type=_parse_bool,default=_def.get('sequential_galleries',False))
    parser.add_argument('--replay-log',help='Replay historical WARN/ERROR with original timestamps and native terminal colors; no download')
    parser.add_argument('--batch-progress',action='store_true',help='Per-URL progress in a single original-entry process')
    parser.add_argument('--batch-result-file',help='Atomic batch summary for the full launcher')
    parser.add_argument('--verify-originals', type=_parse_bool, default=_def.get('verify_originals', False))
    from .naming import DEFAULTS as naming_defaults
    parser.add_argument('--gallery-name', default=_def.get('gallery_name', naming_defaults['gallery_name']),
                        help='Gallery folder template; default: {title}')
    parser.add_argument('--gallery-name-conflict', choices=('error','suffix-id'), default=_def.get('gallery_name_conflict','error'))
    parser.add_argument('--name-list-separator', default=_def.get('name_list_separator','、'))
    parser.add_argument('--name-max-values', type=int, default=_def.get('name_max_values',0))
    parser.add_argument('--name-aliases-file', default=_def.get('name_aliases_file'))
    parser.add_argument('--name-truncate', type=_parse_bool, default=_def.get('name_truncate',False))
    parser.add_argument('--name-truncate-mode', choices=('prefix','keep-id'), default=_def.get('name_truncate_mode','prefix'))
    parser.add_argument('--dir-name-max-utf8-bytes', type=int, default=_def.get('dir_name_max_utf8_bytes',240))
    parser.add_argument('--file-name-max-utf8-bytes', type=int, default=_def.get('file_name_max_utf8_bytes',240))
    parser.add_argument('--path-max-utf16-units', type=int, default=_def.get('path_max_utf16_units',240))
    parser.add_argument('--preview-names', action='store_true', help='Offline naming preview of existing manifests; no image reads')
    args = parser.parse_args()
    if args.replay_log:
        return args  # Historical display must not read Cookie/URL files or validate download settings.
    from .check_engine import settings
    try:
        settings(vars(args))
        from .naming import settings as naming_settings
        naming_settings(vars(args))
        from .image_names import settings as image_name_settings
        image_name_settings(vars(args))
        from .precheck import settings as precheck_settings
        precheck_settings(vars(args))
        if args.rename_existing and not args.check_image_names:
            raise ValueError("--rename-existing requires --check-image-names True")
        if (args.rename_existing or args.preview_image_names) and (args.check_only or args.preview_names):
            raise ValueError("select only one offline operation")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.cookie_file and not args.cookie and not args.check_only and not args.preview_names and not args.preview_image_names and not args.rename_existing:
        with open(args.cookie_file, encoding='utf-8-sig') as f:
            args.cookie = f.read().strip()
    if args.urls_file and not args.check_only and not args.preview_names and not args.preview_image_names and not args.rename_existing:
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
