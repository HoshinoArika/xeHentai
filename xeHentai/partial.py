"""Resumable transfers in a locked gallery. No signed URLs in checkpoints."""
import hashlib
import json
import re
import stat
import time
from .integrity import atomic_json
from .quality_upgrade import scratch, JOURNAL


class Conflict(Exception):
    """A page-local conflict. Never modify an unknown owner's files."""


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_symlink():
        raise Conflict('临时文件不是独立普通文件，已保留')
    return info


class Partial:
    def __init__(self, folder, gid, fid, page, url, opts, check, log):
        self.raw = scratch(folder, fid)
        self.marker = self.raw.with_suffix('.resume')
        self.identity = [str(gid),fid,'original' if url==page.full else 'display',
                         page.digest or '',page.preview_hash or '',list(page.dimensions or ())]
        self.opts = opts
        self.offset = self.total = 0
        self.tag = None
        self.complete = False
        self._new_hash()
        marker_stat = _regular(self.marker)
        info = _regular(self.raw)
        if info is None and marker_stat is None:
            return
        if not opts['recover_existing_partials']:
            raise Conflict('已关闭临时文件恢复，保留现场')
        journal = folder/JOURNAL
        try:
            entry = json.loads(journal.read_text('utf8'))
        except FileNotFoundError:
            entry = None
        except ValueError as exc:
            raise Conflict('替换事务无法识别，保留现场') from exc
        if entry is not None and (not isinstance(entry,dict) or entry.get('page',fid)==fid):
            raise Conflict('存在未完成的替换事务，保留现场')
        saved = {}
        if marker_stat:
            try:
                if marker_stat.st_size > 8192:
                    raise ValueError()
                saved = json.loads(self.marker.read_text('utf8'))
                if (not isinstance(saved,dict) or saved.get('version') != 1 or
                        not isinstance(saved.get('identity'),list) or saved['identity'][:2] != self.identity[:2]):
                    raise ValueError()
            except (TypeError,ValueError) as exc:
                raise Conflict('续传记录损坏或归属不明，已保留') from exc
        if info is None:
            if not opts['cleanup_invalid_owned_partials']:
                raise Conflict('孤立续传记录，按配置保留')
            self.marker.unlink(missing_ok=True)
            return
        size = info.st_size
        same = saved.get('identity') == self.identity
        total, offset = saved.get('total'), saved.get('size')
        valid_range = (same and type(total) is int and type(offset) is int and
                       0 < offset <= size < total and self.valid(saved.get('tag')))
        expected = page.digest or (page.preview_hash if url == page.preview else '')
        candidate = opts['reuse_verified_complete_partials'] and size and (
            (expected and size == (page.exact_bytes if page.digest else page.preview_bytes)) or
            (same and saved.get('complete') is True and size == total == offset))
        if valid_range or candidate:
            remaining = size if candidate else offset
            with self.raw.open('rb') as stream:
                while remaining:
                    check()
                    block = stream.read(min(1048576,remaining))
                    if not block:
                        raise Conflict('检查时临时文件发生变化')
                    self.hash.update(block)
                    self.sha1.update(block)
                    remaining -= len(block)
            if candidate and (self.sha1.hexdigest() == expected if expected else
                              self.hash.hexdigest() == saved.get('sha256')):
                self.complete = True
                self.total = size
                log.activity('恢复','[文件恢复] 第 %d 页已有完整临时文件，进入校验',fid)
                return
            if valid_range and not candidate and self.hash.hexdigest() == saved.get('sha256'):
                self.offset,self.total,self.tag = offset,total,saved['tag']
                return
        check()
        current = _regular(self.raw)
        if not current or (current.st_ino,current.st_size,current.st_mtime_ns) != (info.st_ino,size,info.st_mtime_ns):
            raise Conflict('临时文件变化，取消清理')
        self.discard()
        self.discarded_bytes=size
        log.activity('已删除','[文件恢复] 第 %d 页无可验证断点，已清理本页失效临时文件 %d 字节',fid,size)

    def _new_hash(self):
        self.hash = hashlib.sha256()
        self.sha1 = hashlib.sha1(usedforsecurity=False)

    def discard(self):
        if not self.opts['cleanup_invalid_owned_partials']:
            raise Conflict('临时文件无法续传，按配置保留')
        self.reset()

    @staticmethod
    def valid(tag):
        # Never persist arbitrary endpoint tokens, redirects, cookies or weak validators.
        return isinstance(tag,str) and re.fullmatch(r'"[a-fA-F0-9-]{8,128}"',tag)

    def reset(self):
        self.raw.unlink(missing_ok=True)
        self.marker.unlink(missing_ok=True)
        self._new_hash()
        self.offset = 0

    def prepare(self,headers):
        headers['Accept-Encoding']='identity'
        if self.offset:
            headers.update({'Range':'bytes=%d-'%self.offset,'If-Range':self.tag})

    def accept(self,response):
        tag = response.headers.get('ETag')
        if response.status_code==206:
            expected = 'bytes %d-%d/%d'%(self.offset,self.total-1,self.total)
            if (not self.offset or tag!=self.tag or response.headers.get('Content-Range')!=expected
                    or self.offset+response.content_length!=self.total
                    or response.headers.get('Content-Encoding','identity')!='identity'):
                if self.offset:
                    self.discard()
                raise ValueError('续传范围或文件身份已改变')
        else:
            if self.offset:
                self.discard()
            self.total = response.content_length
            self.tag = tag if response.headers.get('Content-Encoding','identity')=='identity' else None

    def begin(self,stream):
        if self.offset:
            stream.seek(self.offset)
            stream.truncate()
        self.last_size = self.offset
        self.last_time = time.monotonic()
        if not self.offset:
            self._write(0)

    def _write(self,size,complete=False):
        atomic_json(self.marker,dict(version=1,identity=self.identity,size=size,total=self.total,
                                    tag=self.tag if self.valid(self.tag) else None,
                                    sha256=self.hash.hexdigest(),complete=complete))
        self.last_time = time.monotonic()
        self.last_size = size

    def checkpoint(self,stream,force=False):
        size = stream.tell()
        if not (self.valid(self.tag) and 0 < size < self.total):
            return False
        if force or (size-self.last_size >= self.opts['partial_checkpoint_mib']*1048576 or
                     time.monotonic()-self.last_time >= self.opts['partial_checkpoint_seconds']):
            stream.flush()
            self._write(size)
        return True

    def mark_complete(self):
        # Only after endpoint, size, source and redirect checks. Decode again on recovery.
        self._write(self.total,True)
