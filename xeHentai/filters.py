#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import re
import json
from . import util
from .const import *

SUC = 0
FAIL = 1

def login_exhentai(r, suc, fail):
    # input login response
    # add cookies if suc; log error fail
    try:
        coo = r.headers.get('set-cookie')
        cooid = re.findall('ipb_member_id=(.*?);', coo)[0]
        coopw = re.findall('ipb_pass_hash=(.*?);', coo)[0]
    except (IndexError, ) as ex:
        errmsg = re.findall('<span class="postcolor">([^<]+)</span>', r.text)
        if errmsg:
            fail(errmsg[0])
        else:
            fail("ex: %s" % ex)
        return FAIL
    else:
        suc({'ipb_member_id':cooid, 'ipb_pass_hash':coopw})
        return SUC


def flt_metadata(r, suc, fail):
    from .errors import PageError, ip_ban_seconds
    # input index response
    # add gallery meta if suc; return errorcode if fail
    # TODO: catch re exceptions
    if r.status_code == 600:
        return fail(ERR_CONNECTION_ERROR)
    if r.status_code == 404:
        return fail(ERR_GALLERY_REMOVED)
    if r.status_code == 200 and not re.search(r'id=["\x27]gn["\x27]', r.text or '') and re.search(r'This gallery has been removed or is unavailable\.', r.text or '', re.I):
        return fail(ERR_GALLERY_UNAVAILABLE)
    if re.match("This gallery is pining for the fjords", r.text):
        return fail(ERR_ONLY_VISIBLE_EXH)
    if not re.search(r'id=["\x27]gn["\x27]', r.text or ''):
        seconds = ip_ban_seconds(r.text,getattr(r,'url',None))
        if seconds is not None:
            fail(ERR_IP_BANNED)
            return '%ds' % seconds if seconds else '?'
    if r.status_code != 200:
        raise PageError('画廊页面不可用，HTTP %s，请检查访问权限' % r.status_code)
    if not re.search(r'id=["\x27]gn["\x27]', r.text):
        raise PageError('页面缺少画廊标题，请检查登录、网站提示或页面结构')
    meta = {}
    # sample_hash = re.findall('<a href="%s/./([a-f0-9]{10})/\d+\-\d+"><img' % RESTR_SITE, r.text)
    # meta['sample_hash'] = sample_hash
    # meta['resampled'] = {}
    meta['gjname'] = util.htmlescape((re.findall('="gj">(.*?)</h1>', r.text, re.S) or [''])[0])
    title = re.search(r'id=["\x27]gn["\x27][^>]*>(.*?)</h1>',r.text,re.S)
    if not title or not re.search(r'Length:</td><td class="gdt2">\d+\s+page',r.text) or not re.search(r'Showing \d+ - \d+ of [\d,]+ images',r.text):
        raise PageError('画廊结构不完整，缺少标题、页数或索引')
    meta['gnname'] = util.htmlescape(title[1])
    # don't assign title now, select gj/gn based on cfg['jpn_title']
    # meta['title'] = meta['gjname'] if meta['gjname'] else meta['gnname']
    meta['total'] = int(re.findall(r'Length:</td><td class="gdt2">(\d+)\s+page', r.text)[0])
    meta['finished'] = 0
    from .naming import parse_page_metadata
    meta.update(parse_page_metadata(r.text))

    # TODO: parse cookie to calc thumbnail_cnt (tr_2, ts_m)
    _ = re.findall(r"Showing (\d+) \- (\d+) of ([\d,]+) images", r.text)[0]
    meta['thumbnail_cnt'] = int(_[1]) - int(_[0]) + 1

    # check multi page viewer status in order to call proper flt_pageurl
    # TODO: remove <img alt="\d+" once e-hentai is updated to align with exhentai
    mpv_urls = re.findall(
            r'<a href="(%s/mpv/(\d+)/[a-f0-9]{10})/#page\d+">(?:<div|<img alt="\d+") title="Page' % RESTR_SITE,
            r.text)
    if mpv_urls:
        meta['use_multipage_viewer'] = True
    else:
        meta['use_multipage_viewer'] = False

    suc(meta)
    # _ = re.findall(
    #    '%s/[^/]+/(\d+)/[^/]+/\?p=\d*" onclick="return false"(.*?)</a>' % RESTR_SITE,
    #    r.text)
    # meta['pagecount'] = 1 if len(_) <= 1 else int(pagecount[-2])


