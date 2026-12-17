"""Gallery metadata and configurable naming. No HTTP or image reads."""
from functools import lru_cache
import html
import json
from . import manifest as manifests
import os
from pathlib import Path, PureWindowsPath
import re
from string import Formatter
from threading import RLock
import unicodedata

from .configuration import defaults as config_defaults
_NAMING_KEYS=('gallery_name','gallery_name_conflict','name_list_separator','name_max_values','name_aliases_file','name_truncate','name_truncate_mode','dir_name_max_utf8_bytes','file_name_max_utf8_bytes','path_max_utf16_units','smb_dir_name_max_utf8_bytes','directory_name_auto_retry')
DEFAULTS={key:config_defaults()[key] for key in _NAMING_KEYS}
CATEGORIES = {'doujinshi':'DJ', 'manga':'MG', 'artist cg':'ACG', 'game cg':'GCG',
    'misc':'MISC', 'non-h':'NH', 'western':'WEST', 'image set':'SET',
    'cosplay':'COS', 'asian porn':'ASIAN'}
NAMESPACES = ('artist','group','parody','character','language','cosplayer',
    'location','female','male','mixed','other','reclass','temp')
FIELDS = set(NAMESPACES) | {'id','title','title_main','title_jpn','title_clean',
    'title_enriched','compact_meta','artist_count','total','uploader','category',
    'posted','tags'}
_index_lock = RLock()
_indexes = {}


def settings(options=None):
    result = dict(DEFAULTS)
    result.update({k:v for k,v in (options or {}).items() if k in DEFAULTS})
    if result['gallery_name_conflict'] not in ('error','suffix-id'):
        raise ValueError('gallery-name-conflict must be error or suffix-id')
    if result['name_truncate_mode'] not in ('prefix','keep-id'):
        raise ValueError('name-truncate-mode must be prefix or keep-id')
    if type(result['name_truncate']) is not bool:
        raise ValueError('name-truncate must be a boolean')
    for key in ('name_max_values','dir_name_max_utf8_bytes','file_name_max_utf8_bytes','path_max_utf16_units'):
        if type(result[key]) is not int or result[key] < (0 if key == 'name_max_values' else 32):
            raise ValueError('%s has an invalid limit' % key)
    if not isinstance(result['name_list_separator'],str) or not result['name_list_separator']:
        raise ValueError('name-list-separator must not be empty')
    limit = result['smb_dir_name_max_utf8_bytes']
    if limit is not None and (type(limit) is not int or limit < 32):
        raise ValueError('smb-dir-name-max-utf8-bytes must be None or an integer >= 32')
    if type(result['directory_name_auto_retry']) is not bool:
        raise ValueError('directory-name-auto-retry must be a boolean')
    rule = result['gallery_name']
    if not isinstance(rule,str) or not rule.strip(): raise ValueError('gallery-name must not be empty')
    win = PureWindowsPath(rule)
    if win.drive or rule.startswith(('/', '\\')):
        raise ValueError('gallery-name must be a relative path')
    for part in rule.replace('\\','/').split('/'):
        if part.strip() in ('','.', '..'): raise ValueError('invalid gallery-name path component')
    for literal, field, spec, conversion in Formatter().parse(rule):
        if field is not None and (field not in FIELDS or spec or conversion):
            raise ValueError('unsupported gallery-name field: %s' % field)
    if result['name_aliases_file']:
        aliases(result['name_aliases_file'])
    return result


def aliases(path):
    if not path: return {}
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(data,dict): raise ValueError('naming aliases must be an object')
    for namespace, values in data.items():
        if not isinstance(values,dict): raise ValueError('naming alias namespace must be an object')
        for key, names in values.items():
            if not isinstance(names,list) or any(not isinstance(v,str) or not v.strip() for v in names):
                raise ValueError('naming aliases must contain lists of nonempty strings')
    return data


def _text(value):
    return html.unescape(re.sub('<[^>]*>', '', value)).strip()


