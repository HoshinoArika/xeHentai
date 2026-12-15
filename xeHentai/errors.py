"""Classify expected request failures without exposing headers, URLs or bodies."""
import hashlib
from html import unescape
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


class TransferFailure(PageError):
    """Safe, actionable cause. Never include an endpoint or exception message."""
    def __init__(self, category, reason):
        self.category = category
        super().__init__(reason)


def transport_kind(exc):
    if isinstance(exc, TransferFailure):
        return exc.category
    types = requests.exceptions
    if isinstance(exc, types.ProxyError):
        return 'proxy'
    if isinstance(exc, types.SSLError):
        return 'tls'
    if isinstance(exc, types.ConnectTimeout):
        return 'connect_timeout'
    if isinstance(exc, types.Timeout):
        return 'read_timeout'
    if isinstance(exc, types.ChunkedEncodingError):
        return 'stream_interrupted'
    if isinstance(exc, types.ConnectionError):
        if any(t in str(exc).lower() for t in ('getaddrinfo', 'nameresolution', 'name resolution')):
            return 'dns'
        return 'connection'
    return 'other'


def transport_error(exc):
    if isinstance(exc, TransferFailure):
        return str(exc)
    return {'proxy':'代理连接失败', 'tls':'TLS 握手或证书验证失败',
            'connect_timeout':'建立连接超时', 'read_timeout':'读取响应超时',
            'stream_interrupted':'传输中断，服务器提前关闭连接',
            'dns':'域名解析失败', 'connection':'网络连接失败'}.get(transport_kind(exc),type(exc).__name__)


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


_TIME_UNITS = {'day':86400, 'hour':3600, 'minute':60, 'second':1}
_TIME_PART = re.compile(r'([0-9]{1,8})\s*(day|hour|minute|second)s?\b')


def ip_ban_seconds(text, url=None):
    """None for other pages, zero for a ban without a usable expiry."""
    if not text or len(text) > 16384:
        return None
    # Some short HTML notices omit the usual English introduction.
    # Never treat a quoted expiry on a gallery, login or image page as a ban.
    short_notice = (len(text)<=2048 and urlsplit(url or '').hostname in
                    ('exhentai.org','e-hentai.org','g.e-hentai.org') and
                    re.search(r'<(?:html|body|br|p)\b',text,re.I) and not
                    re.search(r'<(?:a|form|img|script|textarea|table)\b|\bid\s*=|captcha|please log in|just a moment',text,re.I))
    text = re.sub(r'<(head|script|style)\b[^>]*>.*?</\1\s*>', ' ', text, flags=re.I|re.S)
    text = ' '.join(unescape(re.sub(r'<[^>]*>', ' ', text)).lower().lstrip('\ufeff').split())
    standard = re.search(r'\byour ip address has been temporarily banned\b', text)
    if not standard and not short_notice:
        return None
    expiry = re.search(r'\bthe ban expires in\b\s*:?\s*', text)
    if expiry:
        tail = text[expiry.end():]
    elif not standard:
        return None
    else:
        # Older short notices put a bare duration after the first sentence.
        tail = text.partition('.')[2].strip()
    total = 0
    for _ in range(4):
        part = _TIME_PART.match(tail)
        if not part:
            break
        total += int(part[1]) * _TIME_UNITS[part[2]]
        tail = re.sub(r'^[,\s]+(?:and\s+)?', '', tail[part.end():])
    return total if standard or (total and not tail.strip(' .!')) else None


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


def response_features(response, opts, req, repeats):
    """Use allowlisted labels only. Do not copy substrings, raw MIME values or URLs."""
    if not opts['diagnostic_response_classification']:
        return {}
    mime = response.headers.get('content-type','').split(';')[0].strip().lower()
    if mime not in ('application/json','text/plain','text/html','application/xhtml+xml','image/jpeg','image/png'):
        mime = 'other'
    features = dict(mime=mime, repeats=repeats)
    for key in ('gid','page'):
        value = getattr(req,'_'+key,None)
        if isinstance(value,(int,str)) and re.fullmatch(r'[0-9]{1,15}',str(value)):
            features[key]=value
    body = getattr(response,'_content',None)
    if not isinstance(body,bytes) or not 0 < len(body) <= opts['site_short_response_bytes']:
        return features
    text = ' '.join(unescape(re.sub(r'<[^>]*>',' ',body.decode('utf8','replace'))).lower().split())
    rules = {'ip_limit':r'your ip address has been temporarily banned|excessive page ?loads',
             'expiry':r'the ban expires in', 'login':r'log[ -]?in|sign in|captcha',
             'quota':r'image viewing limits|quota exceeded',
             'gateway':r'gateway|proxy error|upstream|cloudflare',
             'rate':r'too many requests|rate limit'}
    flags = [label for label,pattern in rules.items() if re.search(pattern,text)]
    features.update(signals=flags,seconds=ip_ban_seconds(body.decode('utf8','replace'),getattr(response,'url',None)))
    if opts['diagnostic_response_preview'] and opts['diagnostic_sanitized_response_text']:
        features['summary']=(' '.join(flags) or 'unclassified')[:opts['diagnostic_preview_max_bytes']]
    return features


def fingerprint(response, opts):
    if (not opts.get('site_response_fingerprint',True) or response is None
            or not 0 < response.content_length <= opts['site_short_response_bytes']
            or not isinstance(response._content,bytes)):
        return None
    data = re.sub(rb'\s+|\d+',b' ',response.content.strip().lower())
    return hashlib.sha256(data).hexdigest()[:16]
