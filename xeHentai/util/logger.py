#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import sys
import datetime
import locale
import logging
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
        self.logf = None
        self.mirrorf = None
        self._write_lock = RLock()
        self.__write = __write = lambda x: sys.stdout.write(safestr(x))
        self.isatty = getattr(sys.stdout, 'isatty', lambda: False)()
        self.__set_error_color = lambda: None
        self.__set_warning_color = lambda: None
        self.__set_debug_color = lambda: None
        self.__set_verbose_color = lambda: None
        self.__reset_color = lambda: None
        if self.isatty:
            if os.name == 'nt':
                self._nt_color_lock = RLock()
                import ctypes
                SetConsoleTextAttribute = ctypes.windll.kernel32.SetConsoleTextAttribute
                GetStdHandle = ctypes.windll.kernel32.GetStdHandle
                self.__set_error_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x0C))
                self.__set_warning_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x06))
                self.__set_debug_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x02))
                self.__set_verbose_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x08))
                self.__set_bright_color = lambda: (self._nt_color_lock.acquire(), SetConsoleTextAttribute(GetStdHandle(-11), 0x0F))
                self.__reset_color = lambda: (SetConsoleTextAttribute(GetStdHandle(-11), 0x07), self._nt_color_lock.release())
            elif os.name == 'posix':
                self.__set_error_color = lambda: __write('\033[31m')
                self.__set_warning_color = lambda: __write('\033[33m')
                self.__set_debug_color = lambda: __write('\033[32m')
                self.__set_verbose_color = lambda: __write('\033[36m')
                self.__set_bright_color = lambda: __write('\033[32m')
                self.__reset_color = lambda: __write('\033[0m')


    @classmethod
    def getLogger(cls, *args, **kwargs):
        return cls(*args, **kwargs)

    def cleanup(self):
        with self._write_lock:
            if self.logf:
                handle, self.logf = self.logf, None
                handle.flush()
                handle.close()
            if self.mirrorf:
                handle,self.mirrorf=self.mirrorf,None
                handle.flush();handle.close()

    def set_logfile(self, fpath):
        with self._write_lock:
            self.cleanup()
            self.logf = open(fpath, "ab")

    def set_mirror(self,fpath):
        with self._write_lock:
            if self.mirrorf:self.mirrorf.close();self.mirrorf=None
            if fpath and (not self.logf or os.path.normcase(os.path.abspath(fpath))!=os.path.normcase(os.path.abspath(self.logf.name))):
                self.mirrorf=open(fpath,'ab')

    def set_level(self, level):
        f = ('verbose', 'debug', 'info')
        for name in f:
            setattr(self, name, getattr(type(self), name).__get__(self, type(self)))
        lv = min(max(level, 0), 3)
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
            record = '%-4s - [%s] %s' % (level,timestamp,message)
            self._write_record(record+'\n')

    def _write_record(self, text):
        # Caller holds _write_lock so an entire heading is atomic across sinks.
        text=text.replace('\r\n','\n')
        try:
            self.__write(text)
            sys.stdout.flush()
        except IOError:
            pass
        encoded=text.replace('\n',endl).encode('utf-8','replace')
        for handle in (self.logf,self.mirrorf):
            if handle:handle.write(encoded);handle.flush()

    def gallery_heading(self, index, total, url):
        # Keep the full launcher's original visual spacing in pooled batches.
        border='='*60
        text='\n\n%s\n[DOWNLOAD %d/%d]\n\n%s\n\n%s\n\n' % (
            border,index,total,url,border)
        with self._write_lock:
            self._write_record(text)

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
        self.error('%s\n%s',fmt % args if args else fmt,traceback.format_exc())

    def critical(self, fmt, *args, **kwargs):
        self._emit('CRITICAL',self.__set_error_color,fmt,*args,**kwargs)
