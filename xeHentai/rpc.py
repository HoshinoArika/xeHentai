#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import re
import time
import json
import zipfile
import traceback
from hashlib import md5
from threading import Thread
from contextlib import nullcontext
from hmac import compare_digest
from . import webui
from .const import *
from .const import __version__
from .i18n import i18n
from socketserver import ThreadingMixIn
from http.server import HTTPServer, BaseHTTPRequestHandler
from io import BytesIO as StringIO
from urllib.parse import urlparse

cmdre = re.compile("([a-z])([A-Z])")
pathre = re.compile(r"^/(?:jsonrpc/?$|img/|zip/|ui/(?:app\.js)?$)")
imgpathre = re.compile("/img/")
zippathre = re.compile("/zip/")

version_str = "xeHentai/%s" % __version__

class RPCServer(Thread):
    def __init__(self, xeH, bind_addr, secret = None, open_browser = True, logger = None, exit_check = None):
        Thread.__init__(self, name = "rpc")
        self.daemon = True
        self.xeH = xeH
        self.bind_addr = bind_addr
        self.secret = secret
        self.logger = logger
        self.server = None
        self.open_browser = open_browser
        self._exit = exit_check if exit_check else lambda x:False

    def run(self):
        try:
            self.server = ThreadedHTTPServer(self.bind_addr, lambda *x: Handler(self.xeH, self.secret, *x))
        except Exception as ex:
            self.logger.error(i18n.RPC_CANNOT_BIND % traceback.format_exc())
        else:
            port = self.server.server_port
            host = self.bind_addr[0]
            self.logger.info(i18n.RPC_STARTED % (host, port))
            url = "http://%s:%s/ui/" % ('127.0.0.1' if host in ('0.0.0.0','') else host, port)
            if self.open_browser:
                import webbrowser
                webbrowser.open(url)
            else:
                self.logger.info(i18n.RPC_WEBUI_PATH % url)
            # Periodically check for cancellation without sending a wake-up HTTP request.
            self.server.timeout = 0.25
            with self.server:
                while not self._exit("rpc"):
                    self.server.handle_request()

def is_readable_obj(obj):
    return hasattr(obj, "read")

def hash_link(secret, url):
    _ = "%s-xehentai-%s" % (secret if secret else "", url)
    _ = _.encode('utf-8')
    return md5(_).hexdigest()[:8]

def gen_thumbnail(fh, args):
    # returns a new file handler if resized
    # and a boolean indicates there'e error
    try:
        import PIL.Image as Image
    except:
        return fh, True
    if 'w' not in args and 'h' not in args:
        return fh, False
    size = (int(args['w']) if 'w' in args else int(args['h']),
            int(args['h']) if 'h' in args else int(args['w']))
    if not is_readable_obj(fh):
        fh = StringIO(fh)
    with Image.open(fh) as img:
        img.thumbnail(size)
        ret_fh = StringIO()
        img.save(ret_fh, format=img.format)
        ret = ret_fh.getvalue()
        ret_fh.close()
        fh.close()
        return ret, False
    
def jsonrpc_resp(request, ret = None, error_code = None, error_msg = None):
    r = {
        "id":request["id"],
        "jsonrpc":"2.0",
    }
    if error_code:
        r['error'] = {
            'code':error_code,
            "message":i18n.c(error_code) if not error_msg else error_msg
        }
    else:
        r['result'] = ret
    return json.dumps(r)

def path_filter(func):
    def f(self):
        if not pathre.match(self.path.partition('?')[0]):
            self.send_response(404)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'\n')
            return
        func(self)
    return f