# def flt_hathdl(r, suc, fail):
#     # input hathdl response
#     # add gallery meta if suc; return errorcode if fail
#     if r.status_code == 404:
#         fail(ERR_HATHDL_NOTFOUND)
#         return ERR_HATHDL_NOTFOUND
#     try:
#         meta = {
#             'name': util.htmlescape(re.findall('TITLE (.+)', r.text)[0]),
#             #'gid': int(re.findall('GID (.+)', r.text)[0]),
#             'total': int(re.findall('FILES (.+)', r.text)[0]),
#             'finished': 0,
#             'title': re.findall('Title:\s+(.+)', r.text)[0],
#             #'upload_time': re.findall('Upload Time:\s+(.+)', r.text)[0], # invisible
#             #'upload_by': re.findall('Uploaded By:\s+(.+)', r.text)[0], # invisible
#             #'downloaded': re.findall('Downloaded:\s+(.+)', r.text)[0], # invisible
#             'tags': re.findall('Tags:\s+(.+)', r.text)[0].split(', '),
#         }
#         listtmp = re.findall('FILELIST\n(.+)\n+\nINFORMATION', r.text, re.DOTALL)[0].split('\n')
#         meta['filelist'] = {}
#         for l in listtmp:
#             # hash(full): id, hash_10, length, width, height, format, name
#             _ = re.findall('(\d+) ([a-z0-9]+)-(\d+)-(\d+)-(\d+)-([a-z]+) (.+)', l)[0]
#             meta['filelist'][_[1][:10]] = list(_)
#     except (IndexError, ValueError) as ex:
#         fail(ERR_MALFORMED_HATHDL)
#         return ERR_MALFORMED_HATHDL
#     suc(meta)

def flt_pageurl(r, suc, fail):
    # input gallery response
    # add per image urls if suc; finish task if fail
    picpage = re.findall(
        r'<a href="(%s/./[a-f0-9]{10}/\d+\-\d+)">(?:<div>)?(?:<div|<img alt="\d+") title="Page' % RESTR_SITE,
        r.text)
    if not picpage:
        try:
            with open(getattr(r,"_xeh_debug_path","debug.htm"), "w", encoding="utf-8") as f:
                f.write(r.text)
        except Exception:
            pass
        fail(ERR_NO_PAGEURL_FOUND)
    for p in picpage:
        suc(p)

def flt_pageurl_mpv(r, suc, fail):
    # input mpv gallaery response
    # add per image urls if suc; finish task if fail
    # construct single page gallery view
    imagelist = re.findall(r"imagelist\s=\s([^;]+)", r.text)
    if not imagelist:
        fail(ERR_NO_PAGEURL_FOUND)
    try:
        imagelist = json.loads(imagelist[0])
    except:
        fail(ERR_NO_PAGEURL_FOUND)
    baseurl = re.findall("https?://[^/]+", r._real_url)[0]
    gid, _ = RE_INDEX.findall(r._real_url)[0]
    for i in range(len(imagelist)):
        suc("%s/s/%s/%s-%d" % (baseurl, imagelist[i]['k'], gid, i+1))


def flt_quota_check(func):
    def _(r, suc, fail):
        # double compare with actual image size
        sz = None
        p = RE_IMGHASH.findall(r.url)
        if p and len(p) > 0 and len(p[-1]) > 1:
            sz = int(p[-1][1])
        if r.status_code == 600:# tcp layer error
            fail((ERR_CONNECTION_ERROR, r._real_url, r.url))
        elif r.status_code == 403:
            fail((ERR_KEY_EXPIRED, r._real_url, r.url))
        elif r.status_code == 509 or \
            (sz != r.content_length and (
                r.content_length in QUOTA_EXCEEDED_CONTENT_LENGTHS or \
                '/509.gif' in r.url or '/509.gif' in r._real_url)):
            # TODO: /509.gif detection is still not accturate, there might be a file
            # that happened to be this name
            fail((ERR_QUOTA_EXCEEDED, r._real_url, r.url))
            # will not call the decorated filter
        elif r.content_length < 200 and \
                r.headers.get('content-type') and r.headers.get('content-type').startswith('text') and \
                re.findall("exceeded your image viewing limits", r.text):
            fail((ERR_QUOTA_EXCEEDED, r._real_url, r.url))
            # will not call the decorated filter
        else:
            func(r, suc, fail)
    return _

