"""Portable, minimal gallery records. Runtime proofs never enter the library record."""
import copy
import hashlib
import json
import lzma
import os
from pathlib import Path, PureWindowsPath, PurePosixPath
import tempfile
from threading import RLock

NAME='.xeh-manifest.json.xz'
LEGACY='.xeh-manifest.json'
NAMES=(NAME,LEGACY)
MIGRATION='.xeh-manifest-migration.json'
STATE='.xeh-manifest-state.json.xz'
_lock=RLock()
INFO_FIELDS=('format','size','frames','bytes','sha256','validation')
PAGE_FIELDS=set(INFO_FIELDS)|{'retained_source_sha256','source_quality','file','source_name','source_name_origin','identity_origin','conversion','download_ori','original','original_sha256','original_info','original_retention'}
META_FIELDS={'gid','url','total','title_main','title_jpn','title_selected','tags','tags_raw','category','posted','uploader'}
TOP_FIELDS={'gid','url','title','total','metadata','pages','known_files','complete','selected_complete','download_range','errors','source_errors','image_naming','naming','last_verification','cleanup','pending_original_commits'}
COLUMNS={'retained_source_sha256':'l','source_quality':'z','file':'f','sha256':'h','bytes':'b','size':'s','format':'e','frames':'a','source_name':'n','source_name_origin':'k','download_ori':'q'}

class Record(dict):
    """Configuration is process-local, never serialized as library metadata."""
    pass

def bind(data,options=None):
    if not isinstance(data,Record):data=Record(data)
    if options is not None:data.options=options
    return data

def image_info(info):
    return {k:copy.deepcopy(info[k]) for k in INFO_FIELDS if k in info}

def _settings(options=None):
    from .configuration import resolve
    opts=resolve(options)
    level=opts['manifest_compression_level'];limit=opts['manifest_max_decoded_mib']
    if type(level) is not int or not 0<=level<=9:raise ValueError('manifest compression level must be 0..9')
    if type(limit) is not int or not 1<=limit<=1024:raise ValueError('manifest decoded limit must be 1..1024 MiB')
    return level,limit*1024*1024

def _json(value):return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf-8')
def _digest(raw):return hashlib.sha256(raw).hexdigest()

def _unknown(data,allowed,label):
    if not isinstance(data,dict):raise ValueError('invalid '+label)
    extra=set(data)-allowed
    if extra:raise ValueError('unregistered '+label+' fields; preserving old record: '+', '.join(sorted(extra)))

def _relative(value):
    if not isinstance(value,str) or not value or PureWindowsPath(value).is_absolute() or PureWindowsPath(value).drive or PurePosixPath(value).is_absolute() or any(part in ('.','..') for part in value.replace('\\','/').split('/')):
        raise ValueError('unsafe manifest relative file reference')


