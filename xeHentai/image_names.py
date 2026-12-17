"""Page-identity image names and resumable, local-only manifest migrations.

Callers hold the existing output lock. Nothing here fetches remote metadata/images.
"""
import json
from . import manifest as manifests
import os
from pathlib import Path
import re
import unicodedata
import uuid
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from .filesystem_progress import stage
_trusted_base=ContextVar("xeh_rename_base",default=None)

@contextmanager
def _trusted_directory(folder):
    folder=Path(folder)
    if folder.is_symlink():raise ValueError("rename refuses linked gallery")
    resolved=folder.resolve()
    token=_trusted_base.set(resolved)
    try:yield
    finally:_trusted_base.reset(token)

from .integrity import MANIFEST, atomic_json, local_path, verify_manifest
from . import naming

JOURNAL = '.xeh-name-migration.json'
MODES = ('page', 'original', 'id-index-original')


def settings(options=None):
    from .configuration import resolve
    opts = resolve(options)
    mode = opts.get('image_name_mode')
    if mode is not None and mode not in MODES:
        raise ValueError('invalid image-name-mode')
    width = opts['image_index_width']
    if type(width) is not int or not 1 <= width <= 18:
        raise ValueError('image-index-width must be between 1 and 18')
    for key, default in (('check_image_names', False), ('rename_existing_images', True)):
        if type(opts.get(key, default)) is not bool:
            raise ValueError('%s must be a boolean' % key)
    if (mode is not None or opts['check_image_names']) and not opts['verify_images']:
        raise ValueError('explicit image naming/migration requires --verify-images True; legacy -r is still supported')
    return mode or ('original' if opts.get('rename_ori') else 'page'), width


def basename(value):
    return str(value).replace('\\', '/').rsplit('/', 1)[-1]


def source_name(item, gid, page):
    if item.get('source_name'):
        return item['source_name'], item.get('source_name_origin', 'remote')
    current = basename(item['file'])
    # Only strip our own exact gallery+page prefix, never arbitrary numeric text.
    match = re.fullmatch(re.escape(str(gid)) + r'_(\d+)_(.+)', current)
    if match and int(match[1]) == int(page):
        current = match[2]
    return current, 'local-fallback'


def render(folder, gid, page, total, original, extension, options=None):
    mode, configured_width = settings(options)
    width = max(configured_width, len(str(int(total))))
    if not str(gid).isascii() or not str(gid).isdigit() or not 1 <= int(page) <= int(total):
        raise ValueError('image name requires numeric gallery ID and a valid gallery page')
    extension = extension.lower()
    if not re.fullmatch(r'\.[a-z0-9]+', extension):
        raise ValueError('invalid image extension')
    original = naming.safe_component(basename(original), legacy=True)
    stem = Path(original).stem or 'image'
    if mode == 'page':
        return naming.file_name(str(page).zfill(width) + extension, folder, options)
    if mode == 'original':
        return naming.file_name(stem + extension, folder, options)
    prefix = '%s_%s_' % (gid, str(page).zfill(width))
    full = prefix + stem + extension
    opts = naming.settings(options)
    byte_limit = opts['file_name_max_utf8_bytes']
    unit_limit = opts['path_max_utf16_units'] - naming.units(str(Path(folder).absolute())) - 1
    if len(full.encode('utf-8')) <= byte_limit and naming.units(full) <= unit_limit:
        return full
    if not opts['name_truncate']:
        raise ValueError('image name exceeds configured byte/path limit; enable --name-truncate')
    tail = '…' + extension
    clipped = naming._prefix(stem, byte_limit-len((prefix+tail).encode('utf-8')),
                             unit_limit-naming.units(prefix+tail))
    if not clipped:
        raise ValueError('image name budget cannot preserve gallery ID, page index and extension')
    return prefix + clipped + tail


def _key(name):
    # Detect collisions even on a case-sensitive local disk before use on SMB/Windows.
    return unicodedata.normalize('NFC', str(name)).casefold()


