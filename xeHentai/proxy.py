#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import re
import time
import random
from threading import RLock
from requests.exceptions import ConnectTimeout, ConnectionError, ProxyError, InvalidSchema
from requests.packages.urllib3.exceptions import ProxySchemeUnknown
from . import util
from .const import *

MAX_FAIL = 5

class PoolException(Exception):
    pass

class LowSpeedException(Exception):
    pass

def _target_read_timeout(error):
    """requests may wrap urllib3 ReadTimeoutError inside ConnectionError."""
    pending, seen = [error], set()
    while pending:
        value = pending.pop()
        if id(value) in seen: continue
        seen.add(id(value))
        if type(value).__name__ in ('ReadTimeout','ReadTimeoutError'): return True
        pending.extend(v for v in (getattr(value,'__cause__',None),getattr(value,'__context__',None),
            getattr(value,'reason',None)) if isinstance(v,BaseException))
        pending.extend(v for v in getattr(value,'args',()) if isinstance(v,BaseException))
    return False


class Pool(object):
    def __init__(self, disable_policy=None):
        self.proxies, self.errors, self.disabled = {}, {}, {}
        self._lock = RLock()
        self._default_policy = disable_policy is None
        self.disable_policy = disable_policy or (lambda success, failures: failures >= MAX_FAIL)

    def _refresh(self):
        for address, expiry in list(self.disabled.items()):
            if 0 < expiry <= time.time():
                del self.disabled[address]
                if address in self.proxies: self.proxies[address][2] = 0

    def proxied_request(self, session):
        with self._lock:
            self._refresh()
            available = [address for address in self.proxies if address not in self.disabled]
            if not available:
                raise PoolException('No proxies currently available; connection failures or site ban')
            address = available[0]
            factory = self.proxies[address][0]
        return factory(session), self.not_good(address)

    def has_available_proxies(self):
        with self._lock:
            self._refresh()
            return any(address not in self.disabled for address in self.proxies)

    def not_good(self, addr):
        def bad(weight=MAX_FAIL, expire=0):
            with self._lock:
                self.proxies[addr][2] += weight
                if self.disable_policy(*self.proxies[addr][1:]):
                    self.disabled[addr] = time.time()+expire if expire>0 else 0
        return bad

    def trace_proxy(self, addr, weight=1, check_func=None, exceptions=None):
        def decorate(func):
            def call(*args, **kwargs):
                try:
                    response = func(*args, **kwargs)
                except Exception as error:
                    relevant = isinstance(error,tuple([ConnectTimeout,ConnectionError,ProxyError]+list(exceptions or [])))
                    relevant = relevant and not _target_read_timeout(error)
                    relevant = relevant and 'BadStatusLine' not in str(error)
                    if relevant:
                        with self._lock:
                            self.proxies[addr][2] += weight
                            if self.disable_policy(*self.proxies[addr][1:]):
                                self.disabled[addr] = time.time()+30 if self._default_policy else 0
                    raise
                else:
                    accepted = not check_func or check_func(response)
                    with self._lock:
                        if accepted:
                            self.proxies[addr][1] += weight
                            if self._default_policy: self.proxies[addr][2] = 0
                        else:
                            self.proxies[addr][2] += weight
                            if self.disable_policy(*self.proxies[addr][1:]):
                                self.disabled[addr] = time.time()+30 if self._default_policy else 0
                    return response
            return call
        return decorate

    def add_proxy(self, addr):
        if re.match(r"socks[45][ah]*://([^:^/]+)(\:\d{1,5})*/*$",addr):
            handler=socks_proxy(addr,self.trace_proxy)
        elif re.match(r"https*://([^:^/]+)(\:\d{1,5})*/*$",addr):
            handler=http_proxy(addr,self.trace_proxy)
        elif re.match(r"https*://([^:^/]+)(\:\d{1,5})*/.+\.php\?.*b=.+",addr):
            handler=glype_proxy(addr,self.trace_proxy)
        else: raise ValueError('%s is not an acceptable proxy address' % addr)
        with self._lock: self.proxies[addr]=[handler,0,0]