def pack(data):
    if 'japanese_title' in data:
        data = dict(data)
        old = data.pop('japanese_title')
        meta = dict(data.get('metadata') or {})
        if old:
            if not isinstance(old,str) or meta.get('title_jpn') not in (None,'',old):
                raise ValueError('conflicting japanese_title; preserving old record')
            meta['title_jpn'] = old
        data['metadata'] = meta
    _unknown(data,TOP_FIELDS,'manifest')
    meta=data.get('metadata') or {};_unknown(meta,META_FIELDS,'metadata')
    out={'v':1,'g':str(data['gid']),'n':data.get('total',0),'p':{}}
    url=meta.get('url') or data.get('url')
    if url:out['u']=url
    details={key:copy.deepcopy(meta[key]) for key in ('title_main','title_jpn','tags','category','posted','uploader') if meta.get(key)}
    if meta.get('gid') is not None and str(meta['gid'])!=str(data['gid']):raise ValueError('conflicting gallery identity in metadata')
    if meta.get('total') is not None and meta['total']!=data.get('total',0):raise ValueError('conflicting gallery total in metadata')
    selected=meta.get('title_selected') or data.get('title','')
    if not details.get('title_main') and not details.get('title_jpn') and selected:details['title_main']=selected
    if details.get('title_jpn')==details.get('title_main'):details.pop('title_jpn',None);out['j']=True
    if selected:
        if selected==details.get('title_main'):out['t']=0
        elif selected==details.get('title_jpn'):out['t']=1
        else:out['t']=selected
    if details:out['m']=details
    ranges=data.get('download_range')
    if ranges:out['r']=copy.deepcopy(ranges)
    for key,page in data.get('pages',{}).items():
        _unknown(page,PAGE_FIELDS,'page')
        if page.get('file'):_relative(page['file'])
        if page.get('original'):_relative(page['original'])
        # Validate historical recursive pollution before intentionally discarding it.
        nested=page.get('original_info');depth=0
        while nested:
            _unknown(nested,PAGE_FIELDS,'original info');depth+=1
            if depth>64:raise ValueError('original info nesting exceeds safe limit')
            nested=nested.get('original_info')
        row={short:copy.deepcopy(page[field]) for field,short in COLUMNS.items() if field in page}
        if 'source_name' not in page:row['n']=None
        elif row.get('n')==row.get('f'):row.pop('n',None)
        conversion=page.get('conversion') or {}
        _unknown(conversion,{'target','quality'},'conversion')
        target=conversion.get('target')
        source_hash=page.get('original_sha256') or (page.get('original_info') or {}).get('sha256')
        # Same source/final hash proves the requested target did not alter the image.
        if target and target!='original' and (not source_hash or source_hash!=page.get('sha256')):
            row['c']={'t':target}
            if target=='jpg' and 'quality' in conversion:row['c']['q']=conversion['quality']
        original=page.get('original');source_hash=page.get('original_sha256') or (page.get('original_info') or {}).get('sha256')
        retention=page.get('original_retention')
        if original==page.get('file') and original and source_hash==page.get('sha256'):
            row['o']={'r':'same'}
        elif original or source_hash or retention:
            source={}
            if original:source['f']=original
            if source_hash:source['h']=source_hash
            if retention:source['r']=retention
            row['o']=source
        out['p'][str(key)]=row
    defaults={}
    for short in ('e','a','k','q','c','o','z'):
        rows=list(out['p'].values())
        if rows and short in rows[0] and all(short in row and row[short]==rows[0][short] for row in rows):
            defaults[short]=rows[0][short]
            for row in rows:row.pop(short,None)
    if defaults:out['d']=defaults
    owned={str(k):v for k,v in data.get('known_files',{}).items() if str(k) not in data.get('pages',{}) or data['pages'][str(k)].get('file')!=v}
    if owned:out['w']=owned
    return out

def unpack(value):
    if type(value.get('v')) is not int or value.get('v')!=1:raise ValueError('unsupported manifest schema')
    _unknown(value,{'v','g','n','p','u','m','t','j','r','d','w'},'compressed manifest')
    for field in ('p','m','d','w'):
        if field in value and not isinstance(value[field],dict):raise ValueError('invalid compressed manifest object: '+field)
    meta=copy.deepcopy(value.get('m') or {})
    if value.get('j') and meta.get('title_main'):meta['title_jpn']=meta['title_main']
    selected=value.get('t',0)
    title=meta.get('title_jpn' if selected==1 else 'title_main','') if type(selected) is int else selected
    pages={};reverse={v:k for k,v in COLUMNS.items()}
    for key,saved in value['p'].items():
        row=dict(copy.deepcopy(value.get('d',{})),**copy.deepcopy(saved))
        _unknown(row,set(reverse)|{'c','o'},'compressed page')
        item={reverse[k]:v for k,v in row.items() if k in reverse}
        if 'n' not in row and item.get('file'):item['source_name']=item['file']
        if row.get('c'):
            item['conversion']={'target':row['c']['t']}
            if 'q' in row['c']:item['conversion']['quality']=row['c']['q']
        else:item['conversion']={'target':'original'}
        source=row.get('o',{})
        if source.get('r')=='same':
            item.update(original=item.get('file'),original_sha256=item.get('sha256'),original_retention='same-as-final')
        else:
            if 'f' in source:item['original']=source['f']
            if 'h' in source:item['original_sha256']=source['h']
            if 'r' in source:item['original_retention']=source['r']
        if item.get('original_sha256'):item['original_info']={'sha256':item['original_sha256']}
        pages[str(key)]=item
    gid=str(value['g']);total=value['n'];url=value.get('u','')
    meta.update(gid=gid,total=total,url=url,title_selected=title)
    meta['tags_raw']=[ns+':'+tag for ns,tags in meta.get('tags',{}).items() for tag in tags]
    complete=isinstance(total,int) and total>0 and all(str(n) in pages and pages[str(n)].get('sha256') for n in range(1,total+1))
    data=Record(gid=gid,total=total,url=url,title=title,metadata=meta,pages=pages,complete=bool(complete),download_range=value.get('r'))
    data['known_files']={key:item['file'] for key,item in pages.items() if item.get('file')}
    data['known_files'].update(value.get('w',{}))
    return data

