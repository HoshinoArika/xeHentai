"""Conservative local page adoption. No image downloads, no order guessing."""
import re,os,json
from pathlib import Path
from html import unescape
from .integrity import EXTENSIONS

def identities(folder,entries=None, *, include_name=True):
    if entries is None:
        with os.scandir(folder) as iterator:entries=list(iterator)
    ids={m[1] for e in entries if e.is_file(follow_symlinks=False) and Path(e.name).suffix.lower() in EXTENSIONS
         if (m:=re.fullmatch(r'(\d+)_(\d+)_(.+)',e.name))}
    if include_name:ids.update(re.findall(r'\[(\d+)\]',Path(folder).name))
    for journal_name in ('.xeh-name-migration.json','.xeh-original-commit.json','.xeh-quality-commit.json'):
        journal=Path(folder)/journal_name
        if journal.is_file() and not journal.is_symlink():
            try:
                gid=str(json.loads(journal.read_text(encoding='utf-8'))['gid'])
                if gid.isascii() and gid.isdigit():ids.add(gid)
            except (ValueError,KeyError,TypeError):pass
    from .manifest import read_state
    saved=read_state(folder)
    if saved:
        gid=str(saved.get('gid',''))
        if gid.isascii() and gid.isdigit():ids.add(gid)
    return ids


def identity(folder,entries=None):
    ids=identities(folder,entries)
    return next(iter(ids)) if len(ids)==1 else None


def discover(folder,gid,total,existing=None):
    """Return reliable mappings and files still needing metadata. Conflicts block download."""
    with os.scandir(folder) as iterator:entries=list(iterator)
    present={e.name for e in entries if e.is_file(follow_symlinks=False)}
    pages=dict(existing or {});authoritative={key for key,item in (existing or {}).items() if item['file'] in present};owners={os.path.normcase(v['file']):k for k,v in pages.items()}
    unknown=[]
    for e in entries:
        if not e.is_file(follow_symlinks=False) or Path(e.name).suffix.lower() not in EXTENSIONS:continue
        if os.path.normcase(e.name) in owners:continue
        match=re.fullmatch(r'(\d+)_(\d+)_(.+)',e.name)
        origin=None;source=e.name
        if match:
            if match[1]!=str(gid):raise ValueError('local image carries another gallery ID; refusing download: '+e.name)
            page=int(match[2]);source=match[3];origin='local-id-page'
        elif Path(e.name).stem.isascii() and Path(e.name).stem.isdigit():
            page=int(Path(e.name).stem);origin='local-page-number'
        else:unknown.append(e.name);continue
        if not 1<=page<=total:raise ValueError('local page number outside gallery range; refusing download: '+e.name)
        key=str(page)
        if key in pages and pages[key]['file'] in present:
            if key in authoritative:unknown.append(e.name);continue
            raise ValueError('multiple local files claim page '+key+'; refusing overwrite or download')
        item=dict(pages.get(key,{}),file=e.name,identity_origin=origin)
        item.setdefault('source_name',source);item.setdefault('source_name_origin','local-fallback')
        if item.get('original_retention')=='same-as-final':item['original']=e.name
        pages[key]=item
        owners[os.path.normcase(e.name)]=key
    return pages,unknown

def resolve_web_names(task,request,folder,pages,unknown):
    """Read gallery HTML only. Never fetch a thumbnail or image binary."""
    if not unknown:return pages
    from . import filters
    urls={};names={};failures=[]
    def collect(response,suc,fail):
        if response.status_code!=200:failures.append(response.status_code);return
        # Thumbnail title carries Page N: filename on supported layouts.
        for tag in re.findall(r'<img\b[^>]*>',response.text,re.I):
            attrs=dict((k.lower(),unescape(v)) for k,_,v in re.findall(r'([\w-]+)\s*=\s*(["\x27])(.*?)\2',tag,re.S))
            title=attrs.get('title','');m=re.match(r'Page\s+(\d+)\s*:\s*(.+)',title,re.I)
            if m:names.setdefault(m[2],set()).add(str(int(m[1])))
        filters.flt_pageurl(response,lambda url: urls.setdefault(url,url),lambda error:failures.append(error))
    thumbnails=max(1,int(task.meta.get('thumbnail_cnt') or 40))
    count=max(1,(task.meta['total']+thumbnails-1)//thumbnails)
    for index in range(count):
        cached=getattr(task,'_local_gallery_html',None) if index==0 else None
        if cached:
            from types import SimpleNamespace
            collect(SimpleNamespace(status_code=200,text=cached),None,None)
        else:request.request('GET',task.url.rstrip('/')+'/?p='+str(index),collect,lambda value:None,lambda value:failures.append(value))
        if failures:break
    if task.config.get('download_quality', 'standard') != 'standard':
        task._quality_urls={int(url.rsplit('-',1)[1]):url for url in urls
                            if re.search(r'/s/[a-f0-9]+/'+str(task.gid)+r'-\d+$',url)}
    unresolved_names=set(unknown) if not all(len(names.get(name,set()))==1 for name in unknown) else set()
    if unresolved_names and not failures:
        for url in urls:
            m=re.search(r'/s/[a-f0-9]+/(\d+)-(\d+)',url)
            if not m or m[1]!=str(task.gid):continue
            def receive(value,key=m[2]):names.setdefault(unescape(value[2]),set()).add(key)
            request.request('GET',url,filters.flt_imgurl_wrapper(False),receive,lambda value:failures.append(value))
    if failures:raise ValueError('web mapping incomplete; refusing image download while local candidates are unresolved')
    for filename in unknown:
        keys=names.get(filename,set())
        if len(keys)==1:
            key=next(iter(keys))
            if 1<=int(key)<=task.meta['total'] and key not in pages:pages[key]=dict(file=filename,source_name=filename,source_name_origin='gallery-html',identity_origin='gallery-html')
    task.logger.info('本地页码映射：仅请求网页信息，不请求图片文件；仍将验证本地内容。')
    mapped={item['file'] for item in pages.values()}
    unresolved=[name for name in unknown if name not in mapped]
    if unresolved:raise ValueError('legacy files need explicit page mapping; no image download: '+', '.join(unresolved[:5]))
    return pages


def page_hint(name,gid):
    match=re.fullmatch(re.escape(str(gid))+r'_(\d+)_.+',name)
    if match:return str(int(match[1]))
    stem=Path(name).stem
    if stem.isascii() and stem.isdigit():return str(int(stem))
    return None
