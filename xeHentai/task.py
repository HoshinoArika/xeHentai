#!/usr/bin/env python
# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import re
import copy
import json
import uuid
import shutil
import zipfile
import tempfile
from threading import RLock
from . import util
from .const import *
from .const import __version__
from .util.logger import safestr
if PY3K:
    from queue import Queue, Empty
else:
    from Queue import Queue, Empty

class Task(object):
    def __init__(self, url, cfgdict, logger):
        self.url = url
        self.input_url = url
        if url:
            _ = RE_INDEX.findall(url)
            if _:
                self.gid, self.sethash = _[0]
        self.failcode = 0
        self.state = TASK_STATE_WAITING
        self.guid = str(uuid.uuid4())[:8]
        self.config = cfgdict
        self.meta = {}
        self.reload_map = {} # {img_hash:reload_url}
        self.duplicate_map = {}  # source page -> {waiting page: reload URL}
        self.renamed_map = {} # map fid to renamed file name, used in finding a file by id in RPC
        self.img_q = None
        self.page_q = None
        self._flist_done = set() # store id, don't save, will generate when scan
        self._monitor = None
        self._cnt_lock = RLock()
        self._f_lock = RLock()

        self.logger = logger

    def cleanup(self, before_delete=False):
        if hasattr(self, '_verifier') and (before_delete or self.state in (TASK_STATE_FINISHED, TASK_STATE_FAILED, TASK_STATE_PAUSED)):
            self._verifier.close()
        if before_delete:
            if 'delete_task_files' in self.config and self.config['delete_task_files'] and \
                'title' in self.meta: # maybe it's a error task and meta is empty
                fpath = self.get_fpath()
                # TODO: ascii can't decode? locale not enus, also check save_file
                if os.path.exists(fpath):
                    shutil.rmtree(fpath)
                zippath = "%s.zip" % fpath
                if self.config.get('make_archive') and os.path.exists(zippath):
                    os.remove(zippath)
        elif self.state in (TASK_STATE_FINISHED, TASK_STATE_FAILED):
            self.img_q = None
            self.page_q = None
            self.reload_map = {}
            self.duplicate_map = {}
            self._duplicate_failed = False
        
            # if 'filelist' in self.meta:
            #     del self.meta['filelist']
            # if 'resampled' in self.meta:
            #     del self.meta['resampled']

    def log_stage(self,code,title):
        with self._f_lock:
            if getattr(self,'_last_log_phase',None)==code:return
            self._last_log_phase=code
            stage=getattr(self.logger,'stage',None)
            if stage:stage(title)
            else:self.logger.info('[阶段：%s]',title)

    def mark_cancelled(self):
        # Explicit RPC pause stays paused; interrupted active work stays restartable.
        if self.state in (TASK_STATE_FINISHED,TASK_STATE_FAILED): return
        if self.state != TASK_STATE_PAUSED: self.state=TASK_STATE_WAITING
        if not getattr(self,'_cancel_logged',False):
            self.logger.info('Verification cancelled by user; task unfinished | URL: %s',self.url)
            self._cancel_logged=True

    def set_fail(self, code):
        self.state = TASK_STATE_FAILED
        self.failcode = code
        # cleanup all we cached
        self.meta = {}

    def log_error(self, message=None):
        from .i18n import i18n
        from urllib.parse import urlsplit
        if message is None:
            message = i18n.c(self.failcode)
            if self.failcode == ERR_GALLERY_REMOVED and urlsplit(self.url).hostname == 'exhentai.org':
                message = i18n.EXH_GALLERY_UNAVAILABLE
        first, separator, rest = str(message).partition('\n')
        self._last_error=str(message).strip().splitlines()[-1] if first.startswith('Traceback') else first
        header = i18n.TASK_ERROR % (self.guid, first)
        self.logger.error('%s | URL: %s%s',header,self.url,('\n'+rest) if separator else '')

    def migrate_exhentai(self):
        _ = re.findall(r"(?:https*://[g\.]*e\-hentai\.org)(.+)", self.url)
        if not _:
            return False
        self.url = "https://exhentai.org%s" % _[0]
        self.state = TASK_STATE_WAITING if self.state == TASK_STATE_FAILED else self.state
        self.failcode = 0
        return True

    def mpv_url(self):
        return re.sub(
            "/./%s/%s" % (self.gid, self.sethash),
            "/mpv/%s/%s" % (self.gid, self.sethash),
            self.url
        )

    def update_meta(self, meta):
        self.meta.update(meta)
        if self.config['jpn_title'] and self.meta['gjname']:
            self.meta['title'] = self.meta['gjname']
        else:
            self.meta['title'] = self.meta['gnname']
        self._display_title=self.meta['title']
        if not getattr(self,'_title_logged',False):
            self._title_logged=True
            from .naming import tag_lists,CATEGORIES
            tags=tag_lists(self.meta);category=self.meta.get('category','')
            heading=getattr(self.logger,'gallery_title',None)
            if heading:heading(self.meta['title'],gid=getattr(self,'gid',''),category=category+' ('+CATEGORIES.get(category,category)+')' if category else '',language='、'.join(tags.get('language',[])),total=self.meta['total'],url=self.url)


    # def guess_ori(self):
    #     # guess if this gallery has resampled files depending on some sample hashes
    #     # return True if it's ori
    #     if 'sample_hash' not in self.meta:
    #         return
    #     all_keys = map(lambda x:x[:10], self.meta['filelist'].keys())
    #     for h in self.meta['sample_hash']:
    #         if h not in all_keys:
    #             self.has_ori = True
    #             break
    #     del self.meta['sample_hash']

    def base_url(self):
        return re.findall(RESTR_SITE, self.url)[0]

    # def get_picpage_url(self, pichash):
    #     # if file resized, this url not works
    #     # http://%s.org/s/hash_s/gid-picid'
    #     return "%s/s/%s/%s-%s" % (
    #         self.base_url(), pichash[:10], self.gid, self.meta['filelist'][pichash][0]
    #     )

    def reset_pending_images(self):
        """A fresh page scan must not wait on a previous worker's source."""
        with self._f_lock:
            self.reload_map.clear()
            self.duplicate_map.clear()
            self.page_q = None
            self.img_q = None
            self._duplicate_failed = False

    def _copy_duplicate(self, source_id, fid):
        """Commit an independent page from a finished source, under _f_lock."""
        if fid in self._flist_done:
            return
        try:
            if self.config.get('verify_images', True):
                from .verification import stage_duplicate
                stage_duplicate(self, source_id, fid)
            else:
                folder = self.get_fpath()
                # Legacy scans trust any non-empty numbered file. Never
                # expose a partial copy under that name, even on disk errors.
                fd, staged = tempfile.mkstemp(dir=folder, prefix='.xeh-dup-', suffix='.tmp')
                os.close(fd)
                try:
                    shutil.copyfile(os.path.join(folder, self.get_fidpad(source_id)), staged)
                    os.replace(staged, os.path.join(folder, self.get_fidpad(fid)))
                finally:
                    try:
                        os.unlink(staged)
                    except FileNotFoundError:
                        pass
            self.set_fid_finished(fid)
        except Exception as exc:
            if getattr(self, '_verification_cancel_requested', False):
                return
            # Do not feed local commit errors to the HTTP retry handler. The
            # source is already durable and must not be downloaded again.
            self._duplicate_failed = True
            self.state = TASK_STATE_FAILED
            self.log_error('重复页 #%d 从 #%d 本地保存失败，保留已完成页：%s' %
                           (fid, source_id, exc))
            return
        self.logger.info('重复页 #%d 已从本地 #%d 保存', fid, source_id)

    def put_img_queue(self, imgurl, reload_url, fname):
        page_hash, fid = RE_GALLERY.findall(reload_url)[0]
        fid = int(fid)
        img_hash = page_hash if self.config['download_ori'] else self.get_imghash(imgurl)
        # Scan workers can discover the same image concurrently with each
        # other, with the source commit, or after its .part has been moved.
        with self._f_lock:
            if (fid in self._flist_done or self.state == TASK_STATE_FAILED
                    or getattr(self, '_verification_cancel_requested', False)):
                return
            self.renamed_map[fid] = fname
            if img_hash in self.reload_map:
                source_id = self.get_fname(img_hash)[0]
                if fid == source_id:
                    return
                if source_id in self._flist_done:
                    self._copy_duplicate(source_id, fid)
                else:
                    self.duplicate_map.setdefault(source_id, {})[fid] = reload_url
                    self.logger.debug("#%s is pending copy from #%s" % (fid, source_id))
                return
            if self.config.get('verify_images', True) and not self.config['download_ori']:
                from .verification import local_duplicate
                try:
                    source_id = local_duplicate(self, imgurl)
                except (OSError, ValueError) as exc:
                    if not getattr(self, '_verification_cancel_requested', False):
                        self._duplicate_failed = True
                        self.state = TASK_STATE_FAILED
                        self.log_error('第 #%d 页本地重复文件检查失败：%s' % (fid, exc))
                    return
                if source_id is not None:
                    self._copy_duplicate(source_id, fid)
                    if fid in self._flist_done:
                        self.reload_map[img_hash] = [reload_url, fname]
                    return
            self.reload_map[img_hash] = [reload_url, fname]
            self.img_q.put(imgurl)

    def put_page_queue_retry(self, redirect_url):
        if not redirect_url:
            return
        with self._f_lock:
            if getattr(self, '_verification_cancel_requested', False):
                return
            img_hash = self.get_imghash(redirect_url)
            url = self.reload_map.pop(img_hash)[0]
            fid = int(RE_GALLERY.findall(url)[0][1])
            self.page_q.put(url)
            # A retry can elect another source or return a different image.
            # Refresh the waiting page URLs too so none wait on an orphan.
            for other, page_url in self.duplicate_map.pop(fid, {}).items():
                if other not in self._flist_done:
                    self.page_q.put(page_url)

    def scan_downloaded(self, scaled = True):
        if not self.config.get('verify_images',True):
            from pathlib import Path
            from .image_names import JOURNAL
            if (Path(self.get_fpath())/'.xeh-quality-commit.json').exists():
                raise ValueError('unfinished quality upgrade; enable --verify-images True to recover safely')
            if (Path(self.get_fpath())/JOURNAL).exists():
                raise ValueError('unfinished image rename; enable --verify-images True to recover safely')
        if self.config.get('verify_images', True):
            from .verification import scan
            return scan(self)
        fpath = self.get_fpath()
        archived = self.config.get("make_archive") and os.path.exists("%s.zip" % fpath)
        if not os.path.exists(fpath) and not archived:
            from .verification import ensure_gallery_folder
            fpath = str(ensure_gallery_folder(self))
        donefile = False
        if os.path.exists(os.path.join(fpath, ".xehdone")) or archived:
            donefile = True
        _range_idx = 0
        for fid in range(1, self.meta['total'] + 1):
            # check download range
            if self.config['download_range']:
                _found = False
                # download_range is sorted asc
                for start, end in self.config['download_range'][_range_idx:]:
                    if fid > end: # out of range right bound move to next range
                        _range_idx += 1
                    elif start <= fid <= end: # in range
                        _found = True
                        break
                    elif fid < start: # out of range left bound
                        break
                if not _found:
                    self._flist_done.add(int(fid))
                    continue
            # can only check un-renamed files
            fname = os.path.join(fpath, self.get_fidpad(fid)) # id
            if donefile:
                self._flist_done.add(int(fid))
            elif os.path.exists(fname):
                if os.stat(fname).st_size == 0:
                    os.remove(fname)
                else:
                    self._flist_done.add(int(fid))
        self.meta['finished'] = len(self._flist_done)
        if self.meta['finished'] == self.meta['total']:
            self.state = TASK_STATE_FINISHED

    def put_page_queue(self, url):
        # if url is not finished, call callback to put into queue
        # type 1: normal file; type 2: resampled url
        # if pichash:
        #     fid = int(self.meta['filelist'][pichash][0])
        #     if fid not in self._flist_done:
        #         callback(self.get_picpage_url(pichash))
        # elif url:
        fhash, fid = RE_GALLERY.findall(url)[0]
        # if fhash not in self.meta['filelist']:
        #     self.meta['resampled'][fhash] = int(fid)
        #     self.has_ori = True]
        if int(fid) not in self._flist_done:
            self.page_q.put(url)

    def save_file(self, imgurl, redirect_url, binary_iter):
        with self._f_lock:
            fpath = self.get_fpath()
            if not os.path.isdir(fpath):
                from .verification import ensure_gallery_folder
                fpath = str(ensure_gallery_folder(self))
            img_hash = self.get_imghash(self.image_request_url(imgurl, redirect_url))
            fid, fname = self.get_fname(img_hash)
            names = re.findall(r"/([^/?]+)(?:\?|$)", redirect_url)
            if names:
                fname = names[0]
                self.reload_map[img_hash][1] = fname

        fn = os.path.join(fpath, self.get_fidpad(int(fid)))
        if self.config.get('verify_images', True):
            from .verification import raw_path
            fn = raw_path(self, int(fid))
            if os.path.exists(fn):
                os.unlink(fn)
        if os.path.exists(fn) and os.stat(fn).st_size > 0:
            return fn
        # create a femp file first
        # we don't need _f_lock because this will not be in a sequence
        # and we can't do that otherwise we are breaking the multi threading
        work = self.config.get("run_directory")
        if work:
            work = os.path.join(work, "work")
            os.makedirs(work, exist_ok=True)
        fd_tmp, fn_tmp = tempfile.mkstemp(prefix="xehentai-", dir=work)
        os.close(fd_tmp)
        try:
            with open(fn_tmp, "wb") as f:
                for binary in binary_iter():
                    if self._monitor._exit(None):
                        raise DownloadAbortedException()
                    f.write(binary)
        except BaseException as ex:
            try:
                os.unlink(fn_tmp)
            except OSError:
                pass
            if isinstance(ex, DownloadAbortedException):return
            raise

        with self._f_lock:
            try:
                shutil.move(fn_tmp, fn)
            except WindowsError as ex:
                # file is used by another process
                # do a copy and delete, WindowsError[32]
                if ex.errno == 13:
                    shutil.copy(fn_tmp, fn)
                    try:
                        os.unlink(fn_tmp)
                    except:
                        pass
                else:
                    raise ex
            self.renamed_map[fid] = fname
            self.set_fid_finished(fid)
            for other in self.duplicate_map.pop(fid, {}):
                if self.state == TASK_STATE_FAILED or getattr(self, '_verification_cancel_requested', False):
                    break
                self._copy_duplicate(fid, other)
        return True

    def set_fid_finished(self, fid):
        if self.config.get('verify_images', True):
            from .verification import record
            record(self, fid)
        self._cnt_lock.acquire()
        self._flist_done.add(fid)
        self.meta['finished'] = len(self._flist_done)
        self._cnt_lock.release()

    def get_fid_unfinished(self):
        unfinished = []
        for i in range(1, self.meta['total'] + 1):
            if i not in self._flist_done:
                unfinished.append(i)
        return unfinished

    @staticmethod
    def image_request_url(requested, final):
        # The job is keyed by the queued URL. A CDN redirect may omit the
        # hash altogether, or contain a different rendition of the image.
        if requested and (RE_IMGHASH.search(requested) or RE_GALLERY.search(requested)):
            return requested
        return final

    def get_imghash(self, imgurl_with_hash):
        if self.config['download_ori']:
            page = RE_GALLERY.search(imgurl_with_hash)
            if page:
                return page.group(1)
        matches = RE_IMGHASH.findall(imgurl_with_hash)
        if not matches:
            raise ValueError('image URL has no usable hash or page token')
        # Original redirects are keyed by the short page token. For normal
        # images distinguish complete hashes, including resized variants.
        return matches[0][0][:10] if self.config['download_ori'] else matches[-1][0]

    def get_imgfid(self, imgurl):
        if self.config['download_ori']:
            page = RE_GALLERY.search(imgurl)
            if page:
                return int(page.group(2))
            full = RE_FULLIMG.search(imgurl) or re.search(r'fullimg/(\d+)/(\d+)', imgurl)
            if full:
                return int(full.group(2))
        return self.get_fname(self.get_imghash(imgurl))[0]

    def get_fname(self, img_hash):
        pageurl, fname = self.reload_map[img_hash]
        _, fid = RE_GALLERY.findall(pageurl)[0]
        return int(fid), fname

    def get_fpath(self):
        from .verification import folder_for
        return folder_for(self)

    def get_fidpad(self, fid, ext = 'jpg'):
        fid = int(fid)
        _ = "%%0%dd.%%s" % (len(str(self.meta['total'])))
        return _ % (fid, ext)

    def rename_fname(self):
        if self.config.get('verify_images', True):
            from .verification import finish
            return finish(self)
        fpath = self.get_fpath()
        tmppath = os.path.join(fpath, RENAME_TMPDIR)
        cnt = 0
        error_list = []
        # we need to track renamed fid's to decide 
        # whether to rename into a temp filename or add (1)
        # only need it when rename_ori = True
        done_list = set()
        for fid in list(self.renamed_map.keys()):
            fname = self.renamed_map[fid]
            original_ext = os.path.splitext(fname)[1]
            if original_ext== "":
                original_ext = os.path.splitext(fname)[0]
            # if we don't need to rename to original name and file type matches
            if not self.config['rename_ori'] and original_ext.lower() == '.jpg':
                continue
            fname_ori = os.path.join(fpath, self.get_fidpad(fid)) # id   
            if self.config['rename_ori']:
                if os.path.exists(os.path.join(tmppath, self.get_fidpad(fid))):
                    # if we previously put it into a temporary folder, we need to change fname_ori
                    fname_ori = os.path.join(tmppath, self.get_fidpad(fid))
                from .naming import file_name
                fname_to = os.path.join(fpath, file_name(fname, fpath, self.config, self.gid))
            else:
                # Q: Why we don't just use id.ext when saving files instead of using
                #   id.jpg?
                # A: If former task doesn't download all files, a new task with same gallery
                #   will have zero knowledge about file type before scanning all per page,
                #   thus can't determine if this id is downloaded, because file type is not
                #   necessarily .jpg
                fname_to = os.path.join(fpath, self.get_fidpad(fid, original_ext[1:]))
            while fname_ori != fname_to:
                if os.path.exists(fname_ori):
                    while os.path.exists(fname_to):
                        _base, _ext = os.path.splitext(fname_to)
                        _ = re.findall(r"\((\d+)\)$", _base)
                        if self.config['rename_ori'] and fname_to not in done_list:
                            # if our auto numbering conflicts with original naming
                            # we move it into a temporary folder
                            # It's safe since this file is same with one of our auto numbering filename,
                            # it could never be conflicted with other files in tmppath
                            if not os.path.exists(tmppath):
                                os.mkdir(tmppath)
                            os.rename(fname_to, os.path.join(tmppath, os.path.split(fname_to)[1]))
                            break
                        from .naming import file_name
                        counter = int(_[0]) + 1 if _ else 1
                        stem = re.sub(r'\(\d+\)$', '', os.path.basename(_base))
                        fname_to = os.path.join(fpath, file_name(stem+_ext, fpath, self.config,
                            collision='(%d)' % counter))
                try:
                    os.rename(fname_ori, fname_to)
                    self.renamed_map[str(fid)] = os.path.split(fname_to)[1]
                except Exception as ex:
                    error_list.append((os.path.split(fname_ori)[1], os.path.split(fname_to)[1], str(ex)))
                    break
                if self.config['rename_ori']:
                    done_list.add(fname_to)
                break
            cnt += 1
        if cnt == self.meta['total']:
            with open(os.path.join(fpath, ".xehdone"), "w"):
                pass
        try:
            os.rmdir(tmppath)
        except: # we will leave it undeleted if it's not empty
            pass
        return error_list

    def make_archive(self, remove=True):
        if self.config.get('verify_images', True):
            from .verification import finish, get_session
            from .integrity import archive_gallery
            from pathlib import Path
            with self._f_lock:
                if not hasattr(self, '_verification'):
                    self.scan_downloaded()
                finish(self)
                folder = Path(self.get_fpath())
                result = str(archive_gallery(folder, self._verification, inspector=get_session(self)))
                if remove:
                    with zipfile.ZipFile(result) as archive:
                        stored = set(archive.namelist())
                    # Cleanup already decided which scratch files may be removed.
                    # ZIP finalization must not override a retained partial or link.
                    allowed = stored | {'.xehdone', '.xeh-check-cache.json'}
                    extras = any(file.is_symlink() or getattr(file, 'is_junction', lambda: False)()
                                 or (not file.is_dir() and file.relative_to(folder).as_posix() not in allowed)
                                 for file in folder.rglob('*'))
                    if extras:
                        self.logger.warning('ZIP verified; retained source folder because extra files are not in the ZIP')
                    else:
                        if not folder.resolve().is_relative_to(Path(self.config['dir']).resolve()) or folder.resolve() == Path(self.config['dir']).resolve():
                            raise ValueError('refusing to remove gallery outside configured output root')
                        shutil.rmtree(folder)
                return result
        # needed to lock between RPC get_img
        self._f_lock.acquire()
        dpath = self.get_fpath()
        arc = "%s.zip" % dpath
        if os.path.exists(arc):
            return arc
        with zipfile.ZipFile(arc, 'w', allowZip64=True) as zipFile:
            zipFile.comment = ("xeHentai Archiver v%s\nTitle:%s\nOriginal URL:%s" % (
                __version__, self.meta['title'], self.url)).encode('utf-8')
            for f in sorted(os.listdir(dpath)):
                fullpath = os.path.join(dpath, f)
                zipFile.write(fullpath, f, zipfile.ZIP_STORED)
        if remove:
            shutil.rmtree(dpath)
        self._f_lock.release()
        return arc

    def from_dict(self, j):
        for k in self.__dict__:
            if k not in j:
                continue
            if k == "logger":
                continue
            if k.endswith('_q') and j[k]:
                setattr(self, k, Queue())
                [getattr(self, k).put(e, False) for e in j[k]]
            else:
                setattr(self, k, j[k])
        _ = RE_INDEX.findall(self.url)
        if _:
            self.gid, self.sethash = _[0]
        self.renamed_map = {int(k): v for k, v in self.renamed_map.items()}
        self.duplicate_map = {int(k): {int(n): url for n, url in group.items()}
                              for k, group in self.duplicate_map.items() if isinstance(group, dict)}
        return self


    def to_dict(self):
        d = dict({k:v for k, v in self.__dict__.items()
            if not k.endswith('_q') and not k.startswith("_") and k != "logger"})
        for k in ['img_q', 'page_q']:
            if getattr(self, k):
                d[k] = [e for e in getattr(self, k).queue]
        return d