def decode(raw,options=None):
    _,limit=_settings(options)
    compressed=raw.startswith(b'\xfd7zXZ\x00')
    if compressed:
        decoder=lzma.LZMADecompressor(memlimit=96*1024*1024)
        try:decoded=decoder.decompress(raw,max_length=limit+1)
        except lzma.LZMAError as exc:raise ValueError('invalid compressed manifest') from exc
        if len(decoded)>limit or not decoder.eof or decoder.unused_data:raise ValueError('truncated, oversized or trailing compressed manifest')
        raw=decoded
    if len(raw)>limit:raise ValueError('manifest exceeds decoded size limit')
    try:
        value=json.loads(raw.decode('utf-8-sig'))
        if not isinstance(value,dict):raise ValueError('manifest must be an object')
        data=bind(unpack(value) if 'v' in value else value,options)
    except (KeyError,TypeError,AttributeError,IndexError,RecursionError) as exc:
        # Shared readers (index, precheck, verification) already isolate ValueError.
        raise ValueError('invalid manifest structure: '+str(exc)) from exc
    data.stored_compact=bool(compressed and value.get('v')==1)
    return data

def encode(data,options=None):
    options=options if options is not None else getattr(data,'options',None)
    level,limit=_settings(options)
    raw=_json(pack(data))
    if len(raw)>limit:raise ValueError('manifest exceeds decoded size limit')
    # CRC64 detects storage damage; page SHA-256 remains the image baseline.
    return lzma.compress(raw,format=lzma.FORMAT_XZ,check=lzma.CHECK_CRC64,preset=level)

