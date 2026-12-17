"""Batch-scoped library routing. Only the primary root may receive a new gallery."""
import os
from pathlib import Path
from threading import RLock
from contextlib import ExitStack, contextmanager

from .batch_index import GalleryIndex, linked, reserved, discoverable, canonical_gid, IDENTITY_FILES
from . import manifest


class LibraryChanged(FileNotFoundError):
    """A known gallery no longer resolves to a safe location."""


def _check_auxiliary(path, primary):
    # A configured secondary root may be a group under the primary, never
    # a gallery's payload, transaction directory or one of its descendants.
    for parent in (path, *path.parents):
        if parent == primary or parent == parent.parent:
            break
        if reserved(parent.name):
            raise ValueError('辅助目录不能使用程序保留目录：'+str(parent))
        if (parent != path and not parent.is_relative_to(primary)) or not parent.is_dir():
            continue
        with os.scandir(parent) as entries:
            if any(e.name in IDENTITY_FILES or e.name in ('.xehdone','.xeh-stage.json')
                   for e in entries):
                raise ValueError('辅助目录位于画廊内部：'+str(parent))


def enabled(options):
    return bool(options.get('finished_dir') or options.get('pending_delete_dir'))


def validate_paths(options):
    if not enabled(options):
        return
    roots = {}
    for key in ('dir', 'finished_dir', 'pending_delete_dir'):
        value = options.get(key)
        if value is None:
            continue
        if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
            raise ValueError(key + ' must be a directory path or None')
        path = Path(os.path.abspath(value))
        if linked(path) or path.resolve() != path:
            raise ValueError(key + ' 不能经由目录链接或联接点')
        for prior in roots.values():
            if prior.is_relative_to(path) or (prior != roots['dir'] and path.is_relative_to(prior)):
                raise ValueError('三个目录不能相同，仅允许辅助目录位于主目录之下')
        roots[key] = path
    for key in ('finished_dir','pending_delete_dir'):
        if key in roots:
            _check_auxiliary(roots[key], roots['dir'])
            runtime = options.get('runtime_dir')
            if runtime and roots[key].is_relative_to(Path(runtime).resolve()):
                raise ValueError(key+' 不能位于运行记录目录内')
    pending = roots.get('pending_delete_dir')
    if pending:
        for name in ('runtime_dir', 'log_path', 'log_mirror', 'background_precheck_log', 'session_path'):
            value = options.get(name)
            if value and Path(value).resolve().is_relative_to(pending):
                raise ValueError(name + ' 不能写入待删除目录')


def allowed(path, options):
    return Path(path) not in (options or {}).get('_excluded_paths', ())


def check_target(path, options):
    if not enabled(options):
        return
    path = Path(path).resolve()
    root = Path(options['dir']).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError('画廊路径越界')
    if any(not discoverable(p,options) for p in (path,*path.parents)
           if p != root and p.is_relative_to(root)):
        raise ValueError('画廊不能使用程序保留目录')
    for key in ('finished_dir', 'pending_delete_dir'):
        if options.get(key):
            other = Path(options[key]).resolve()
            if other != root and (path.is_relative_to(other) or other.is_relative_to(path)):
                raise ValueError('画廊路径与另一个配置目录冲突')


