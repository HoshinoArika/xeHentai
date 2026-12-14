"""Classify expected request failures without exposing headers, URLs or bodies."""
import hashlib
import json
import re
import threading
import traceback
from pathlib import Path
from urllib.parse import urlsplit

import requests

_lock = threading.Lock()


class SiteStopped(RuntimeError):
    """Stop the batch safely. A new invocation may resume it."""


class PageError(ValueError):
    """The response cannot be used by this task."""


def transport_error(exc):
    if isinstance(exc, requests.exceptions.ProxyError):
        return '代理连接失败'
    if isinstance(exc, requests.exceptions.Timeout):
        return '连接或读取超时'
    if isinstance(exc, requests.exceptions.ChunkedEncodingError):
        return '传输中断，服务器提前关闭连接'
    if isinstance(exc, requests.exceptions.ConnectionError):
        return '网络连接失败'
    return type(exc).__name__


def diagnostic(opts, event, exc=None, **details):
    """Only pass typed counters and identifiers. Never serialize exception text or locals."""
    directory = opts.get('run_directory')
    stack = []
    if exc is not None:
        details['exception'] = type(exc).__name__
        stack = ['%s:%s %s' % (Path(frame.filename).name,frame.lineno,frame.name)
                 for frame in traceback.extract_tb(exc.__traceback__)]
    if directory and opts.get('diagnostic_log_enabled',True):
        try:
            row = dict(event=event, stack=stack, **details)
            with _lock, (Path(directory)/'diagnostic.log').open('a',encoding='utf8') as out:
                out.write(json.dumps(row, ensure_ascii=False)+'\n')
        except OSError:
            pass  # Diagnostics must never mask the underlying failure.
    return '\n'.join(stack)


def report_internal(task, exc):
    frames = diagnostic(task.config,'internal',exc,gid=str(getattr(task,'gid','')))
    text = '程序异常 %s，请查看本轮诊断记录' % type(exc).__name__
    if task.config.get('console_show_traceback') and frames:
        text += '\n'+frames
    task.log_error(text)


def request_kind(url, binary):
    path = urlsplit(url).path
    if binary:
        return 'image'
    if path.startswith('/g/'):
        return 'listing' if 'p=' in urlsplit(url).query else 'gallery'
    if path.startswith('/s/'):
        return 'page'
    if path.startswith('/mpv/'):
        return 'mpv'
    return 'other'


def classify(response, kind, strict=True):
    """Return a safe category, never a piece of the page or a signed address."""
    code = response.status_code
    if code in (301,302,303,307,308) and response.headers.get('location'):
        return 'redirect'
    if code == 509 or '/509.gif' in (response.url or ''):
        return 'quota'
    if code in (408,500,502,503,504):
        return 'server'
    if code == 401:
        return 'authentication'
    if code not in (200,206,403):
        return 'resource'
    mime = response.headers.get('content-type','').lower()
    if kind == 'image' and not mime.startswith(('text/', 'application/json', 'application/xhtml')):
        return 'image' if code in (200,206) else 'resource'
    if kind == 'image' and (response.content_length > 16384 or
                            not response.content_length and response.raw is not None):
        return 'invalid'
    text = response.text or ''
    if re.search(r'please (?:log|sign) in to (?:view|continue)|<form[^>]+(?:captcha|challenge-form|login\.php)|<title>\s*just a moment',text,re.I):
        return 'authentication'
    if code == 403:
        return 'resource'
    if 'exceeded your image viewing limits' in text.lower():
        return 'quota'
    if kind == 'image':
        return 'invalid'
    if kind == 'page' and text.startswith('Invalid page'):
        return 'resource'
    if kind == 'gallery' and re.search(r'This gallery (?:has been removed or is unavailable|is pining for the fjords)',text,re.I):
        return 'removed'
    if strict:
        if kind == 'gallery' and not (re.search(r'id=["\x27]gn["\x27]',text)
                and re.search(r'Length:</td><td class="gdt2">\d+\s+page',text)
                and re.search(r'Showing \d+ - \d+ of [\d,]+ images',text)):
            return 'invalid'
        if kind == 'listing' and not re.search(r'/s/[a-f0-9]{10}/\d+-\d+|/mpv/|id=["\x27]gn["\x27]',text):
            return 'invalid'
        if kind == 'page':
            # A challenge may include a logo. Use the page parser before granting recovery.
            from . import filters
            accepted=[]
            filters.flt_imgurl_wrapper(False)(response, accepted.append, lambda code:None)
            if not accepted:
                return 'invalid'
        if kind == 'mpv' and 'imagelist' not in text:
            return 'invalid'
    return 'valid'


def fingerprint(response, opts):
    if (not opts.get('site_response_fingerprint',True) or response is None
            or not 0 < response.content_length <= opts['site_short_response_bytes']
            or not isinstance(response._content,bytes)):
        return None
    data = re.sub(rb'\s+|\d+',b' ',response.content.strip().lower())
    return hashlib.sha256(data).hexdigest()[:16]