class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def __init__(self, xeH, secret, *args):
        self.secret = secret
        self.args = args
        self.xeH = xeHentaiRPCExtended(xeH, secret)
        BaseHTTPRequestHandler.__init__(self, *args)

    def version_string(self):
        return version_str
    
    def serve_file(self, f):
        task = getattr(getattr(self.xeH, '_monitor', None), 'task', None)
        with task._f_lock if task else nullcontext():
            f.seek(0, os.SEEK_END)
            size = f.tell()
            self.xeH.logger.verbose("GET %s 200 %d %s" % (self.path, size, self.client_address[0]))
            self.send_header("Content-Length", size)
            f.seek(0, os.SEEK_SET)
            self.end_headers()
            while True:
                buf = f.read(51200)
                if not buf:
                    break
                self.wfile.write(buf)
        return size

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Max-Age", "1728000")
        self.end_headers()
        self.wfile.write(b'\n')

    @path_filter
    def do_GET(self):
        code = 200
        rt = b''
        mime = "text/html"
        path = self.path
        if path.startswith('/ui/'):
            path = path.partition('?')[0]
        while True:
            if imgpathre.match(path):
                args = dict(q.split("=") for q in urlparse(path).query.split("&") if q)
                _ = urlparse(path).path.split("/")
                if len(_) < 5:
                    code = 400
                    break
                _, _, _hash, guid, fid = _[:5]
                right_hash = hash_link(self.secret, "%s/%s" % (guid, fid))
                if right_hash != _hash:
                    self.xeH.logger.warning("RPC: hash mismatch %s != %s" % (right_hash, _hash))
                    code = 403
                    break
                if guid not in self.xeH._all_tasks or not fid.isdecimal():
                    code = 404
                    break
                path, f, mime = self.xeH._get_image_path(guid, fid)
                if not f or not os.path.exists(os.path.join(path, f)):
                    zipf = "%s.zip" % path
                    if not path or not self.xeH._all_tasks[guid].config.get('make_archive') or not os.path.exists(zipf):
                        self.xeH.logger.warning("RPC: can't find %s" % f)
                        code = 404
                        break
                    else:
                        z = zipfile.ZipFile(zipf)
                        try:
                            rt = z.read(f)
                        except Exception as ex:
                            self.xeH.logger.warning("RPC: can't find %s in zipfile: %s" % (f, ex))
                            code = 404
                            break
                        z.close()
                else:
                    rt = open(os.path.join(path, f), 'rb')
                rt, _error = gen_thumbnail(rt, args)
                if _error:
                    self.xeH.logger.warning("RPC: PIL needed for generating thumbnail")
            elif zippathre.match(path):
                _ = urlparse(path).path.split("/")
                if len(_) < 5:
                    code = 400
                    break
                _, _, _hash, guid, fname = _[:5]
                fname = fname.split('?')[0]
                right_hash = hash_link(self.secret, "%s" % guid)
                if right_hash != _hash:
                    self.xeH.logger.warning("RPC: hash mismatch %s != %s" % (right_hash, _hash))
                    code = 403
                    break
                f = self.xeH._get_archive_path(guid)
                mime = 'application/zip'
                if not f or not os.path.exists(f):
                    self.xeH.logger.warning("RPC: can't find %s" % f)
                    code = 404
                    break
                rt = open(f, 'rb')
            elif path in ("/ui/", "/ui/app.js"):
                script = path.endswith(".js")
                mime = ("text/javascript" if script else "text/html") + "; charset=utf-8"
                rt = webui.SCRIPT if script else webui.PAGE
            else:
                # fallback to rpc request
                rt = jsonrpc_resp({"id":None}, error_code = ERR_RPC_INVALID_REQUEST).encode()
                mime = "application/json-rpc"
            break

        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        if path in ("/ui/", "/ui/app.js"):
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", mime)
        
        if is_readable_obj(rt):
            with rt:
                size = self.serve_file(rt)
        else:
            self.xeH.logger.verbose("GET %s %d %d %s" % (self.path, code, len(rt), self.client_address[0]))
            self.send_header("Content-Length", len(rt))
            self.end_headers()
            self.wfile.write(rt)
        return

    @path_filter
    def do_POST(self):
        if self.path.partition('?')[0] not in ('/jsonrpc', '/jsonrpc/'):
            self.send_error(404)
            return
        code = 200
        while True:
            try:
                body = self.rfile.read(max(0, int(self.headers.get('Content-Length', 0))))
                j = json.loads(body.decode('utf8'))
            except (ValueError, UnicodeError):
                code = 400
                rt = jsonrpc_resp({"id":None}, error_code=ERR_RPC_PARSE_ERROR)
                break
            if not isinstance(j,dict) or not isinstance(j.get('method'),str) or 'id' not in j:
                code = 400
                rt = jsonrpc_resp({"id":None}, error_code=ERR_RPC_INVALID_REQUEST)
                break
            cmd = re.findall(r"xeH\.(.+)", j['method'])
            if not cmd:
                code = 404
                rt = jsonrpc_resp({"id":j['id']}, error_code = ERR_RPC_METHOD_NOT_FOUND)
                break
            # let's make fooBar to foo_bar
            cmd_r = cmdre.sub(lambda m: "%s_%s" % (m.group(1), m.group(2).lower()), cmd[0])
            if not hasattr(self.xeH, cmd_r) or cmd_r.startswith("_"):
                code = 404
                rt = jsonrpc_resp({"id":j['id']}, error_code = ERR_RPC_METHOD_NOT_FOUND)
                break
            params = j.get('params', [[], {}])
            if (not isinstance(params, list) or len(params) != 2
                    or not isinstance(params[0], list) or not isinstance(params[1], dict)):
                code = 400
                rt = jsonrpc_resp(j, error_code=ERR_RPC_INVALID_PARAMS)
                break
            args = params[0]
            token = args.pop(0) if args and isinstance(args[0], str) and args[0].startswith('token:') else ''
            if self.secret and not compare_digest(token.encode(), ('token:'+self.secret).encode()):
                code = 403
                rt = jsonrpc_resp(j, error_code=ERR_RPC_UNAUTHORIZED)
                break
            self.xeH.logger.verbose("RPC from: %s, cmd: %s" % (self.client_address[0], cmd))
            try:
                cmd_rt = getattr(self.xeH, cmd_r)(*params[0], **params[1])
            except (ValueError, TypeError) as ex:
                self.xeH.logger.verbose("RPC exec error:\n%s" % traceback.format_exc())
                code = 500
                rt = jsonrpc_resp({"id":j['id']}, error_code = ERR_RPC_EXEC_ERROR,
                error_msg = str(ex))
                break
            if cmd_rt[0] > 0:
                rt = jsonrpc_resp({"id":j['id']}, error_code = cmd_rt[0], error_msg = cmd_rt[1])
            else:
                rt = jsonrpc_resp({"id":j['id']}, ret = cmd_rt[1])
            break
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "application/json-rpc")
        self.send_header("Content-Length", len(rt))
        self.end_headers()
        self.wfile.write(rt.encode("utf8"))
        return


    def log_message(self, format, *args):
        return

