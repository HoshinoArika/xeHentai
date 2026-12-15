#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import sys
import datetime
import locale
import shutil
import unicodedata
import logging
import re
from threading import RLock
#import logging.handlers
from ..const import *

class tz_GMT8(datetime.tzinfo):
    def utcoffset(self, dt):
        return datetime.timedelta(hours = 8)
    def dst(self, dt):
        return datetime.timedelta(0)


def safestr(s):
    if (PY3K and isinstance(s, bytes)) or (not PY3K and not isinstance(s, unicode)):
        s = s.decode("utf-8")
    if PY3K:
        # python<=3.5 hack
        if sys.version_info.minor <= 5:
            return s \
                .encode(locale.getdefaultlocale()[1] or 'utf-8', 'replace') \
                .decode(locale.getdefaultlocale()[1] or 'utf-8', 'replace')
        return s
    return s.encode(locale.getdefaultlocale()[1] or 'utf-8', 'replace')
    #return _.decode('utf-8') if PY3K else _

if os.name == 'nt':
    endl = '\r\n'
else:# assume posix
    endl = '\n'

class Logger(object):
    # paste from goagent
    CRITICAL = 5
    FATAL = CRITICAL
    ERROR = 4
    WARNING = 3
    WARN = WARNING
    INFO = 2
    DEBUG = 1
    VERBOSE = 0
    def __init__(self, *args, **kwargs):
        # self.level = self.__class__.INFO
        self._level=0
        self.console_details=False
        self.live_download = True
        self._download_owner = None
        self._download_width = 0
        self.logf = None
        self.mirrorf = None
        self.additional_files = []
        self._write_lock = RLock()
        self.__write = __write = lambda x: sys.stdout.write(safestr(x))
        self.console_enabled=kwargs.get('console',True)
        self.isatty = self.console_enabled and getattr(sys.stdout, 'isatty', lambda: False)()
        self._activity_colors = {}
        # Keep the file sinks plain and the status labels meaningful without color.
        palette = {'清理预览': (11,96), '已删除': (10,92), '检查': (9,94), '补缺': (10,92), '修复': (14,93),
                   '原图升级': (13,95), '本地复用': (11,96), '等待': (14,93), '网站限制': (13,95),
                   '刷新': (11,96), '恢复': (10,92), '续传': (9,94)}
        self.__set_error_color = lambda: None
        self.__set_warning_color = lambda: None
        self.__set_debug_color = lambda: None
        self.__set_verbose_color = lambda: None
        self.__set_title_color = lambda: None
        self.__reset_color = lambda: None
        if self.isatty:
            if os.name == 'nt':
                self._nt_color_lock = RLock()
                import ctypes
                SetConsoleTextAttribute = ctypes.windll.kernel32.SetConsoleTextAttribute
                GetStdHandle = ctypes.windll.kernel32.GetStdHandle
                for name,(attr,_) in palette.items():
                    self._activity_colors[name] = lambda value=attr: (
                        self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11),value))
                self.__set_error_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x0C))
                self.__set_warning_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x06))
                self.__set_debug_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x02))
                self.__set_verbose_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x08))
                self.__set_bright_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x0F))
                self.__set_title_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x0B))
                self.__reset_color = lambda: (SetConsoleTextAttribute(GetStdHandle(-11), 0x07), self._nt_color_lock.release())
            elif os.name == 'posix':
                for name,(_,ansi) in palette.items():
                    self._activity_colors[name] = lambda value=ansi: __write('\033[%dm' % value)
                self.__set_error_color = lambda: __write('\033[31m')
                self.__set_warning_color = lambda: __write('\033[33m')
                self.__set_debug_color = lambda: __write('\033[32m')
                self.__set_verbose_color = lambda: __write('\033[36m')
                self.__set_bright_color = lambda: __write('\033[32m')
                self.__set_title_color = lambda: __write('\033[1;36m')
                self.__reset_color = lambda: __write('\033[0m')


    @classmethod
    def getLogger(cls, *args, **kwargs):
        return cls(*args, **kwargs)

    def _erase_download(self, columns=None):
        if self._download_width:
            width = self._download_width
            self._download_owner = None
            self._download_width = 0
            if columns is None:
                columns = shutil.get_terminal_size().columns
            self.__write('\r' + ' ' * min(width, max(0, columns - 1)) + '\r')

    def clear_download(self, owner):
        with self._write_lock:
            if self._download_owner is owner:
                try:
                    self._erase_download()
                    sys.stdout.flush()
                except (OSError, ValueError):
                    pass

    def show_download(self, owner, text, activity=None):
        """One transient line, serialized with regular console logs, never mirrored."""
        if not (self.isatty and self.console_enabled and self.live_download and self._level <= self.INFO):
            return False
        with self._write_lock:
            try:
                columns = shutil.get_terminal_size().columns
                self._erase_download(columns)
                if columns < 40:
                    sys.stdout.flush()
                    return False
                width = 0
                chars = []
                for char in text:
                    size = 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1
                    if width + size >= columns:
                        break
                    chars.append(char)
                    width += size
                color = self._activity_colors.get(activity)
                if color:
                    color()
                try:
                    self.__write('\r' + ''.join(chars))
                    sys.stdout.flush()
                finally:
                    if color:
                        self.__reset_color()
                self._download_owner = owner
                self._download_width = width
                sys.stdout.flush()
                return True
            except (OSError, ValueError):
                return False

    def cleanup(self):
        with self._write_lock:
            if self._download_owner is not None:
                self.clear_download(self._download_owner)
            if self.logf:
                handle, self.logf = self.logf, None
                handle.flush()
                handle.close()
            if self.mirrorf:
                handle,self.mirrorf=self.mirrorf,None
                handle.flush();handle.close()

            for handle in self.additional_files:
                handle.flush();handle.close()
            self.additional_files=[]

    def set_logfile(self, fpath):
        with self._write_lock:
            self.cleanup()
            self.logf = open(fpath, "ab")

    def set_mirror(self,fpath):
        with self._write_lock:
            if self.mirrorf:self.mirrorf.close();self.mirrorf=None
            if fpath and (not self.logf or os.path.normcase(os.path.abspath(fpath))!=os.path.normcase(os.path.abspath(self.logf.name))):
                self.mirrorf=open(fpath,'ab')

    def set_additional_files(self, paths):
        """Internal launcher capture/mirror; never replaces the user's configured sinks."""
        with self._write_lock:
            for handle in self.additional_files:handle.close()
            self.additional_files=[]
            seen={os.path.normcase(os.path.abspath(handle.name)) for handle in (self.logf,self.mirrorf) if handle}
            for path in paths:
                if not path:continue
                key=os.path.normcase(os.path.abspath(path))
                if key not in seen:
                    self.additional_files.append(open(path,'ab'));seen.add(key)

    def bind_task(self,task):
        return TaskLogger(self,task)

    def set_console_details(self,enabled):
        self.console_details=bool(enabled)

    def set_level(self, level):
        f = ('verbose', 'debug', 'info')
        for name in f:
            setattr(self, name, getattr(type(self), name).__get__(self, type(self)))
        lv = min(max(level, 0), 3)
        self._level=lv
        for p in range(lv):
            setattr(self, f[p], self.dummy)

    def log(self, level, fmt, *args, **kwargs):
        # One timestamp and one critical section for both sinks and every level.
        with self._write_lock:
            try:
                message = str(fmt) % args if args else str(fmt)
            except (ValueError, TypeError):
                message = str(fmt) + (' ' + ' '.join(map(str,args)) if args else '')
            timestamp = datetime.datetime.now(tz_GMT8()).strftime('%Y-%m-%d %H:%M:%S')
            scope=kwargs.get('_scope')
            prefix=('[%s] '%scope) if scope else ''
            record = '%-4s - [%s] %s%s' % (level,timestamp,prefix,message)
            console_message=kwargs.get('_console_message')
            console_text=None if console_message is None else '%-4s - [%s] %s%s\n' % (level,timestamp,prefix,console_message)
            self._write_record(record+'\n',console=kwargs.get('_console',True),console_text=console_text)

    def _write_record(self, text, console=True, console_text=None):
        # Caller holds _write_lock so an entire heading is atomic across sinks.
        text=text.replace('\r\n','\n')
        if console and self.console_enabled:
            try:
                self._erase_download()
                self.__write(text if console_text is None else console_text)
                sys.stdout.flush()
            except IOError:
                pass
        encoded=text.replace('\n',endl).encode('utf-8','replace')
        seen=set()
        for handle in (self.logf,self.mirrorf,*self.additional_files):
            if not handle:continue
            key=os.path.normcase(os.path.abspath(handle.name))
            if key in seen:continue
            seen.add(key);handle.write(encoded);handle.flush()

    def gallery_title(self,title,gid='',category='',language='',total=0,url='',**kwargs):
        if self._level>self.INFO:return
        title=re.sub(r'[\x00-\x1f\x7f]',' ',str(title))
        with self._write_lock:
            self._write_record('\n'+'='*60+'\n')
            self._emit('INFO',self.__set_title_color,'作品：%s',title,**kwargs)
            self.info('分类：%s；语言：%s；页数：%s；GID：%s',category or '未提供',language or '未提供',total,gid,**kwargs)
            self.info('URL：%s',url,**kwargs)
            self._write_record('='*60+'\n\n')

    def gallery_heading(self, index, total, url):
        # Keep the full launcher's original visual spacing in pooled batches.
        border='='*60
        text='\n\n%s\n[DOWNLOAD %d/%d]\n\n%s\n\n%s\n\n' % (
            border,index,total,url,border)
        with self._write_lock:
            self._write_record(text)

    def activity(self, kind, fmt, *args, **kwargs):
        if self._level > self.INFO:
            return
        color = self._activity_colors.get(kind) if kwargs.get('_console',True) else None
        if color:
            self._emit('INFO',color,fmt,*args,**kwargs)
        else:
            self.info(fmt,*args,**kwargs)

    def detail(self,fmt,*args,**kwargs):
        if self._level>self.INFO:return
        kwargs['_console']=self.console_details
        self.log('INFO',fmt,*args,**kwargs)

    def debug_detail(self,fmt,*args,**kwargs):
        if self._level>self.DEBUG:return
        kwargs['_console']=self.console_details
        if self.console_details:self._emit('DEBG',self.__set_debug_color,fmt,*args,**kwargs)
        else:self.log('DEBG',fmt,*args,**kwargs)

    def compact_warning(self,fmt,*args,console_message=None,**kwargs):
        if not self.console_details and console_message is not None:
            kwargs['_console_message']=console_message
        self.warning(fmt,*args,**kwargs)

    def stage(self,title,**kwargs):
        if self._level>self.INFO:return
        scope=kwargs.get('_scope')
        with self._write_lock:
            self._write_record('\n--- [阶段：%s]%s ---\n' % (title,(' ['+scope+']') if scope else ''))

    def replay_diagnostics(self,path):
        # Re-render original timestamps with native colors; never create live records.
        with self._write_lock:
            self._write_record('\n===== 历史诊断回放：原始时间，非当前事件 =====\n')
            selected=None
            with open(path,encoding='utf-8-sig',errors='replace') as stream:
                for raw in stream:
                    line=raw.rstrip('\r\n')
                    match=re.match(r'^(VERB|DEBG|INFO|WARN|ERROR|CRITICAL)\s+- \[',line)
                    if match:selected=match.group(1) if match.group(1) in ('WARN','ERROR','CRITICAL') else None
                    elif line.startswith(('===','---')):selected=None
                    if not selected or not line:continue
                    color=self.__set_warning_color if selected=='WARN' else self.__set_error_color
                    color()
                    try:self._write_record('[历史] '+line+'\n')
                    finally:self.__reset_color()
            self._write_record('===== 历史诊断回放结束 =====\n')

    def _emit(self, level, color, fmt, *args, **kwargs):
        with self._write_lock:
            color()
            try:
                self.log(level,fmt,*args,**kwargs)
            finally:
                self.__reset_color()

    def dummy(self, *args, **kwargs):
        pass

    def debug(self, fmt, *args, **kwargs):
        self._emit('DEBG',self.__set_debug_color,fmt,*args,**kwargs)

    def info(self, fmt, *args, **kwargs):
        with self._write_lock:
            self.log('INFO',fmt,*args,**kwargs)

    def verbose(self, fmt, *args, **kwargs):
        self._emit('VERB',self.__set_verbose_color,fmt,*args,**kwargs)

    def warning(self, fmt, *args, **kwargs):
        self._emit('WARN',self.__set_warning_color,fmt,*args,**kwargs)

    def warn(self, fmt, *args, **kwargs):
        self.warning(fmt, *args, **kwargs)

    def error(self, fmt, *args, **kwargs):
        self._emit('ERROR',self.__set_error_color,fmt,*args,**kwargs)

    def exception(self, fmt, *args, **kwargs):
        import traceback
        self.error('%s\n%s',fmt % args if args else fmt,traceback.format_exc(),**kwargs)

    def critical(self, fmt, *args, **kwargs):
        self._emit('CRITICAL',self.__set_error_color,fmt,*args,**kwargs)


class TaskLogger:
    """Bind asynchronous events to a gallery without storing credentials or task state."""
    _events={'info','debug','verbose','warning','warn','error','critical','exception',
             'detail','debug_detail','compact_warning','stage','log','gallery_title','activity'}

    def __init__(self,root,task):self.root,self.task=root,task

    def __getattr__(self,name):
        method=getattr(self.root,name)
        if name not in self._events:return method
        def scoped(*args,**kwargs):
            gid=getattr(self.task,'gid',None)
            kwargs['_scope']='GID:%s'%gid if gid is not None else '任务:%s'%self.task.guid
            return method(*args,**kwargs)
        return scoped