def parse_page_metadata(body):
    """Use anchor IDs; supports both old and numeric-prefix toggle_tagmenu handlers."""
    tags = []
    for key, label in re.findall(r'<a\b[^>]*\bid=["\x27]ta_([^"\x27]+)["\x27][^>]*>(.*?)</a>',body,re.S):
        namespace, sep, raw = html.unescape(key).partition(':')
        if not sep: namespace, raw = 'temp', namespace
        tags.append(namespace + ':' + (_text(label) or raw.replace('_',' ')))
    if not tags:
        tags = [html.unescape(v) for v in re.findall(r"toggle_tagmenu\((?:\d+\s*,\s*)?'([^']+)'",body)]
    def div(identifier):
        match = re.search(r'<div\b[^>]*\bid=["\x27]'+identifier+r'["\x27][^>]*>(.*?)</div>',body,re.S)
        return _text(match.group(1)) if match else ''
    posted = re.search(r'Posted:</td>\s*<td[^>]*>(.*?)</td>',body,re.S)
    return dict(tags=tags, category=div('gdc').lower(), uploader=div('gdn'),
                posted=_text(posted.group(1)) if posted else '')


def tag_lists(meta):
    result = {}
    raw = meta.get('tags', []) or []
    if isinstance(raw,dict):
        entries = [str(k)+':'+str(v) for k, values in raw.items() for v in values]
    else: entries = raw
    for entry in entries:
        if not isinstance(entry,str): continue
        ns, sep, value = entry.partition(':')
        if not sep: ns, value = 'temp', ns
        result.setdefault(ns,[]).append(value)
    for ns, values in result.items():
        unique = {}
        for value in values:
            unique.setdefault(unicodedata.normalize('NFKC',value).casefold(), value)
        result[ns] = sorted(unique.values(),key=lambda v: unicodedata.normalize('NFKC',v).casefold())
    return result


def _contains(title, value):
    title = unicodedata.normalize('NFKC',title).casefold()
    value = unicodedata.normalize('NFKC',value).casefold()
    return bool(re.search(r'(?<![a-z0-9])'+re.escape(value)+r'(?![a-z0-9])',title))


def _represented(title, ns, value, alias_map):
    return any(_contains(title,name) for name in [value]+alias_map.get(ns,{}).get(value,[]))


def _display(values, opts, namespace=''):
    count, maximum = len(values), opts['name_max_values']
    shown = values[:maximum] if maximum else values
    result = opts['name_list_separator'].join(shown)
    if maximum and count > maximum:
        result += ' 等%d%s' % (count,'人' if namespace in ('artist','cosplayer') else '项')
    return result


def metadata(meta, gid, url=''):
    return dict(gid=str(gid),url=url,title_main=meta.get('gnname',meta.get('title','')),
        title_jpn=meta.get('gjname',meta.get('japanese_title','')),
        title_selected=meta.get('title',''),total=meta.get('total',0),
        tags=tag_lists(meta),tags_raw=meta.get('tags',[]), category=meta.get('category',''),
        posted=meta.get('posted',''),uploader=meta.get('uploader',''))