# extend xeHentai class for rpc commands
class xeHentaiRPCExtended(object):
    def __init__(self, xeH, secret):
        self.xeH = xeH
        self.secret = secret
    
    def get_info(self):
        ret = {"version": self.verstr,
            "threads_zombie": 0, "threads_running": 0,
            "queue_pending": 0, "queue_finished": 0,
            "download_speed": 0,
        }
        if hasattr(self, '_monitor'):
            ret['threads_running'] = len(self._monitor.thread_last_seen)
            ret['threads_zombie'] = len(self._monitor.thread_zombie)
            if self._monitor.task.state > TASK_STATE_PAUSED and self._monitor.task.img_q:
                ret['queue_pending'] = self._monitor.task.img_q.qsize()
                ret['queue_finished'] = self._monitor.task.meta['finished']
                ret['download_speed'] = self._monitor.download_speed
            else:
                ret['queue_pending'] = 0
                ret['queue_finished'] = 0
        return ERR_NO_ERROR, ret
    
    def task_summary(self):
        """Only expose the fields used by the bundled task list."""
        return ERR_NO_ERROR, [
            dict(guid=t.guid, gid=getattr(t,'gid',None), state=t.state,
                 title=t.meta.get('title'), total=t.meta.get('total',0),
                 finished=t.meta.get('finished',0), **({'skipped':True} if getattr(t,'skipped',False) else {}))
            for t in list(self._all_tasks.values())
        ]

    def get_config(self):
        rt = {k: v for k, v in self.cfg.items() if not k.startswith('rpc_') and k not in ('urls',)}
        return ERR_NO_ERROR, rt
    
    def update_config(self, **cfg_dict):
        cfg_dict = {k: v for k, v in cfg_dict.items() if not k.startswith('rpc_') and k not in ('urls',)}
        self.xeH.update_config(**cfg_dict)
        return self.get_config()
           
    def list_tasks(self, level = "download"):
        reverse_mode = False
        if level.startswith('!'):
            reverse_mode = True
            level = level[1:]
        level = "TASK_STATE_%s" % level.upper()
        if level not in globals():
            return ERR_TASK_LEVEL_UNDEF, None
        lv = globals()[level]
        rt = [{_k:_v for _k, _v in v.to_dict().items() if _k not in
            ('reload_map', 'duplicate_map', 'renamed_map', 'logger', 'img_q', 'page_q')}
                 for _, v in self._all_tasks.items() if 
                    (reverse_mode and v.state != lv) or (not reverse_mode and v.state == lv)]
        return ERR_NO_ERROR, rt
    
    def _get_image_path(self, guid, fid):
        mime_map = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "gif": "image/gif",
            "bmp": "image/bmp",
            "webp": "image/webp"
        }
        if guid not in self._all_tasks or getattr(self._all_tasks[guid],'skipped',False):
            return None, None, None
        t = self._all_tasks[guid]
        fid = int(fid)
        if fid in t.renamed_map:
            f = t.renamed_map[fid]
        else:
            f = t.get_fidpad(fid)

        ext = os.path.splitext(f)[1].lower()[1:]
        if ext not in mime_map:
            mime = "application/octet-stream"
        else:
            mime = mime_map[ext]
        return t.get_fpath(), f, mime
    
    def _get_archive_path(self, guid):
        if guid not in self._all_tasks or getattr(self._all_tasks[guid],'skipped',False):
            return None
        t = self._all_tasks[guid]
        st = time.time()
        pth = t.make_archive(False)
        et = time.time()
        if et - st > 0.1:
            self.logger.warning('RPC: %.2fs taken to get archive' % (et - st))
        return pth
    
    def get_image(self, guid, request_range=None):
        if guid not in self._all_tasks:
            return ERR_TASK_NOT_FOUND, None
        t = self._all_tasks[guid]
        if getattr(t,'skipped',False):return ERR_TASK_NOT_FOUND, None
        start = 1
        end = t.meta['total'] + 1
        if request_range:
            request_range = str(request_range)
            _ = request_range.split(',')
            if len(_) == 1:
                start = int(request_range)
            else:
                start = int(_[0])
            end = int(_[-1]) + 1
        rt = []
        for fid in range(start, end):
            if fid in t.renamed_map:
                f = t.renamed_map[fid]
            else:
                f = t.get_fidpad(fid)
            uri = "%s/%s" % (t.guid, fid)
            rt.append('/img/%s/%s/%s' % (hash_link(self.secret, uri), uri, f))
        return ERR_NO_ERROR, rt

    
    def __getattr__(self, k):
        # fallback attribute handler
        return getattr(self.xeH, k)

class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    """Idle browser connections must not block engine shutdown."""
    daemon_threads = True