def socks_proxy(addr, trace_proxy):
    proxy_info = {
        'http':addr,
        'https':addr
    }
    def handle(session):
        @trace_proxy(addr, exceptions = [ProxySchemeUnknown, InvalidSchema])
        def f(*args, **kwargs):
            kwargs.update({'proxies': proxy_info})
            return session.request(*args, **kwargs)
        return f
    return handle

def http_proxy(addr, trace_proxy):
    proxy_info = {
        'http':addr,
        'https':addr
    }
    def handle(session):
        @trace_proxy(addr)
        def f(*args, **kwargs):
            kwargs.update({'proxies': proxy_info})
            return session.request(*args, **kwargs)
        return f
    return handle

def glype_proxy(addr, trace_proxy):
    g_session = {"s":""}
    def handle(session, g_session = g_session):
        import urllib
        argname = re.findall(r'[&\?]([a-zA-Z\._]+)=[^\d]*', addr)[0]
        bval = re.findall(r'[&\?]b=(\d*)', addr)
        bval = bval[0] if bval else '4'
        server, inst_loc, script = re.findall(r'(https*://[^/]+)/(.*?)([^/]+\.php)', addr)[0]
        urlre = re.compile('/%s%s\\?u=([^&"\']+)&[^"\']+' % (inst_loc, script))
        def mkurl(url):
            return "%s/%s%s?%s=%s&b=%s&f=norefer" % (
                server, inst_loc, script, argname,
                (urllib.parse if PY3K else urllib).quote_plus(url), bval)
        @trace_proxy(addr)
        def f(*args, **kwargs):
            # change url
            url = args[1]
            args = (args[0], mkurl(url),)
            kwargs['headers'] = dict(session.headers)
            # anti hotlinking
            kwargs['headers'].update({'Referer':"%s/%s%s" % (server, inst_loc, script)})
            _coo_new = dict(g_session) if g_session['s'] else {}
            if 'Cookie' in kwargs['headers']:
                site = re.findall('https*://([^/]+)/*', url)[0]
                _coo_old = util.parse_cookie(kwargs['headers']['Cookie'])
                for k in _coo_old:
                    _coo_new["c[%s][/][%s]" % (site, k)] = _coo_old[k]
                kwargs['headers']['Cookie'] = util.make_cookie(_coo_new)
            tried = 0
            while True:
                if tried == 2:
                    raise PoolException("can't bypass glype https warning")
                rt = session.request(*args, **kwargs)
                if '<input type="hidden" name="action" value="sslagree">' not in rt.text:
                    break
                rt = session.request("GET", "%s/%sincludes/process.php?action=sslagree" % (server, inst_loc),
                    allow_redirects = False, **kwargs)
                if rt.headers.get('set-cookie'):
                    _coo_new.update(util.parse_cookie(rt.headers.get('set-cookie').replace(",", ";")))
                    kwargs['headers']['Cookie'] = util.make_cookie(_coo_new)
                    if 's' in _coo_new:
                        g_session["s"] = _coo_new['s']
                        # print(g_session)
                tried += 1

            if rt.headers.get('set-cookie'):
                coo = util.parse_cookie(rt.headers.get('set-cookie').replace(",", ";"))
                for k in list(coo.keys()):
                    _ = re.findall(r'c\[[^]]+\]\[[^]]+\]\[([^]]+)\]', k)
                    if _:
                        coo[_[0]] = coo[k]
                rt.headers['set-cookie'] = util.make_cookie(coo)
            # change url back, only change on text/* mime types
            rt.url = url
            if rt.headers.get('content-type').startswith("text"):
                if PY3K:
                    rt._content = rt._content.decode('utf-8')
                _ = re.match('<div id="error">(.*?)</div>', rt.content)
                if _:
                    raise PoolException("glype returns: %s" % _[0])
                # change transformed url back
                rt._content = urlre.sub(lambda x:(urllib.parse if PY3K else urllib).unquote(x.group(1)), rt._content)
                if PY3K:
                    rt._content = rt._content.encode('utf-8')
            return rt

        return f
    return handle

if __name__ == '__main__':
    import requests
    p = Pool()
    p.add_proxy("sock5://127.0.0.1:16961")
    print(p.proxied_request(requests.Session())("GET", "http://ipip.tk", headers = {}, timeout = 2).headers)