def values(meta, options=None):
    opts = settings(options); alias_map = aliases(opts['name_aliases_file'])
    gid = str(meta['gid']); tags = tag_lists(meta)
    title = meta.get('title') or meta.get('gjname') or meta.get('gnname') or 'gallery-'+gid
    prefix = re.match(r'^\s*\[([^\]]+)\]\s*',title)
    unresolved, missing = [], []
    for ns in ('group','artist'):
        for value in tags.get(ns,[]):
            if _represented(title,ns,value,alias_map): continue
            # An unidentified leading credit may be the native-script name of this tag.
            # Preserve it and record ambiguity; never guess an alias or duplicate it.
            if prefix and not any(_represented(prefix.group(1),n,v,alias_map)
                    for n in ('group','artist') for v in tags.get(n,[])):
                unresolved.append(ns+':'+value)
            else: missing.append((ns,value))
    enriched = ('['+_display([v for ns,v in missing],opts,'artist')+'] ' if missing else '')+title
    parts = [gid,CATEGORIES.get(meta.get('category','').lower(),meta.get('category','').lower())]
    language = tags.get('language',[])
    has_chinese = bool(re.search(r'中国翻[訳译]|中國翻[譯訳]|中[国國]語翻[譯訳]|中文|[简簡繁]体|繁體',title))
    has_japanese = bool(re.search(r'日本[語语]|日文',title))
    lang = []
    for value in language:
        if value in ('translated','rewrite'): continue
        if value == 'chinese' and has_chinese: continue
        if value == 'japanese' and has_japanese: continue
        if _represented(title,'language',value,alias_map): continue
        lang.append({'chinese':'zh','japanese':'ja','english':'en','korean':'ko'}.get(value,value))
    if lang:
        parts.append(_display(lang,opts)+('-tr' if 'translated' in language else ''))
    elif 'translated' in language and not has_chinese and not _contains(title,'translated'):
        parts.append('tr')
    if 'rewrite' in language and not _contains(title,'rewrite'): parts.append('rewrite')
    parodies = [v for v in tags.get('parody',[]) if not _represented(title,'parody',v,alias_map)]
    if parodies: parts.append(_display(['orig' if v == 'original' else v for v in parodies],opts))
    parts.append('%sp' % meta.get('total',0))
    fields = {ns:_display(tags.get(ns,[]),opts,ns) for ns in NAMESPACES}
    cleaned = title
    if prefix and any(_represented(prefix.group(1),ns,v,alias_map) for ns in ('group','artist') for v in tags.get(ns,[])):
        cleaned = title[prefix.end():].strip() or title
    fields.update(id=gid,title=title,title_main=meta.get('gnname',title),
        title_jpn=meta.get('gjname') or meta.get('japanese_title') or meta.get('gnname') or title,
        title_clean=cleaned,title_enriched=enriched,compact_meta=' '.join('['+p+']' for p in parts if p),
        artist_count=str(len(tags.get('artist',[]))),total=str(meta.get('total',0)),
        uploader=meta.get('uploader',''),category=meta.get('category',''),posted=meta.get('posted',''),
        tags=_display([ns+':'+v for ns,vs in sorted(tags.items()) for v in vs],opts))
    return fields, unresolved


def safe_component(value, legacy=False):
    from .util import legalpath
    value = legalpath(str(value)) if legacy else re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_',str(value))
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', value).rstrip(' .')
    if value in ('.','..'): raise ValueError('invalid name component')
    if re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',value): value = '_'+value
    return value


def units(value): return len(value.encode('utf-16-le'))//2


def _prefix(value, byte_budget, unit_budget):
    result=[]; b=u=0
    for char in value:
        cb,cu=len(char.encode('utf-8')),units(char)
        if b+cb>byte_budget or u+cu>unit_budget:break
        result.append(char);b+=cb;u+=cu
    while result and (unicodedata.combining(result[-1]) or result[-1] == '\u200d'):
        result.pop()
    return ''.join(result).rstrip(' .')