def plan(folder, data, good, options=None, progress=None):
    from .configuration import resolve
    options=resolve(options);options["name_aliases_file"]=None # Tag aliases never affect image file names.
    rows = []
    for key, item in sorted(good.items(), key=lambda pair: int(pair[0])):
        if progress:progress.update('制定计划',len(rows),len(good))
        original, origin = source_name(item, data['gid'], key)
        name = render(folder, data['gid'], int(key), data['total'], original, Path(item['file']).suffix, options)
        rows.append(dict(page=key, before=item['file'], after=name,
                         source_name=original, source_name_origin=origin,
                         changed=item['file'] != name))
    return rows


def _cancel(session):
    if session._cancel.is_set():
        raise InterruptedError('image name migration cancelled')


def _flat(folder, relative):
    if not isinstance(relative, str) or not relative or '/' in relative or '\\' in relative or relative in ('.', '..'):
        raise ValueError('image migration requires flat file names')
    path = folder / relative
    base=_trusted_base.get()
    if base is not None and Path(os.path.abspath(folder)).is_relative_to(base):
        # Fresh lstat checks at mutation time; avoid repeatedly resolving the whole UNC path.
        for directory in dict.fromkeys((base,folder)):
            try:info=directory.lstat()
            except FileNotFoundError:
                if directory==base:raise
                continue
            if not stat.S_ISDIR(info.st_mode) or getattr(info,'st_file_attributes',0)&1024:raise ValueError('unsafe rename directory')
        try:info=path.lstat()
        except FileNotFoundError:return path
        if not stat.S_ISREG(info.st_mode) or getattr(info,'st_file_attributes',0)&1024:raise ValueError('rename refuses links/non-files')
        return path
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('image migration refuses symlinks and non-files: ' + str(path))
    local_path(folder, relative)
    return path


def _temporary(folder, relative):
    parts = Path(relative).parts
    if len(parts) != 2 or not re.fullmatch(r'\.xeh-rename-[a-f0-9]{32}', parts[0]) or not re.fullmatch(r'\d+\.tmp', parts[1]):
        raise ValueError('invalid image migration staging path')
    directory = folder / parts[0]
    trusted=_trusted_base.get() is not None and Path(os.path.abspath(folder))==_trusted_base.get()
    if directory.is_symlink() or (not trusted and local_path(folder, relative) != directory / parts[1]):
        raise ValueError('unsafe image migration staging path')
    return _flat(directory, parts[1])


def _move(source, target, info, session):
    _cancel(session)
    with session.runtime.io_lease(session.options,session._cancel):
        return _move_checked(source,target,info,session)


def _move_checked(source,target,info,session):
    # Fresh checks only at mutation boundaries; never copy image contents.
    for parent in dict.fromkeys((source.parent,target.parent)):
        value=parent.lstat()
        if not stat.S_ISDIR(value.st_mode) or getattr(value,'st_file_attributes',0)&1024:
            raise ValueError('unsafe rename directory')
    before=source.lstat()
    if not stat.S_ISREG(before.st_mode) or getattr(before,'st_file_attributes',0)&1024:
        raise ValueError('rename refuses linked/non-file source')
    baseline=info.get('validation',{}).get('signature')
    actual=[before.st_size,before.st_mtime_ns,before.st_ctime_ns,before.st_dev,before.st_ino]
    if baseline and actual!=baseline:raise ValueError('image changed before rename')
    from .file_ops import rename_no_replace
    rename_no_replace(source,target)
    from .check_engine import signature
    after=signature(target)
    if [actual[i] for i in (0,1,3,4)]!=[after[i] for i in (0,1,3,4)]:
        raise ValueError('image identity changed during rename')
    session.remember(target,info,stamp=after)
    session.retire_path(source)


def recover(folder, data, session, log):
    if not (Path(folder)/JOURNAL).exists():return False
    with _trusted_directory(folder),stage(session,log,'图片改名',len(data.get('pages',{}))) as progress:
        progress.update('恢复/验证事务',0)
        return _recover(folder,data,session,log)


