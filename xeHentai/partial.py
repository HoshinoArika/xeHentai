"""Resume only an identified representation. A partial never owns the final name."""
import hashlib
import json
import re
from .integrity import atomic_json
from .quality_upgrade import scratch


class Partial:
    def __init__(self,folder,gid,fid,page,url):
        self.raw = scratch(folder,fid)
        self.marker = self.raw.with_suffix('.resume')
        if self.marker.is_symlink():
            raise ValueError('linked partial marker')
        self.identity = [str(gid),fid,'original' if url==page.full else 'display',
                         page.digest or '',page.preview_hash or '',list(page.dimensions or ())]
        self.offset = 0
        self.total = 0
        self.tag = None
        self.hash = hashlib.sha256()
        if self.marker.is_file():
            saved = json.loads(self.marker.read_text('utf8'))
            if saved.get('version')!=1 or saved.get('identity',[])[:2]!=self.identity[:2]:
                raise ValueError('unowned partial marker')
            if not self.raw.exists():
                self.marker.unlink()
                return
            if self.raw.stat().st_nlink!=1:
                raise ValueError('linked partial file')
            with self.raw.open('rb') as stream:
                for block in iter(lambda:stream.read(1048576),b''):
                    self.hash.update(block)
            size = self.raw.stat().st_size
            if (saved['identity']==self.identity and self.hash.hexdigest()==saved.get('sha256')
                    and 0<size==saved['size']<saved['total'] and self.valid(saved.get('tag'))):
                self.offset,self.total,self.tag = size,saved['total'],saved['tag']
            else:
                self.reset()

    @staticmethod
    def valid(tag):
        # Never persist arbitrary endpoint tokens, redirects, cookies or weak validators.
        return isinstance(tag,str) and re.fullmatch(r'"[a-fA-F0-9-]{8,128}"',tag)

    def reset(self):
        self.raw.unlink(missing_ok=True)
        self.marker.unlink(missing_ok=True)
        self.hash = hashlib.sha256()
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
                    self.reset()
                raise ValueError('续传范围或文件身份已改变')
        else:
            if self.offset:
                self.reset()
            self.total = response.content_length
            self.tag = tag if response.headers.get('Content-Encoding','identity')=='identity' else None

    def checkpoint(self):
        size = self.raw.stat().st_size
        if self.valid(self.tag) and 0<size<self.total:
            atomic_json(self.marker,dict(version=1,identity=self.identity,size=size,total=self.total,
                                         tag=self.tag,sha256=self.hash.hexdigest()))
            return True
        return False