def fit_name(name, parent, options=None, gid='', extension='', reserve=0, protected=''):
    opts = settings(options)
    byte_limit = opts['file_name_max_utf8_bytes' if extension else 'dir_name_max_utf8_bytes']
    if not extension: byte_limit = min(byte_limit, opts['file_name_max_utf8_bytes'] - 8)  # same-name .zip.tmp
    unit_limit = opts['path_max_utf16_units'] - units(str(Path(parent).absolute())) - 1 - reserve
    if unit_limit < 1: raise ValueError('download root leaves no filename path budget')
    if len(name.encode('utf-8'))<=byte_limit and units(name)<=unit_limit: return name
    if not opts['name_truncate']:
        raise ValueError('name exceeds configured byte/path limit; enable --name-truncate or shorten naming rule')
    stem = name[:-len(extension)] if extension else name
    tail = ''
    if gid and opts['name_truncate_mode']=='keep-id':
        tail = protected if protected and stem.endswith(protected) else ' ['+str(gid)+']'
        if stem.endswith(tail):stem=stem[:-len(tail)].rstrip()
    suffix = '…'+tail+extension
    available_bytes=byte_limit-len(suffix.encode('utf-8')); available_units=unit_limit-units(suffix)
    if available_bytes<1 or available_units<1:
        # Keep the gallery identity even when the full compact metadata cannot fit.
        suffix='…'+(' ['+str(gid)+']' if tail else '')+extension
        available_bytes=byte_limit-len(suffix.encode('utf-8')); available_units=unit_limit-units(suffix)
    head=_prefix(stem,available_bytes,available_units)
    if not head: raise ValueError('name budget cannot accommodate identity/extension')
    return head+suffix


def file_name(name, parent, options=None, gid='', collision=''):
    """Keep extension and collision discriminator inside the same byte/path budget."""
    name=safe_component(Path(str(name).replace('\\','/')).name,legacy=True)
    ext=Path(name).suffix
    if collision:name=name[:-len(ext)]+collision+ext if ext else name+collision
    protected=collision
    # Filename collision suffix is protected independently of gallery-ID mode.
    if collision:
        opts=settings(options);opts['name_truncate_mode']='keep-id'
        result=fit_name(name,parent,opts,collision.strip(' -[]') or gid,ext,reserve=0,protected=collision)
    else:result=fit_name(name,parent,options,'',ext,reserve=0)
    return result


def _title_variants(raw, languages, parodies, alias_map):
    """Yield increasingly compact forms. Never treat arbitrary brackets as credits."""
    yield raw
    body = raw
    if 'chinese' in languages and 'translated' in languages:
        body = re.sub(r'\s*\[(?:中国翻[訳译]|中國翻[譯訳])\](?=\s*(?:\[|$))', '', body).strip()
        if body and body != raw:
            yield body
        if not body:
            return

    # A conventional leading [circle (artist)] is separable. [Pixiv],
    # [AI Generated], unknown credits and parentheses in the title are not.
    event = r'(?:\(C\d{1,3}\)|\(COMIC1[☆★]?\d+\)|\(サンクリ[^()]*\))\s*'
    match = re.fullmatch(r'(' + event + r')?\[([^\[\]()]+?)\s+\(([^()\[\]]+)\)\]\s+(.+)', body)
    if match:
        compact = (match[1] or '') + '[' + match[3] + '] ' + match[4]
        if len(compact.encode()) < len(body.encode()):
            body = compact
            yield body
    shorter = re.sub('^' + event, '', body).strip()
    if shorter and shorter != body:
        body = shorter
        yield body
    # Remove a trailing work annotation only with an exact tag/alias match.
    match = re.fullmatch(r'(.+?)\s+\(([^()]+)\)', body)
    if match:
        annotation = unicodedata.normalize('NFKC',match[2]).casefold()
        if any(unicodedata.normalize('NFKC',v).casefold()==annotation
               for tag in parodies for v in [tag]+alias_map.get('parody', {}).get(tag, [])):
            yield match[1]