class Library:
    def __init__(self, options, log=None, cancelled=lambda: False):
        validate_paths(options)
        self.options = options
        self.log = log
        self.root = Path(options['dir']).resolve()
        self.lock = RLock()
        self.cancelled = cancelled
        self.finished = Path(options['finished_dir']).resolve() if options.get('finished_dir') else None
        self.pending = Path(options['pending_delete_dir']).resolve() if options.get('pending_delete_dir') else None
        self.blocked = GalleryIndex(self.pending, log, cancelled, options, pending=True, strict=True) if self.pending else None
        self.indexes = {}
        self.excluded_ids = set()
        self.known_ids = set()

    def index(self, root, options):
        key = (root, options.get('make_archive', False))
        with self.lock:
            if key not in self.indexes:
                omit = (self.finished, self.pending) if root == self.root else ()
                self.indexes[key] = GalleryIndex(root, self.log, self.cancelled, options,
                                                 omit=omit, strict=True)
            return self.indexes[key]

    @staticmethod
    def require(root):
        if linked(root) or root.resolve(strict=True) != root or not root.is_dir():
            raise OSError('画廊根目录不可访问或路径已改变：' + str(root))

    def excludes(self, gid, *, refresh=False):
        idx = self.blocked
        if not idx:
            return False
        gid = canonical_gid(gid)
        with idx.lock:
            self.require(idx.root)
            if refresh:idx.refresh()
            else:idx._ensure()
            if gid in idx.orphan_conflicts or gid in idx.disputed_names:
                raise ValueError('待删除目录中的画廊 ID 有冲突：' + gid)
            return gid in idx.folders or gid in idx.zips or gid in idx.legacy_zips

    def select(self, meta, options, *, by_id=False, warn=False, known=False):
        """Probe ID across both roots before any title fallback or new-path proposal."""
        gid = canonical_gid(meta['gid'])
        if self.excludes(gid):
            raise LibraryChanged('画廊已在待删除目录，停止处理')
        self.require(self.root)
        primary = self.index(self.root, options)
        main_path = primary.locate(meta, options, match='id')
        other = None
        if self.finished:
            self.require(self.finished)
            other = self.index(self.finished, options)
            if main_path is not None:
                if warn and self.log and gid in other.directory_hints([gid]):
                    self.log.warning('主目录与已看完目录均有 [GID:%s]，仅处理主目录。', gid)
            else:
                path = other.locate(meta, options, match='id')
                if path is not None:
                    return other, path
        if main_path is not None:
            return primary, main_path
        if known or gid in self.known_ids:
            raise LibraryChanged('原有画廊已移走或身份改变，暂停以免重复下载 [GID:%s]' % gid)
        if by_id:
            return primary, None
        for index in (primary, other):
            if index:
                path = index.legacy_title(meta)
                if path is not None:
                    return index, path
        if self.excludes(gid, refresh=True):
            raise LibraryChanged('画廊已移入待删除目录，停止创建')
        return primary, primary.propose(meta, options)

    def locate(self, meta, options):
        try:
            index, path = self.select(meta, options)
        except LibraryChanged as exc:
            raise ValueError(str(exc)) from exc
        check_target(path, dict(options, dir=str(index.root)))
        return path

    def bind(self, task, meta=None):
        index, path = self.select(meta or {'gid': task.gid}, task.config,
                                  by_id=meta is None, warn=meta is None,
                                  known=getattr(task,'_known_gallery',False))
        if meta is None and path is not None:
            task._known_gallery = True
        task._gallery_index = index
        task.config['_primary_dir'] = str(self.root)
        task.config['dir'] = str(index.root)
        if path is not None:
            check_target(path, task.config)
            if meta is not None:
                task._existing_gallery = path.is_dir() or (index.archives and Path(str(path)+'.zip').is_file())
            if meta is not None and index.root == self.finished:
                task.logger.activity('已看完','[已看完] 原位检查、修复及升级：%s', path)
        return path

    def protect(self, folder, gid, options, *, require_manifest=False):
        """Last check before destructive work, independent of a cached task path."""
        folder = Path(folder)
        root = self.finished if self.finished and folder.is_relative_to(self.finished) else self.root
        self.require(root)
        if linked(folder) or folder.resolve() != folder:
            raise LibraryChanged('画廊路径已改变，拒绝写入')
        check_target(folder,dict(options,dir=str(root)))
        if self.excludes(gid,refresh=True):
            raise LibraryChanged('画廊已列为待删除，拒绝写入')
        if require_manifest or manifest.exists(folder):
            try:
                data = manifest.load(folder, options)
            except FileNotFoundError as exc:
                raise LibraryChanged('画廊清单已移走，拒绝写入') from exc
            if canonical_gid(data['gid']) != canonical_gid(gid):
                raise LibraryChanged('画廊归属已改变，拒绝写入')

    def protect_archive(self, folder, gid, options):
        import zipfile
        self.protect(folder, gid, options)
        path = Path(str(folder) + '.zip')
        if linked(path) or path.resolve() != path:
            raise LibraryChanged('压缩包路径已改变，拒绝删除')
        with zipfile.ZipFile(path) as archive:
            if manifest.archive_name(archive):
                owner = canonical_gid(manifest.load_archive(archive, options)['gid'])
                if owner == canonical_gid(gid):
                    return
            elif not options.get('verify_images', True):
                import re
                ids = re.findall(rb'/g/([0-9]+)/', archive.comment)
                if {canonical_gid(i.decode('ascii')) for i in ids} == {canonical_gid(gid)}:
                    return
        raise LibraryChanged('无法确认压缩包归属，拒绝删除')

    def eligible(self, gids):
        idx = self.blocked
        if not idx:
            return list(gids)
        with idx.lock:
            self.require(idx.root)
            idx._ensure()
            return [g for g in gids if str(g) not in idx.orphan_conflicts and str(g) not in idx.disputed_names and
                    str(g) not in idx.folders and str(g) not in idx.zips and str(g) not in idx.legacy_zips]

    def directory_hints(self, gids):
        gids = self.eligible(gids)
        result = self.index(self.root, self.options).directory_hints(gids)
        if self.finished:
            result.update(self.index(self.finished, self.options).directory_hints(
                [gid for gid in gids if gid not in result]))
        return result

    def contains(self, path):
        path = path.resolve()
        return (path.is_relative_to(self.root) or bool(self.finished and path.is_relative_to(self.finished))) and not (
            self.pending and path.is_relative_to(self.pending))

    def note(self, path):
        path = Path(path).resolve()
        if not self.contains(path):
            raise ValueError('gallery outside active library')
        root = self.finished if self.finished and path.is_relative_to(self.finished) else self.root
        self.index(root, self.options).note(path)

    def invalidate(self):
        with self.lock:
            for index in self.indexes.values():
                index.built = False

    def skipped_rows(self, ids=None):
        selected = self.excluded_ids
        if ids:
            selected = selected.intersection(map(canonical_gid,ids))
        return [dict(status='skipped',reason='pending_delete',gid=gid) for gid in sorted(selected)]

    def scopes(self):
        """Exclude pending IDs and lower-priority copies from startup and offline operations."""
        blocked = set()
        if self.blocked:
            self.require(self.pending)
            with self.blocked.lock:
                self.blocked.refresh()
            if self.blocked.orphan_conflicts:
                raise ValueError('待删除目录存在归属冲突，停止维护')
            blocked.update(self.blocked.folders)
            blocked.update(self.blocked.zips)
            blocked.update(self.blocked.legacy_zips)
        self.excluded_ids = set(blocked)
        scopes = []
        for root in (self.root, self.finished):
            if not root:
                continue
            self.require(root)
            index = self.index(root, self.options)
            with index.lock:
                index.refresh()
            if index.orphan_conflicts:
                raise ValueError('本地画廊 ID 有冲突，请检查清单或文件名')
            excluded = set(index.omit)
            for mapping in (index.folders, index.zips, index.legacy_zips):
                for gid, paths in mapping.items():
                    if gid in blocked:
                        excluded.update(paths)
                    elif len(paths) > 1:
                        raise ValueError('同一根目录有多份画廊 [GID:%s]，请先确认归属' % gid)
            self.known_ids.update(index.folders)
            blocked.update(index.folders)
            blocked.update(index.zips)
            blocked.update(index.legacy_zips)
            scopes.append((str(root), dict(self.options, dir=str(root), _excluded_paths=excluded)))
        return scopes


@contextmanager
def writable_roots(options, *, readonly=False, create=True):
    from .integrity import output_lock
    validate_paths(options)
    roots = [Path(options['dir'])]
    if options.get('finished_dir'):
        roots.append(Path(options['finished_dir']))
    with ExitStack() as stack:
        for root in roots:
            primary = root == roots[0]
            if not primary or not create:
                Library.require(root.resolve())
            if not readonly:
                stack.enter_context(output_lock(root, create=primary and create))
        yield


def offline(options, function, *, report_skips=False):
    if not enabled(options):
        return function(options['dir'], options)
    library = Library(options)
    rows = [row for root, opts in library.scopes() for row in function(root, opts)]
    if report_skips:
        rows.extend(library.skipped_rows(options.get('gallery_id')))
    return rows
