"""Owned, short-lived batch records. Gallery metadata never lives here."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

from .integrity import atomic_json, output_lock

FORMAT='xeHentai-run-v1'
RUN_NAME=re.compile(r'run-\d{8}T\d{12}Z-[a-f0-9]{12}$')
FILES={'SCRIPT_LOG':'launcher.log','RUN_LOG':'foreground.log','FAILED_FILE':'failed_urls.txt',
       'BATCH_RESULT_FILE':'batch_result.json','DEBUG_HTML':'debug.htm'}


def _identity(pid):
    """Creation token avoids mistaking a reused PID for the launcher owner."""
    try:
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.OpenProcess.restype=wintypes.HANDLE
            kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
            kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
            kernel.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=kernel.OpenProcess(0x1000,False,int(pid))
            if not handle:return None
            try:
                fields=[wintypes.FILETIME() for _ in range(4)]
                if not kernel.GetProcessTimes(handle,*[ctypes.byref(value) for value in fields]):return None
                return (fields[0].dwHighDateTime<<32)|fields[0].dwLowDateTime
            finally:kernel.CloseHandle(handle)
        os.kill(int(pid),0)
        proc=Path('/proc')/str(pid)/'stat'
        return proc.read_text().rsplit(')',1)[1].split()[19] if proc.exists() else str(pid)
    except (OSError,ValueError,ProcessLookupError):return None


def _alive(meta):
    token=_identity(meta.get('owner_pid',0))
    return token is not None and token==meta.get('owner_token')


def _root(options):
    return Path(options['runtime_dir']).expanduser().resolve()/'runs'


def _owned(path, root):
    if path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction()) or path.resolve().parent!=root.resolve() or not RUN_NAME.fullmatch(path.name):return False
    try:
        meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
        return isinstance(meta,dict) and meta.get('format')==FORMAT and meta.get('status') in ('running','completed','failed','cancelled','aborted','retiring','paused')
    except (OSError,ValueError):return False


def prune(options):
    root=_root(options)
    root.mkdir(parents=True,exist_ok=True)
    keep=options['log_keep_recent_runs'];warnings=[]
    with output_lock(root):
        ended=[]
        for path in root.iterdir():
            if not path.is_dir() or not _owned(path,root):continue
            meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
            try:
                with output_lock(path):
                    if meta['status']=='running':
                        if _alive(meta):continue
                        meta.update(status='aborted',ended_at=datetime.now(timezone.utc).isoformat())
                        report=path/'check_report.json'
                        if report.is_file() and not report.is_symlink():
                            try:
                                rows=json.loads(report.read_text('utf8'))
                                if isinstance(rows,list) and all(isinstance(r,dict) for r in rows):
                                    for row in rows:
                                        if row.get('status')=='running':
                                            row.update(status='interrupted',error='上次进程未正常结束，重新运行可恢复')
                                    atomic_json(report,rows)
                                    import html
                                    view=path/'check_report.html'
                                    if not view.is_symlink():
                                        view.write_text('<meta charset="utf-8"><pre>'+html.escape(
                                            json.dumps(rows,ensure_ascii=False,indent=2))+'</pre>',encoding='utf8')
                            except ValueError:
                                warnings.append('上轮中断报告无法解析，保留原件')
                        atomic_json(path/'run.json',meta)
                    _clean_work_safely(path,meta)
            except (RuntimeError,OSError):continue
            ended.append((str(meta.get("ended_at",meta.get("started_at",path.name))),path))
        for stamp,path in sorted(ended,reverse=True,key=lambda item:item[0])[keep:]:
            # Never recurse outside the explicitly configured runtime/runs directory.
            if not _owned(path,root):continue
            try:
                with output_lock(path):
                    meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
                    if meta['status']=='running' and _alive(meta):continue
                    for entry in path.rglob('*'):
                        if entry.is_symlink() or (hasattr(entry,'is_junction') and entry.is_junction()):raise ValueError('refusing reparse point in owned run')
                    meta['status']='retiring';atomic_json(path/'run.json',meta)
                if path.resolve().parent!=root.resolve():raise ValueError('run path escaped runtime directory')
                shutil.rmtree(path)
            except (OSError,RuntimeError,ValueError) as exc:warnings.append(str(exc))
    return warnings


class Run:
    def __init__(self, options, operation='download', launcher=False):
        self.options=options;self.joined=bool(options.get('run_directory'));self.handle=None
        self.root=_root(options);self.root.mkdir(parents=True,exist_ok=True)
        if self.joined:
            self.path=Path(options['run_directory']).resolve()
            if not _owned(self.path,self.root):raise ValueError('run-directory is not an owned run under configured runtime')
            self.meta=json.loads((self.path/'run.json').read_text(encoding='utf-8'))
            if self.meta['status']!='running' or not _alive(self.meta):raise ValueError('cannot join an ended/unowned launcher run')
            self.handle=output_lock(self.path);self.handle.__enter__()
        else:
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            self.path=self.root/('run-'+stamp+'-'+uuid.uuid4().hex[:12]);self.path.mkdir()
            owner=os.getppid() if launcher else os.getpid()
            from .version import identity
            self.meta=dict(build=identity(),format=FORMAT,status='running',operation=operation,launcher=launcher,
                owner_pid=owner,owner_token=_identity(owner),started_at=datetime.now(timezone.utc).isoformat())
            atomic_json(self.path/'run.json',self.meta)
            if not launcher:
                self.handle=output_lock(self.path);self.handle.__enter__()
        options['run_directory']=str(self.path)
        options['launcher_joined']=self.joined
        for key,filename in (('log_path','foreground.log'),('background_precheck_log','background_precheck.log'),('batch_result_file','batch_result.json')):
            origins=options.get('_config_origins',{})
            if not options.get(key) or origins.get(key,'project-default')=='project-default':options[key]=str(self.path/filename)
        if options.get('save_tasks'):
            options['session_path']=str(self.root.parent/'session.json')
        else:options['session_path']=str(self.path/'h.json')
        if not self.joined:
            from .legacy_records import collect, PROGRAM
            program=Path(__file__).resolve().parent.parent
            if (options.get("config_file") and Path(options["config_file"]).resolve().parent in (program, program/'User')
                    and any((program/name).is_file() for name in PROGRAM)):
                with output_lock(program):collect(program,options,program=True)
            from .configuration import grouped,redact
            atomic_json(self.path/'configuration.json',dict(config=grouped(redact(options)),sources=options.get('_config_origins',{})))
            warnings=prune(options)
            if warnings:self.meta['retention_warnings']=warnings;atomic_json(self.path/'run.json',self.meta)

    def finish(self, code=0):
        if self.joined:
            if self.handle:self.handle.__exit__(None,None,None);self.handle=None
            return
        self.meta.update(status='cancelled' if code==130 else ('paused' if code==3 else ('completed' if code==0 else 'failed')),
                         exit_code=code,ended_at=datetime.now(timezone.utc).isoformat())
        atomic_json(self.path/'run.json',self.meta)
        _clean_work_safely(self.path,self.meta)
        if self.handle:self.handle.__exit__(None,None,None);self.handle=None
        prune(self.options)


@contextmanager
def operation(options, name='download'):
    if not options.get('runtime_enabled',True):yield None;return
    run=Run(options,name)
    try:yield run
    except BaseException as exc:
        code=exc.code if isinstance(exc,SystemExit) and isinstance(exc.code,int) else (130 if isinstance(exc,(KeyboardInterrupt,InterruptedError)) else 1)
        run.finish(code);raise
    else:run.finish(0)


def report_root(root, options=None):
    target=(options or {}).get('run_directory')
    return Path(target) if target else Path((options or {}).get('_primary_dir',root))


def failed_path(root, options=None):
    opts=options or {}
    return report_root(root,opts)/('task_failed_urls.txt' if opts.get('launcher_joined') else 'failed_urls.txt')


def prepare_launcher(options, bridge):
    if not options.get("urls_file") or not options.get("cookie_file"):raise ValueError("launcher requires paths.urls_file and paths.cookie_file")
    # Full BAT needs one owned run even when native CLI compatibility layout is selected.
    options['runtime_enabled']=True  # Full launcher always groups all child processes as one run.
    run=Run(options,'download',launcher=True)
    work=run.path/'work';work.mkdir(exist_ok=True)
    from .configuration import defaults
    atomic_json(work/'effective_config.json',dict(values={key:options[key] for key in defaults()},origins=options.get('_config_origins',{}),file=options.get('config_file')))
    # Values used by the legacy full BAT flow only. Complex naming and secrets stay in Python.
    mapping={'URL_FILE':'urls_file','COOKIE_FILE':'cookie_file','OUTPUT_DIR':'dir','THREADS':'download_thread_cnt',
        'TIMEOUT':'download_timeout','ARCHIVE':'make_archive','VERIFY_LEVEL':'verify_level','VERIFY_MODE':'verify_mode',
        'VERIFY_CORES':'verify_cores','VERIFY_PREFETCH_MIB':'verify_prefetch_mib','SEQUENTIAL_GALLERIES':'sequential_galleries',
        'CONSOLE_DETAILS':'log_console_details','REPLAY_DIAGNOSTICS':'replay_diagnostics','BATCH_REUSE':'batch_reuse',
        'BACKGROUND_PRECHECK_ENABLED':'background_precheck_enabled','BACKGROUND_PRECHECK_LOOKAHEAD':'background_precheck_lookahead'}
    exported={name:str(options[key]) for name,key in mapping.items()}
    from .check_engine import settings
    exported['VERIFY_CORES']=str(settings(options)['cores'])
    from .configuration import redact
    proxies=redact(options)['proxy']
    exported['PROXY']=proxies[0] if proxies else ''
    exported['RUN_DIR']=str(run.path)
    exported['HAS_PENDING_DIR']=str(bool(options.get('pending_delete_dir')))
    exported.update({key:str(run.path/value) for key,value in FILES.items()})
    exported['NATIVE_LOG']=options['log_path']
    exported['CONFIG_LOG_MIRROR']=options.get('log_mirror') or ''
    exported['BACKGROUND_PRECHECK_LOG']=options['background_precheck_log']
    exported['BACKGROUND_PRECHECK_EFFECTIVE']=str(options['background_precheck_enabled'] and options['batch_reuse'])
    for key,value in exported.items():
        if any(char in value for char in ('"','\r','\n','\x00')):raise ValueError('launcher field contains an unsupported quote/control character: '+key)
    path=Path(bridge)
    path.write_text(''.join(key+'='+value+'\n' for key,value in exported.items()),encoding='utf-8')
    return run.path


def finish_launcher(options, directory, code):
    path=Path(directory).resolve();root=_root(options)
    if not _owned(path,root):raise ValueError('refusing to finish an unowned run')
    meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
    result=path/'batch_result.json'
    if result.exists():
        batch=json.loads(result.read_text(encoding='utf-8'))
        if batch.get('cancelled_by_user'):code=130
    from .outcomes import print_summary,reports_for_run
    from .util.logger import Logger
    summary=Logger()
    try:
        frozen,_,_=load_snapshot(path)
    except (ValueError,OSError):frozen=options
    summary.set_additional_files([str(path/'foreground.log'),str(path/'launcher.log'),frozen.get('log_path'),frozen.get('log_mirror')])
    try:
        rows=reports_for_run(path,code)
        atomic_json(path/'outcome_summary.json',dict(rows=rows,problems=[row for row in rows if row.get('status') not in ('passed','partial','skipped')]))
        stats = path/'network_summary.json'
        if frozen.get('network_statistics_enabled') and stats.is_file():
            from .site_gate import log_statistics
            try:
                log_statistics(summary,json.loads(stats.read_text('utf8')))
            except (OSError,ValueError,TypeError,AttributeError):
                summary.warning('本轮网络统计无法读取')
        print_summary(summary,rows)
    finally:summary.cleanup()
    meta.update(status='cancelled' if code==130 else ('paused' if code==3 else ('completed' if code==0 else 'failed')),exit_code=code,ended_at=datetime.now(timezone.utc).isoformat())
    atomic_json(path/'run.json',meta)
    _clean_work_safely(path,meta)
    prune(options)


def _clean_work_safely(path,meta):
    try:_remove_work(path)
    except (OSError,ValueError) as exc:
        message='运行临时目录清理未完成，将在后续轮换时重试：'+str(exc)
        warnings=meta.setdefault('cleanup_warnings',[])
        if message not in warnings:warnings.append(message)
        atomic_json(path/'run.json',meta)
        from .util.logger import Logger
        Logger().warning(message)


def _remove_work(path):
    # Only the private child of an already validated owned run. No gallery data.
    work=path/'work'
    if not work.exists():return
    if work.is_symlink() or (hasattr(work,'is_junction') and work.is_junction()):raise ValueError('refusing linked run work directory')
    for entry in work.rglob('*'):
        if entry.is_symlink() or (hasattr(entry,'is_junction') and entry.is_junction()):raise ValueError('refusing linked work entry')
    shutil.rmtree(work)


def load_snapshot(directory):
    path=Path(directory).resolve()
    if not _owned(path,path.parent):raise ValueError('run snapshot is not owned')
    payload=json.loads((path/'work'/'effective_config.json').read_text(encoding='utf-8'))
    from .configuration import defaults, validate
    values=payload['values']
    origins=payload['origins']
    # A running BAT may start its next child with newer code. Preserve all
    # frozen values (even invalid ones for validation), never reload config.py.
    if not values.get('runtime_dir'):
        raise ValueError('run snapshot runtime missing')
    if 'download_quality' not in values and values.get('download_ori') is True:
        values['download_quality']='prefer-original'
        origins['download_quality']=origins.get('download_ori','project-default')
    for key, default in defaults().items():
        if key not in values:
            values[key]=default
            origins[key]='project-default'
    validate(values)
    if _root(values)!=path.parent:raise ValueError('run snapshot runtime mismatch')
    meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
    if meta['status']!='running' or not _alive(meta):raise ValueError('run snapshot is no longer active')
    return values,origins,payload['file']


def apply_launcher_context(options, origins):
    """Only operational BAT integration; business values remain in the frozen config."""
    path=Path(options['run_directory']).resolve()
    meta=json.loads((path/'run.json').read_text(encoding='utf-8'))
    if not meta.get('launcher'):raise ValueError('run context was not prepared by the full launcher')
    options['_launcher_capture']=str(path/'foreground.log')
    options['_launcher_script_log']=str(path/'launcher.log')
    options['batch_progress']=options['batch_reuse']
    options['batch_result_file']=str(path/'batch_result.json')
    if not options['batch_reuse']:
        # The original per-URL branch must not submit the list for every child.
        options['urls_file']=None
        origins['urls_file']='launcher-mode: single URL'
        if options['background_precheck_enabled']:
            options['background_precheck_enabled']=False
            origins['background_precheck_enabled']='launcher-mode: legacy per-URL (unsupported background)'
    if options['background_precheck_enabled']:
        background=Path(options['background_precheck_log']).resolve()
        if any(background==Path(options[key]).resolve() for key in ('_launcher_capture','_launcher_script_log')):
            raise ValueError('background precheck log must differ from launcher capture/script log')