def atomic_bytes(path,raw):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink():raise ValueError('refusing linked manifest/state')
    descriptor,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    tmp=Path(name)
    try:
        with os.fdopen(descriptor,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        from .file_ops import replace_retry
        replace_retry(tmp,path)
    finally:tmp.unlink(missing_ok=True)

def _migration(folder):
    marker=folder/MIGRATION
    if marker.is_symlink():raise ValueError('linked manifest migration marker')
    try:value=json.loads(marker.read_text(encoding='utf-8'))
    except FileNotFoundError:return None
    if set(value)!={'version','old','new'} or value['version']!=1:raise ValueError('invalid manifest migration marker')
    return value

def path(folder):
    folder=Path(folder);new=folder/NAME;old=folder/LEGACY;marker=_migration(folder)
    for candidate in (new,old):
        if candidate.is_symlink():raise ValueError('linked manifest')
    if marker:
        if old.exists() and _digest(old.read_bytes())!=marker['old']:raise ValueError('legacy manifest changed during migration')
        if new.exists():
            if _digest(new.read_bytes())!=marker['new']:raise ValueError('compressed manifest changed during migration')
            return new
        if old.exists():return old
        raise ValueError('manifest migration has no recoverable snapshot')
    if new.exists() and old.exists():raise ValueError('ambiguous legacy/compressed manifests; refusing download')
    return old if old.exists() else new

def exists(folder):return path(folder).is_file()

def load(file,options=None):
    file=Path(file);folder=file.parent if file.name in NAMES else file
    chosen=path(folder);data=decode(chosen.read_bytes(),options)
    saved=read_state(folder,str(data['gid']),options)
    if saved:
        for key in ('cleanup','pending_original_commits'):
            if key in saved:data[key]=saved[key]
    return data


def read_state(folder,gid=None,options=None):
    state=Path(folder)/STATE
    if state.is_symlink():raise ValueError('linked manifest recovery state')
    try:raw=state.read_bytes()
    except FileNotFoundError:return None
    _,limit=_settings(options)
    decoder=lzma.LZMADecompressor(memlimit=96*1024*1024)
    try:raw=decoder.decompress(raw,max_length=limit+1)
    except lzma.LZMAError as exc:raise ValueError('invalid compressed recovery state') from exc
    if len(raw)>limit or not decoder.eof or decoder.unused_data:raise ValueError('invalid recovery state')
    saved=json.loads(raw)
    if not isinstance(saved,dict) or set(saved)-{'version','gid','cleanup','pending_original_commits'} or saved.get('version')!=1 or (gid is not None and str(saved.get('gid'))!=str(gid)):
        raise ValueError('invalid or foreign recovery state')
    return saved


def _finish_migration(folder):
    marker=_migration(folder)
    if not marker:return
    chosen=path(folder)
    if chosen.name==NAME:
        (folder/LEGACY).unlink(missing_ok=True)
    (folder/MIGRATION).unlink()

def save(folder,data,options=None):
    folder=Path(folder);options=options if options is not None else getattr(data,'options',None)
    with _lock:
        raw=encode(data,options)  # Reject unregistered fields before any mutation.
        if folder.is_symlink() or (hasattr(folder,'is_junction') and folder.is_junction()):raise ValueError('linked gallery')
        folder.mkdir(parents=True,exist_ok=True)
        if (folder/STATE).exists() or (folder/STATE).is_symlink():
            previous=load(folder,options)
            if str(previous['gid'])!=str(data['gid']):raise ValueError('recovery state gallery mismatch')
        _finish_migration(folder)
        chosen=path(folder)
        # Recovery evidence stays with the gallery until its operation commits.
        state={'version':1,'gid':str(data['gid'])}
        cleanup=data.get('cleanup',{})
        if cleanup.get('pending') or cleanup.get('versions'):
            state['cleanup']={k:copy.deepcopy(cleanup[k]) for k in ('status','policy','pending','versions') if k in cleanup}
        if data.get('pending_original_commits'):state['pending_original_commits']=copy.deepcopy(data['pending_original_commits'])
        state_path=folder/STATE
        if len(state)>2:atomic_bytes(state_path,lzma.compress(_json(state),preset=6))
        old=folder/LEGACY;new=folder/NAME
        if old.exists():
            old_raw=old.read_bytes();marker={'version':1,'old':_digest(old_raw),'new':_digest(raw)}
            atomic_bytes(folder/MIGRATION,_json(marker));atomic_bytes(new,raw)
            _finish_migration(folder)
        else:atomic_bytes(new,raw)
        if len(state)==2:state_path.unlink(missing_ok=True)
    if isinstance(data,Record):data.last_saved_bytes=len(raw);data.stored_compact=True
    return new

def archive_name(archive):
    names=archive.namelist();found=[name for name in NAMES if name in names]
    if any(names.count(name)>1 for name in found):raise ValueError('duplicate archive manifests')
    if len(found)>1:raise ValueError('ambiguous archive manifests')
    return found[0] if found else None

def load_archive(archive,options=None):
    name=archive_name(archive)
    if name is None:raise FileNotFoundError('archive has no manifest')
    _,limit=_settings(options)
    if archive.getinfo(name).file_size>limit:raise ValueError('ZIP manifest exceeds size limit')
    return decode(archive.read(name),options)

def compact_tree(root,options=None,dry_run=False,ids=None):
    from .integrity import output_lock
    from contextlib import nullcontext
    root=Path(root)
    if not root.is_dir() or root.is_symlink():raise ValueError('download directory does not exist or is linked')
    # Use the same root lock as the original download/check/rename entry points.
    with (nullcontext() if dry_run else output_lock(root)):
        return _compact_tree(root,options,dry_run,ids)


def _compact_tree(root,options,dry_run,ids,folders=None,skip_current=False,progress=None):
    from .naming import gallery_directories
    rows=[]
    folders=[root]+list(gallery_directories(root,options)) if folders is None else folders
    for number,folder in enumerate(folders):
        if progress:progress.update('读取/精简清单',number,len(folders))
        try:
            if not exists(folder):continue
            file=path(folder);data=load(folder,options)
            if ids and str(data['gid']) not in ids:continue
            if data.get('pending_original_commits') or data.get('cleanup',{}).get('pending') or any((folder/name).exists() for name in ('.xeh-name-migration.json','.xeh-original-commit.json','.xeh-quality-commit.json',STATE)):
                rows.append(dict(gid=data['gid'],status='deferred',reason='unfinished gallery transaction'));continue
            if skip_current and file.name==NAME and getattr(data,'stored_compact',False):
                if (folder/MIGRATION).exists():
                    # path/load verified both hashes. Keep the published snapshot,
                    # only finish deletion of its matching old snapshot and marker.
                    size=file.stat().st_size
                    _finish_migration(folder)
                    rows.append(dict(gid=data['gid'],status='passed',before_bytes=size,after_bytes=size,recovered=True))
                else:rows.append(dict(gid=data['gid'],status='unchanged'))
                continue
            before=file.stat().st_size
            if dry_run:after=len(encode(data,options))
            else:
                save(folder,data,options);after=data.last_saved_bytes
            rows.append(dict(gid=data['gid'],status='preview' if dry_run else 'passed',before_bytes=before,after_bytes=after))
        # A structurally damaged record must not abort unrelated galleries.
        except (ValueError,OSError,KeyError,TypeError,AttributeError,IndexError,RecursionError) as exc:rows.append(dict(status='failed',path=str(folder),error=str(exc)))
    return rows


AUTO_MARKER='manifest-auto.json'


def _automatic_folders(root,options):
    """Enumerate manifest names, excluding private payloads and runtime history."""
    from .gallery_roots import allowed
    from .batch_index import discoverable, linked
    folders=[];errors=[]
    runtime=options.get('runtime_dir')
    excluded=os.path.normcase(os.path.abspath(runtime)) if runtime else None
    def error(exc):errors.append(dict(status='failed',path=str(exc.filename or root),error=str(exc)))
    for base,dirs,files in os.walk(root,followlinks=False,onerror=error):
        dirs[:]=[name for name in dirs if allowed(Path(base)/name,options) and discoverable(Path(base)/name,options) and not linked(Path(base)/name) and os.path.normcase(os.path.abspath(Path(base)/name))!=excluded]
        if any(name in files for name in NAMES):folders.append(Path(base))
    return folders,errors


def automatic(root,options,log):
    """Startup-only metadata pass. Caller holds the original download root lock."""
    from .configuration import resolve
    from .filesystem_progress import StageProgress
    options=resolve(options)
    if not options['manifest_auto_compact']:return dict(status='disabled')
    root=Path(root);identity=os.path.normcase(os.path.abspath(root));marker=None
    directory=options.get('run_directory')
    if directory:
        from .run_history import _owned
        directory=Path(directory)
        if _owned(directory,directory.parent):
            work=directory/'work'
            if work.is_symlink() or (hasattr(work,'is_junction') and work.is_junction()):raise ValueError('linked automatic manifest work directory')
            marker=work/('manifest-finished.json' if options.get('finished_dir') and root==Path(options['finished_dir']) else AUTO_MARKER)
            if marker.is_symlink():marker=None
            try:
                previous=json.loads(marker.read_text(encoding='utf-8'))
                if previous.get('version')==1 and previous.get('root')==identity:
                    return dict(status='already-checked')
                marker=None  # Preserve an unrecognized work file, never overwrite it.
            except FileNotFoundError:pass
            except (ValueError,OSError,TypeError,AttributeError):marker=None
    log.stage('启动检查：精简已有画廊 Manifest（仅元数据）')
    with StageProgress(log,'启动清单检查',interval=options['verify_progress_interval_seconds']) as progress:
        progress.update('扫描已有目录')
        folders,errors=_automatic_folders(root,options)
        rows=_compact_tree(root,options,False,None,folders=folders,skip_current=True,progress=progress)+errors
        progress.update('检查完成',len(folders),len(folders))
    counts={status:sum(row['status']==status for row in rows) for status in ('passed','unchanged','deferred','failed')}
    for row in rows:
        if row.get('recovered'):log.info('恢复 Manifest 迁移 [GID:%s]：保留已发布精简清单，完成旧快照清理。',row['gid'])
        elif row['status']=='passed':log.info('自动精简 Manifest [GID:%s]：%d -> %d 字节',row['gid'],row['before_bytes'],row['after_bytes'])
        elif row['status']=='deferred':log.warning('自动精简延期 [GID:%s]：存在未完成事务，留给原流程恢复。',row['gid'])
        elif row['status']=='failed':log.warning('自动精简未完成，原文件保留：%s | %s',row.get('path',''),row['error'])
    summary=dict(status='checked',**counts)
    log.info('启动清单检查完成：已精简 %d，已是精简格式 %d，延期 %d，需处理 %d；未读取图片。',counts['passed'],counts['unchanged'],counts['deferred'],counts['failed'])
    if marker:
        try:atomic_bytes(marker,_json(dict(version=1,root=identity,summary=summary)))
        except OSError as exc:log.warning('本轮清单检查标记未保存：%s；旧逐 URL 模式可能重复检查。',exc)
    return summary