def title_first_name(name,title,suffix,parent,opts,gid,category,total,reserve,meta=None,details=None):
    if not opts['name_truncate'] or opts['name_truncate_mode']!='keep-id':
        return fit_name(name,parent,opts,gid,reserve=reserve,protected=suffix)
    byte_limit=min(opts['dir_name_max_utf8_bytes'],opts['file_name_max_utf8_bytes']-8)
    unit_limit=opts['path_max_utf16_units']-units(str(Path(parent).absolute()))-1-reserve
    fits=lambda value:len(value.encode('utf-8'))<=byte_limit and units(value)<=unit_limit
    if fits(name) and not opts.get('_omit_extras'):return name
    meta=meta or {};tags=tag_lists(meta);alias_map=aliases(opts['name_aliases_file'])
    raw=safe_component(meta.get('title') or title,legacy=True)
    # Reconstruct only the supplemental credits. Keep the native prefix
    # inside the original title, even if its alias is known.
    credits = []
    if title != raw and title.endswith(raw):
        for ns in ('group', 'artist'):
            for value in tags.get(ns, []):
                if not _represented(raw, ns, value, alias_map):
                    clean = safe_component(value, legacy=True)
                    if clean and clean not in credits:
                        credits.append(clean)
    languages=tags.get('language',[])
    codes=[{'chinese':'zh','japanese':'ja','english':'en','korean':'ko'}.get(v,v) for v in languages if v not in ('translated','rewrite')]
    language=safe_component(opts['name_list_separator'].join(codes),legacy=True)
    if 'translated' in languages:language+=('-tr' if language else 'tr')
    if 'rewrite' in languages:language+=('-rewrite' if language else 'rewrite')
    if not codes and re.search(r'\[(?:中国翻[訳译]|中國翻[譯訳])\]',raw):
        language='zh-tr'
        languages=['chinese','translated']
    def represented(value):
        if not language:return True
        known=[v for v in languages if v not in ('translated','rewrite')]
        if not known:return False
        def one(v):
            if v=='chinese':return bool(re.search(r'中国翻[訳译]|中國翻[譯訳]|中[国國]語翻[譯訳]|中文|[简簡繁]体|繁體',value)) or _represented(value,'language',v,alias_map)
            if v=='japanese':return bool(re.search(r'日本[語语]|日文',value)) or _represented(value,'language',v,alias_map)
            return _represented(value,'language',v,alias_map)
        return all(one(v) for v in known) and ('translated' not in languages or bool(re.search(r'翻[訳译譯]|translated',value,re.I))) and ('rewrite' not in languages or _contains(value,'rewrite'))
    def compose(body,credit='',parody='',force_language=False):
        lang=language if force_language or not represented(body) else ''
        return (('['+credit+'] ') if credit else '')+body+' '+' '.join('['+str(v)+']' for v in (gid,category,lang,parody,str(total)+'p') if v)

    originals = tags.get('parody', [])
    core = raw
    for core in _title_variants(raw, languages, originals, alias_map):
        if fits(compose(core)):
            break
    else:
        tail = compose('', force_language=True)
        core = _prefix(core, byte_limit-len(tail.encode())-3, unit_limit-units(tail)-1)
        if not core:
            raise ValueError('name budget cannot preserve title, identity, category, language and pages')
        core += '…'

    def pack(values,render):
        if opts.get('_omit_extras'):
            return ''
        best = ''
        for count in range(1, min(opts['name_max_values'] or len(values),len(values))+1):
            candidate = safe_component(opts['name_list_separator'].join(values[:count]), legacy=True)
            if count<len(values):
                candidate+=' +%d'%(len(values)-count)
            if fits(render(candidate)):
                best=candidate
        return best

    # Add back whole fields in priority order, so a shorter credit list can
    # free space for a previously omitted parody. Never clip a single tag.
    credit=pack(credits,lambda value:compose(core,value))
    parodies=[v for v in originals if v!='original' and not _represented(core,'parody',v,alias_map)]
    parody=pack(parodies,lambda value:compose(core,credit,value))
    if 'original' in originals and not opts.get('_omit_extras') and not _represented(core,'parody','original',alias_map):
        with_orig=pack(['orig' if v=='original' else v for v in originals
                        if not _represented(core,'parody',v,alias_map)],lambda value:compose(core,credit,value))
        if with_orig and (not parodies or not re.search(r' \+\d+$',with_orig)):
            parody=with_orig
    result=compose(core,credit,parody)
    if not fits(result):raise ValueError('structured gallery name exceeded budget')
    if details is not None:
        details.update(policy='field-budget-v3',utf8_bytes=len(result.encode('utf-8')),utf16_units=units(result),byte_budget=byte_limit,unit_budget=unit_limit,
            displayed=dict(title=core,credits=credit,language='' if represented(core) else language,parody=parody),
            complete=dict(title=raw,credits=credits,language=languages,parody=originals))
    return result