def _recover(folder, data, session, log):
    """Finish a saved transaction, even if inspection/migration was since disabled."""
    folder = Path(folder)
    path = folder / JOURNAL
    if not path.exists():
        return False
    journal = json.loads(path.read_text(encoding='utf-8'))
    if journal.get('version')==2:
        return _recover_direct(folder,data,session,log,journal)
    if journal.get('version') != 1 or str(journal.get('gid')) != str(data['gid']) or journal.get('phase') not in ('stage', 'commit'):
        raise ValueError('invalid image migration journal')
    entries = journal['entries']
    progress=session._filesystem_progress
    progress.update('事务预检',0,len(entries))
    if not isinstance(entries, list) or not entries:
        raise ValueError('empty image migration journal')
    for field in ('page', 'before', 'after', 'temporary'):
        values = [_key(entry[field]) for entry in entries]
        if len(values) != len(set(values)):
            raise ValueError('duplicate image migration ' + field)
    for entry in entries:
        if entry['page'] not in data['pages'] or not entry['info'].get('sha256'):
            raise ValueError('image migration page/baseline missing')
        if data['pages'][entry['page']]['file'] not in (entry['before'], entry['after']):
            raise ValueError('image migration no longer matches manifest')
        _flat(folder, entry['before']); _flat(folder, entry['after']); _temporary(folder, entry['temporary'])
    log.info('执行/恢复本地图片重命名 [GID:%s]：%d 个文件', data['gid'], len(entries))
    if journal['phase'] == 'stage':
        progress.update('批量核验暂存源',0,len(entries))
        jobs=[]
        for entry in entries:
            before=_flat(folder,entry['before']);temporary=_temporary(folder,entry['temporary'])
            jobs.append((before if before.exists() else temporary,entry['info']))
        session.check_many(jobs)
        for number,entry in enumerate(entries):
            progress.update('移入暂存',number,len(entries))
            _cancel(session)
            before = _flat(folder, entry['before'])
            temporary = _temporary(folder, entry['temporary'])
            if before.exists() == temporary.exists():
                raise ValueError('ambiguous or missing image migration source: ' + entry['before'])
            current = before if before.exists() else temporary
            info = session.inspect(current, entry['info'])
            if info['sha256'] != entry['info']['sha256']:
                raise ValueError('image changed during migration: ' + str(current))
            if current == before:
                _move(before, temporary, info, session)
        journal['phase'] = 'commit'
        atomic_json(path, journal)
    progress.update('批量核验提交文件',0,len(entries))
    jobs=[]
    for entry in entries:
        temporary=_temporary(folder,entry['temporary']);target=_flat(folder,entry['after'])
        jobs.append((temporary if temporary.exists() else target,entry['info']))
    session.check_many(jobs)
    for number,entry in enumerate(entries):
        progress.update('提交名称',number,len(entries))
        _cancel(session)
        temporary = _temporary(folder, entry['temporary'])
        target = _flat(folder, entry['after'])
        if temporary.exists() == target.exists():
            raise ValueError('ambiguous or missing image migration target: ' + entry['after'])
        current = temporary if temporary.exists() else target
        info = session.inspect(current, entry['info'])
        if info['sha256'] != entry['info']['sha256']:
            raise ValueError('image changed during migration: ' + str(current))
        if current == temporary:
            _move(temporary, target, info, session)
        item = data['pages'][entry['page']]
        item.update(session.remember(target, info), file=entry['after'],
                    source_name=entry['source_name'], source_name_origin=entry['source_name_origin'])
        if item.get('original_retention')=='same-as-final':item['original']=entry['after']
        data.setdefault('known_files', {})[entry['page']] = entry['after']
        getattr(log, 'detail', log.info)('图片重命名：%s -> %s', entry['before'], entry['after'])
    progress.update('写入清单/清理事务',len(entries),len(entries))
    atomic_json(folder / MANIFEST, data)
    session.flush_cache()
    # Remove empty private directories before journal: cleanup interrupted here is repeatable.
    for directory in {str(Path(entry['temporary']).parent) for entry in entries}:
        if (folder / directory).exists():
            (folder / directory).rmdir()
    path.unlink()
    log.info('本地图片重命名完成：%d 个文件', len(entries))
    return True