def flt_imgurl_wrapper(ori):
    @flt_quota_check
    def flt_imgurl(r, suc, fail, ori = ori):
        # input per image page response
        # add (image url, reload url, filename) to queue if suc
        # return (errorcode, page_url) if fail
        if re.match('Invalid page', r.text):
            return fail((ERR_IMAGE_RESAMPLED, r._real_url, r.url))
        while True:
            _ = re.findall('src="([^"]+keystamp[^"]+)"', r.text)
            if not _:
                _ = re.findall(r'src="([^"]+)"\s+style="', r.text)
            if not _:
                break
            picurl = util.htmlescape(_[0])

            _ = re.findall('</a></div><div>(.*?) ::.+::.+</di', r.text)
            if not _:
                break
            filename = _[0]
            # XXX: is this still valid?
            if 'image.php' in filename:
                _ = re.findall('n=(.+)', picurl)
                if _:
                    filename = _[0]
            _ = re.findall(r'.*?\.([a-zA-Z]+)', filename)
            if not _:
                break
            fmt = _[0]
            # http://exhentai.org/fullimg.php?gid=577354&page=2&key=af594b7cf3
            _ = re.findall(r'.+/(\d+)-(\d*)', r._real_url)
            if not _:
                break
            index = _[0]
            if ori:
                from .quality_policy import describe
                fullurl = describe(r.text, r._real_url, picurl, filename, *index).full or picurl
            _ = re.findall(r"return nl\('([a-zA-Z\d\-]+)'\)", r.text)
            if not _:
                break
            js_nl = _[0]
            reload_url = "%s%snl=%s" % (r._real_url, "&" if "?" in r._real_url else "?", js_nl)
            if ori:
                fullurl = "%s%sredirect=%s" % (fullurl, "&" if "?" in fullurl else "?", r.url)
                reload_url = "%s%sredirect=%s" % (reload_url, "&" if "?" in reload_url else "?", r.url)
                # we will parse the 302 url to get original filename
                return suc((fullurl, reload_url, filename))
            else:
                return suc((picurl, reload_url, filename))

        return fail((ERR_SCAN_REGEX_FAILED, r._real_url, r.url))

    return flt_imgurl

def download_file_wrapper(dirpath):
    @flt_quota_check
    def download_file(r, suc, fail, dirpath = dirpath):
        # input image/archive response
        # return (binary, url) if suc; return (errocode, url) if fail
        if r.status_code == 404:
            return fail((ERR_HATH_NOT_FOUND, r._real_url, r.url))
        p = RE_IMGHASH.findall(r.url)
        # if multiple hash-size-h-w-type is found, use the last one
        # the first is original and the last is scaled
        # _FakeReponse will be filtered in flt_quota_check
        if not r.content_length or \
            p and p[-1] and r.status_code != 206 and int(p[-1][1]) != r.content_length:
            if getattr(r,'_quality_stream',False):
                from .errors import TransferFailure
                raise TransferFailure('length_mismatch','图片响应长度缺失或与地址不符')
            return fail((ERR_IMAGE_BROKEN, r._real_url, r.url))
        if not hasattr(r, 'iter_content_cb'):
            return fail((ERR_STREAM_NOT_IMPLEMENTED, r._real_url, r.url))

        # merge the iter_content iterator with our custom stream_cb
        def _yield(chunk_size=16384, _r=r):
            import time
            from requests.exceptions import ConnectionError
            length_read = 0
            try:
                started = time.monotonic()
                for _ in _r.iter_content(chunk_size):
                    seconds = time.monotonic()-started
                    length_read += len(_)
                    if getattr(_r,'_stats_gate',None):
                        with _r._stats_gate.lock:
                            _r._stats_gate.stats['downloaded_bytes'] += len(_)
                            if _r._stats_gate.opts.get('network_stage_diagnostics'):
                                _r._stats_gate.stats['stream_read_seconds'] += seconds
                    _r.iter_content_cb(_)
                    yield _
                    started = time.monotonic()
            except ConnectionError as exc:
                if getattr(r,'_quality_stream',False):
                    from .errors import TransferFailure, transport_kind
                    raise TransferFailure(transport_kind(exc),'图片接收过程中连接中断') from exc
                fail((ERR_IMAGE_BROKEN, r._real_url, r.url))
                raise DownloadAbortedException()
            if length_read != r.content_length:
                if getattr(r,'_quality_stream',False):
                    from .errors import TransferFailure
                    raise TransferFailure('short_body','图片接收不完整，实际 %d / 预期 %d 字节' %
                                          (length_read,r.content_length))
                fail((ERR_IMAGE_BROKEN, r._real_url, r.url))
                raise DownloadAbortedException()
            
            _r._payload_complete = True
        suc((_yield, r._real_url, r.url))

    return download_file


def reset_quota(r, suc, fail):
    # reset quota response
    # reset quota if suc; finish task if fail
    pass