@lru_cache(maxsize=32)
def _remote_drive(drive):
    if os.name != 'nt':
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(drive + '\\') == 4


def is_smb_path(path):
    drive = PureWindowsPath(path).drive
    if drive.startswith('\\\\?\\'):
        drive = drive[4:]
        if drive.upper().startswith('UNC\\'):
            return True
    return drive.startswith('\\\\') or (bool(drive) and _remote_drive(drive.upper()))


def smb_limit(root, opts):
    limit = opts.get('smb_dir_name_max_utf8_bytes')
    return limit if limit is not None and is_smb_path(root) else None



def gallery_path(root, meta, options=None, collision=False, *, omit_extras=False):
    opts=settings(options); fields, unresolved=values(meta,opts)
    limit = smb_limit(root, opts)
    if limit is not None:
        opts['dir_name_max_utf8_bytes'] = min(opts['dir_name_max_utf8_bytes'],limit)
    opts['_omit_extras'] = omit_extras
    rule=opts['gallery_name']
    def optional(match):
        content=match.group(1);names=re.findall(r'\{([a-z_]+)\}',content)
        if len(names)!=1:raise ValueError('optional naming segments require exactly one field')
        return content if fields[names[0]] else ''
    rule=re.sub(r'\[([^\[\]]*\{[a-z_]+\}[^\[\]]*)\]',optional,rule)
    # Sanitize values before substitution so tag text never creates directories.
    safe={k:safe_component(v,legacy=True) for k,v in fields.items()}
    rendered=rule.format_map(safe).replace('\\','/')
    parts=rendered.split('/')
    if any(p.strip() in ('.','..') for p in parts):raise ValueError('invalid rendered name path')
    parent=Path(root).resolve(); full=[];fitting={}
    for index,part in enumerate(parts):
        name=safe_component(part,legacy=True)
        if not name:
            raw=opts['gallery_name'].replace('\\','/').split('/')[index]
            name='未知作者' if '{artist}' in raw else '未知系列' if '{parody}' in raw else 'gallery-'+str(meta['gid'])
        final=index==len(parts)-1
        if final and collision:name+=' ['+str(meta['gid'])+']'
        protected=safe['compact_meta'] if final and not collision and name.endswith(safe['compact_meta']) else ''
        if final and collision:protected=' ['+str(meta['gid'])+']'
        reserve=64+16*(len(parts)-1-index)
        if final and protected and '{title_enriched}' in opts['gallery_name'] and '{compact_meta}' in opts['gallery_name'] and not collision:
            title=name[:-len(protected)].rstrip()
            category=CATEGORIES.get(meta.get('category','').lower(),meta.get('category','').lower())
            fitted=title_first_name(name,title,protected,parent,opts,str(meta['gid']),category,meta.get('total',0),reserve,meta,fitting)
        else:fitted=fit_name(name,parent,opts,str(meta['gid']) if final else '',reserve=reserve,protected=protected)
        full.append(name);parent=parent/fitted
    if not parent.resolve().is_relative_to(Path(root).resolve()):raise ValueError('gallery name escapes output root')
    decision=dict(template=opts['gallery_name'],full_relative='/'.join(full),relative=str(parent.relative_to(Path(root).resolve())),
        truncated='/'.join(full)!=parent.relative_to(Path(root).resolve()).as_posix(),unresolved_credit_tags=unresolved,field_budget=fitting)
    return parent,decision