def _recover_direct(folder,data,session,log,journal):
    entries=journal.get('entries');progress=session._filesystem_progress
    if str(journal.get('gid'))!=str(data['gid']) or journal.get('phase')!='direct' or not isinstance(entries,list) or not entries:
        raise ValueError('invalid direct rename journal')
    for field in ('page','before','after'):
        values=[_key(e[field]) for e in entries]
        if len(set(values))!=len(values):raise ValueError('duplicate direct rename '+field)
    if {_key(e['before']) for e in entries}&{_key(e['after']) for e in entries}:
        raise ValueError('direct rename has dependent targets')
    with os.scandir(folder) as it:inventory={e.name:e for e in it}
    current={};progress.update('直接改名预检',0,len(entries))
    for e in entries:
        if e['page'] not in data['pages'] or not e['info'].get('sha256'):raise ValueError('direct rename baseline missing')
        if data['pages'][e['page']]['file'] not in (e['before'],e['after']):raise ValueError('direct rename manifest mismatch')
        for name in (e['before'],e['after']):
            if not isinstance(name,str) or not name or '/' in name or '\\' in name or name in ('.','..'):raise ValueError('unsafe direct rename name')
        found=[name for name in (e['before'],e['after']) if name in inventory]
        if len(found)!=1:raise ValueError('ambiguous or missing direct rename source')
        entry=inventory[found[0]];value=entry.stat(follow_symlinks=False)
        if not stat.S_ISREG(value.st_mode) or getattr(value,'st_file_attributes',0)&1024:raise ValueError('direct rename refuses links')
        current[e['page']]=folder/entry.name
    log.info('执行/恢复本地图片重命名 [GID:%s]：%d 个文件；直接改名，不复制图片',data['gid'],len(entries))
    progress.update('批量核验直接改名源',0,len(entries))
    session.check_many([(current[e['page']],e['info']) for e in entries])
    for number,e in enumerate(entries):
        _cancel(session);progress.update('直接改名',number,len(entries))
        source=current[e['page']];target=folder/e['after'];info=session.result(source)
        if info['sha256']!=e['info']['sha256']:raise ValueError('image changed during direct rename')
        if source!=target:_move(source,target,info,session);info=session.result(target)
        item=data['pages'][e['page']]
        item.update(info,file=e['after'],source_name=e['source_name'],source_name_origin=e['source_name_origin'])
        if item.get('original_retention')=='same-as-final':item['original']=e['after']
        data.setdefault('known_files',{})[e['page']]=e['after']
        getattr(log,'detail',log.info)('图片重命名：%s -> %s',e['before'],e['after'])
    progress.update('写入清单/清理事务',len(entries),len(entries))
    atomic_json(folder/MANIFEST,data);session.flush_cache();(folder/JOURNAL).unlink()
    log.info('本地图片重命名完成：%d 个文件',len(entries))
    return True


def migrate(folder, data, good, options, session, log):
    with _trusted_directory(folder),stage(session,log,'图片命名',len(good)):
        return _migrate(folder,data,good,options,session,log)


def _migrate(folder, data, good, options, session, log):
    _cancel(session)
    progress=session._filesystem_progress
    rows = plan(folder, data, good, options,progress)
    progress.update('冲突预检',0,len(rows))
    changed = [row for row in rows if row['changed']]
    enabled = options.get('rename_existing_images', True)
    from .integrity import EXTENSIONS
    existing = list(Path(folder).iterdir())
    mapped = {_key(item['file']) for item in data['pages'].values()} | {_key(name) for name in data.get('known_files',{}).values()}
    unmapped = [entry.name for entry in existing if entry.is_file() and entry.suffix.lower() in EXTENSIONS and _key(entry.name) not in mapped]
    log.info('本地命名检查 [GID:%s]：已符合 %d，待迁移 %d，无法确定页序 %d；重命名%s', data['gid'], len(rows)-len(changed), len(changed), len(unmapped), '开启' if enabled else '关闭')
    if unmapped:
        log.warning('跳过无可靠页码映射的图片 [GID:%s]：%d 个；不猜测顺序、不重新下载这些额外文件。',data['gid'],len(unmapped))
        getattr(log,'detail',log.info)('未映射图片：%s', ', '.join(unmapped))
    summary = dict(matched=len(rows)-len(changed), pending=len(changed), renamed=0,
                   source_name_fallbacks=sum(row['source_name_origin']=='local-fallback' for row in rows), unmapped=unmapped)
    if not changed or not enabled:
        return summary
    # Preflight the entire plan before any filesystem rename (including dependency cycles).
    sources = {row['before'] for row in changed}
    targets = [_key(row['after']) for row in rows]
    if len(targets) != len(set(targets)):
        raise ValueError('image naming conflict: multiple pages have the same target name')
    existing_by_name={entry.name:entry for entry in existing}
    existing_names = {}
    for entry in existing:existing_names.setdefault(_key(entry.name),[]).append(entry.name)
    for row in changed:
        for name in (row['before'],row['after']):
            if not name or '/' in name or '\\' in name or name in ('.','..'):raise ValueError('unsafe migration name')
        source_entry=existing_by_name.get(row['before'])
        if source_entry is None or source_entry.is_symlink():raise ValueError('migration source missing/linked')
        if any(name not in sources for name in existing_names.get(_key(row['after']),[])):
            raise FileExistsError('image naming conflict; refusing overwrite: ' + str(Path(folder)/row['after']))
    # Disjoint source/target sets need no temporary image names.
    if not ({_key(row['before']) for row in changed}&set(targets)):
        entries=[dict(row,info=good[row['page']]) for row in changed]
        atomic_json(Path(folder)/MANIFEST,data)
        atomic_json(Path(folder)/JOURNAL,dict(version=2,gid=str(data['gid']),phase='direct',entries=entries))
        recover(folder,data,session,log)
        summary.update(renamed=len(changed),pending=0,strategy='direct')
        return summary
    directory = '.xeh-rename-' + uuid.uuid4().hex
    entries = [dict(row, temporary=directory+'/%s.tmp'%row['page'], info=good[row['page']]) for row in changed]
    # Commit current authoritative mapping before touching file names.
    atomic_json(Path(folder) / MANIFEST, data)
    (Path(folder)/directory).mkdir()  # inherit SMB ACLs
    atomic_json(Path(folder) / JOURNAL, dict(version=1, gid=str(data['gid']), phase='stage', entries=entries))
    recover(folder, data, session, log)
    summary['renamed'] = len(changed)
    summary['pending'] = 0
    return summary


def _manifests(root, options):
    root = Path(root)
    return ([manifests.path(root)] if manifests.exists(root) else []) + naming.manifest_paths(root, options)


def _unmapped_directories(root, options):
    from .integrity import EXTENSIONS
    for folder in [Path(root)] + list(naming.gallery_directories(root, options)):
        if manifests.exists(folder):continue
        if any(p.is_file() and p.suffix.lower() in EXTENSIONS for p in folder.iterdir()):
            yield dict(path=str(folder),status='unmapped',error='没有清单或可信页码映射；离线模式不猜测作品 ID、总页数和顺序，跳过。')


def preview_directory(root, options=None):
    rows = []
    for path in _manifests(root, options):
        try:
            data = manifests.load(path,options)
            if (path.parent/JOURNAL).exists():
                raise ValueError('unfinished name migration; resume before preview')
            rows.append(dict(gid=str(data['gid']), path=str(path.parent), validated=False,
                             files=plan(path.parent, data, data['pages'], options)))
        except Exception as exc:
            rows.append(dict(path=str(path.parent), error=str(exc)))
    rows.extend(_unmapped_directories(root, options))
    return rows


def migrate_directory(root, options, log):
    """Explicit offline operation under the same output lock as downloads."""
    from .check_engine import VerificationSession
    if not options.get('check_image_names', False):
        raise ValueError('existing filename inspection is disabled')
    rows = []
    for path in _manifests(root, options):
        _data = None
        try:
            _data = manifests.load(path,options)
            if (path.parent/'.xeh-quality-commit.json').exists():
                raise ValueError('resume quality upgrade before offline rename')
            with VerificationSession(options, path.parent/'.xeh-check-cache.json', log.info, resume=True) as session:
                recover(path.parent, _data, session, log)
                good, errors = verify_manifest(path.parent, _data, session)
                summary = migrate(path.parent, _data, good, options, session, log)
                _data['image_naming'] = summary
                atomic_json(path, _data)
                rows.append(dict(gid=str(_data['gid']),path=str(path.parent),status='failed' if errors else 'passed',errors=errors,naming=summary,verification=session.summary()))
        except InterruptedError:
            raise
        except Exception as exc:
            log.error('本地图片重命名失败：%s | %s',path.parent,exc)
            rows.append(dict(path=str(path.parent),status='failed',error=str(exc)))
    rows.extend(_unmapped_directories(root, options))
    return rows