def retry_paths(root, meta, options, initial):
    """Only propose names here. The foreground owns all mkdir operations."""
    opts = settings(options)
    if not opts['name_truncate'] or not opts['directory_name_auto_retry']:
        return
    seen = {Path(initial)}
    maximum = min(opts['dir_name_max_utf8_bytes'], smb_limit(root, opts) or opts['dir_name_max_utf8_bytes'])
    for limit in dict.fromkeys([maximum] + [v for v in (200,180,150) if v < maximum]):
        try:
            path, decision = gallery_path(root, meta, dict(options, dir_name_max_utf8_bytes=limit),
                                          omit_extras=True)
        except ValueError:
            continue
        if path not in seen:
            seen.add(path)
            yield path, decision

    # Do not reuse arbitrary title text in the last candidate. Retain the
    # original folder grouping and protect the gallery ID from clipping.
    gid = str(meta['gid'])
    if not gid.isascii() or not gid.isdigit():
        return
    category = CATEGORIES.get(meta.get('category','').lower(), '')
    tags = tag_lists(meta)
    languages = tags.get('language', [])
    lang = [{'chinese':'zh','japanese':'ja','english':'en','korean':'ko'}.get(v,v)
            for v in languages if v not in ('translated','rewrite')]
    lang = safe_component('-'.join(lang))
    if not lang and re.search(r'\[(?:中国翻[訳译]|中國翻[譯訳])\]',meta.get('title','')):
        lang = 'zh'
        languages = ['chinese','translated']
    if 'translated' in languages:
        lang += '-tr' if lang else 'tr'
    if 'rewrite' in languages:
        lang += '-rewrite' if lang else 'rewrite'
    ending = ' '.join('['+value+']' for value in (gid,category,lang,str(int(meta['total']))+'p') if value)
    short = Path(initial).with_name('Gallery '+ending)
    if (short not in seen and len(short.name.encode()) <= min(maximum,opts['file_name_max_utf8_bytes']-8)
            and units(str(short))+64 <= opts['path_max_utf16_units']):
        yield short, dict(template=opts['gallery_name'],truncated=True,policy='safe-name',
                          relative=str(short.relative_to(Path(root).resolve())))



def gallery_directories(root, options=None):
    """Skip private caches, test artifacts and symlinks while supporting grouping folders."""
    from .gallery_roots import allowed
    from .batch_index import discoverable
    root=Path(root)
    for base, dirs, files in os.walk(root,followlinks=False):
        dirs[:]=[d for d in dirs if allowed(Path(base)/d, options) and discoverable(Path(base)/d, options) and not (Path(base)/d).is_symlink()
                 and not getattr(Path(base)/d, 'is_junction', lambda: False)()]
        if Path(base)!=root:yield Path(base)


def manifest_paths(root, options=None):
    return [manifests.path(folder) for folder in gallery_directories(root, options) if manifests.exists(folder)]


def invalidate_index(root):
    with _index_lock:_indexes.pop(str(Path(root).resolve()),None)


def find_id(root,gid,options=None):
    root=Path(root).resolve();key=str(root)
    with _index_lock:
        record=_indexes.get(key)
        if record:
            try:unchanged=all(path.stat().st_mtime_ns==mtime for path,mtime in record[0])
            except OSError:unchanged=False
        else:unchanged=False
        if not unchanged:
            dirs=[root]+list(gallery_directories(root));mapping={}
            for folder in dirs[1:]:
                manifest=manifests.path(folder)
                if not manifest.is_file():continue
                try:
                    data=manifests.load(manifest,options)
                    mapping.setdefault(str(data['gid']),[]).append(folder)
                except (ValueError,KeyError,TypeError):continue
            record=([(p,p.stat().st_mtime_ns) for p in dirs],mapping);_indexes[key]=record
        matches=record[1].get(str(gid),[])
        # Revalidate identity: metadata may have been replaced without a directory change.
        valid=[]
        for folder in matches:
            try:
                if str(manifests.load(folder,options)['gid'])==str(gid):valid.append(folder)
            except (OSError,ValueError,KeyError,TypeError):pass
        if len(valid)!=len(matches):invalidate_index(root);return find_id(root,gid,options)
        if len(valid)>1:raise ValueError('multiple directories for gallery ID; resolve manually')
        return valid[0] if valid else None
