"""Per-batch gallery discovery; no image data is read or written here."""
import json
from . import manifest as manifests
import os
import stat
from pathlib import Path
import re
from threading import RLock
import zipfile

from .integrity import MANIFEST
from . import naming


def exists(path):
    try:path.stat();return True
    except (FileNotFoundError,NotADirectoryError):return False


def is_directory(path):
    try:return stat.S_ISDIR(path.stat().st_mode)
    except (FileNotFoundError,NotADirectoryError):return False


def canonical_gid(value):
    value = str(value)
    return (value.lstrip('0') or '0') if value.isascii() and value.isdigit() else value


# A leading dot or underscore is also a legitimate title / group prefix.
PRIVATE_DIRS = {'.partials', '.originals', '.previous', '-xeh-conflict-',
                '.git', '.hg', '.svn', '.venv', '__pycache__', '$recycle.bin',
                'system volume information', '@eadir', '#recycle', '.snapshot'}
IDENTITY_FILES = {*manifests.NAMES, manifests.STATE, manifests.MIGRATION, '.xeh-name-migration.json',
                  '.xeh-original-commit.json', '.xeh-quality-commit.json'}


def reserved(name):
    return name.casefold() in PRIVATE_DIRS or name.casefold().startswith('.convert-')


def discoverable(path, options):
    """Keep the original single-root filter, identify scratch by ownership in multi-root mode."""
    if not options or not (options.get('pending_delete_dir') or options.get('finished_dir')):
        return not path.name.startswith(('.', '_', 'xeh-stage-'))
    if reserved(path.name):
        return False
    if options.get('runtime_dir') and path == Path(options['runtime_dir']):
        return False
    return not (path.name.startswith('xeh-stage-') and exists(path/'.xeh-stage.json'))


def named_ids(name):
    # A release year in a title is not proof of gallery identity.
    return {canonical_gid(v) for v in re.findall(r'\[([0-9]+)\]', name)
            if not 1900 <= int(v) <= 2099}


def linked(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


class GalleryIndex:
    def __init__(self, root, log=None, cancelled=lambda:False, options=None, *, omit=(), pending=False, strict=False):
        self.root=Path(root).resolve()
        self.options=options
        self.omit = set(omit) - {None}
        self.pending = pending
        self.strict = strict
        self.archives=(options or {}).get('make_archive', True)
        self.log=log
        self.cancelled=cancelled
        self.lock=RLock()
        self.built=False
        self.folders={};self.zips={};self.legacy_zips={};self.containers={};self.container_names={}
        self.builds=0
        self.orphan_conflicts=set()
        self.disputed_names=set()

    def _check(self):
        if self.cancelled():raise InterruptedError('gallery discovery cancelled')

    def _stamp(self, path):
        stat=path.stat()
        return stat.st_mtime_ns,stat.st_ino

    def _child(self, entry):
        path = Path(entry.path)
        return path not in self.omit and discoverable(path,self.options)

    def _snapshot(self, entries):
        names = []
        for entry in entries:
            if linked(entry):continue
            if entry.is_dir(follow_symlinks=False):
                if self._child(entry):names.append(entry.name)
            elif (self.archives or self.pending) and entry.name.lower().endswith('.zip'):
                names.append(entry.name)
            elif self.strict and (entry.name in IDENTITY_FILES or re.match(r'[0-9]+_[0-9]+_',entry.name)):
                names.append(entry.name)
        return tuple(sorted(names))

    def _children(self, folder):
        with os.scandir(folder) as entries:
            return self._snapshot(entries)

    def _build(self):
        self._check()
        folders={};archives={};legacy={};containers={};children={};conflicts=set()
        disputed=set()
        stack=[self.root]
        while stack:
            self._check();folder=stack.pop()
            if folder in self.omit:continue
            if linked(folder) or not folder.resolve().is_relative_to(self.root):
                if self.strict:raise ValueError('目录在扫描期间发生变化')
                continue
            # Access errors must propagate, never become a negative lookup.
            with os.scandir(folder) as iterator:entries=list(iterator)
            manifest=next((entry for entry in entries if entry.name in manifests.NAMES),None)
            if self.strict and folder == self.root and manifest:
                raise ValueError('请指定存放多个画廊的根目录，不能直接指定画廊')
            if self.strict and manifest and linked(manifest):
                raise ValueError('linked gallery manifest')
            if manifest:
                try:
                    data=manifests.load(folder,self.options)
                    gid=canonical_gid(data['gid'])
                    folders.setdefault(gid,[]).append(folder)
                    if self.strict:
                        disputed.update(named_ids(folder.name) - {gid})
                except (ValueError,KeyError,TypeError) as exc:
                    if self.strict:raise ValueError('无法确认画廊清单归属：'+str(folder)) from exc
                    if self.log:self.log.warning('Cannot index manifest %s: %s',folder/MANIFEST,exc)
                    from .local_adoption import identity
                    inferred=identity(folder,entries)
                    if inferred:folders.setdefault(inferred,[]).append(folder)
            else:
                from .local_adoption import identities
                ids = set() if self.strict and folder == self.root else identities(
                    folder, entries, include_name=not self.strict)
                if self.strict and folder != self.root:
                    ids = set(map(canonical_gid, ids)) | named_ids(folder.name)
                if len(ids)>1:conflicts.update(ids)
                if len(ids)==1:folders.setdefault(next(iter(ids)),[]).append(folder)
                containers[folder]=self._stamp(folder)
                children[folder]=self._snapshot(entries)
            for entry in entries:
                if linked(entry):continue
                if self.omit and Path(entry.path) in self.omit:continue
                if entry.is_dir(follow_symlinks=False):
                    if not manifest and self._child(entry):
                        stack.append(Path(entry.path))
                elif self.pending and entry.name.lower().endswith('.zip') and named_ids(entry.name):
                    ids = named_ids(entry.name)
                    if len(ids) > 1:conflicts.update(ids)
                    else:archives.setdefault(next(iter(ids)), []).append(Path(entry.path))
                elif self.archives and entry.name.lower().endswith('.zip'):
                    try:
                        with zipfile.ZipFile(entry.path) as archive:
                            if manifests.archive_name(archive):
                                data=manifests.load_archive(archive,self.options)
                                archives.setdefault(canonical_gid(data['gid']),[]).append(Path(entry.path))
                            else:
                                for gid in re.findall(rb'/g/(\d+)/',archive.comment):
                                    legacy.setdefault(canonical_gid(gid.decode('ascii')),[]).append(Path(entry.path))
                    except (OSError,ValueError,zipfile.BadZipFile) as exc:
                        if self.strict:raise
                        if self.log:self.log.warning('Cannot index ZIP %s: %s',entry.path,exc)
        self.folders,self.zips,self.legacy_zips,self.containers=folders,archives,legacy,containers
        self.orphan_conflicts=conflicts
        self.disputed_names=disputed.difference(folders, archives, legacy)
        self.container_names=children
        self.built=True;self.builds+=1

    def _ensure(self):
        self._check()
        changed=not self.built
        if not changed:
            for path,stamp in list(self.containers.items()):
                try:
                    current=self._stamp(path)
                    if current!=stamp:
                        if self._children(path)!=self.container_names[path]:changed=True;break
                        self.containers[path]=current  # report/cache changes do not rebuild the gallery index
                except FileNotFoundError:changed=True;break
        if changed:self._build()

    def refresh(self):
        """Check negative lookups even on SMB with coarse directory timestamps."""
        self._check()
        if not self.built:
            self._build()
            return
        for parent,names in self.container_names.items():
            self._check()
            try:
                if self._children(parent)==names:continue
            except FileNotFoundError:
                pass
            self._build()
            break

    def note(self, folder):
        """Apply this process's own gallery creation/rename/archive to the index."""
        if not folder:return
        folder=Path(folder)
        if not folder.resolve().is_relative_to(self.root):raise ValueError('gallery index path escapes output root')
        with self.lock:
            if not self.built:return
            try:
                data=manifests.load(folder,self.options)
            except FileNotFoundError:
                self.built=False;return
            gid=canonical_gid(data['gid'])
            candidates=self.folders.setdefault(gid,[])
            if folder not in candidates:candidates.append(folder)
            self.containers.pop(folder,None)
            self.container_names.pop(folder,None)
            # Known mutations do not require a rescan of all galleries.
            for parent in list(self.containers):
                if parent==folder.parent:
                    self.container_names[parent]=tuple(sorted(set(self.container_names[parent])|{folder.name}))

    def directory_hints(self, gids):
        """A bounded snapshot for speculative work, never authoritative for downloads."""
        with self.lock:
            self._ensure()
            return {gid:self.folders[gid][0] for gid in gids
                    if len(self.folders.get(gid,()))==1 and gid not in self.orphan_conflicts}

    def locate(self, meta, options=None, *, match='all'):
        with self.lock:
            if options is not None and options.get('make_archive', self.archives) != self.archives:
                # RPC can override the batch's mode per task. Do not mix indexes.
                from .integrity import find_gallery
                return find_gallery(self.root,meta,options)
            gid=canonical_gid(meta['gid'])
            if ((gid not in self.folders and gid not in self.zips and gid not in self.legacy_zips)
                    or (self.strict and any(not is_directory(p) for p in self.folders.get(gid,())))):
                self.refresh()
            else:self._ensure()
            if self.strict and (gid in self.orphan_conflicts or gid in self.disputed_names):
                raise ValueError('ambiguous local gallery identity')
            candidates=[]
            for path in self.folders.get(gid,[]):
                if path.is_symlink() or not path.resolve().is_relative_to(self.root):raise ValueError('gallery directory escapes output root')
                try:data=manifests.load(path,self.options)
                except FileNotFoundError:
                    from .local_adoption import identity
                    if self.strict:
                        from .local_adoption import identities
                        ids = set(map(canonical_gid, identities(path, include_name=False))) | named_ids(path.name)
                        if ids != {gid}:raise ValueError('gallery identity changed during lookup')
                        candidates.append(path)
                    elif identity(path)==gid:candidates.append(path)
                    continue
                if canonical_gid(data['gid'])==gid:candidates.append(path)
                elif self.strict:raise ValueError('gallery identity changed during lookup')
            if len(candidates)>1:raise ValueError('multiple directories for gallery ID; resolve manually')
            if candidates:return candidates[0]
            if gid in self.orphan_conflicts:raise ValueError('ambiguous local gallery identity; refusing blind download')
            archives=[]
            for path in self.zips.get(gid,[]):
                try:path.stat()
                except FileNotFoundError:continue
                with zipfile.ZipFile(path) as archive:
                    if canonical_gid(manifests.load_archive(archive,self.options)['gid'])==gid:archives.append(path)
            if len(archives)>1:raise ValueError('multiple ZIPs for gallery ID; resolve manually')
            if archives:return archives[0].with_name(archives[0].name[:-4])
            if self.legacy_zips.get(gid):raise ValueError('matching legacy ZIP requires page mapping; no images downloaded')
            if match == 'id':return None
            return self.legacy_title(meta) or self.propose(meta,options)

    def legacy_title(self, meta):
        gid = canonical_gid(meta['gid'])
        titles=[naming.safe_component(meta['title'],legacy=True),naming.safe_component(meta.get('gjname',''),legacy=True),
                re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',meta['title']).rstrip(' .')[:100]]
        for title in dict.fromkeys(titles):
            if not title or title in ('.','..'):continue
            path=self.root/title
            if path in self.omit or linked(path) or (self.strict and not discoverable(path,self.options)):continue
            try:
                if is_directory(path) and not path.is_symlink() and not manifests.exists(path):
                    if self.strict:
                        from .local_adoption import identities
                        ids = set(map(canonical_gid, identities(path, include_name=False))) | named_ids(path.name)
                        if ids and ids != {gid}:continue
                    return path
            except PermissionError:raise
            if self.archives and exists(self.root/(title+'.zip')):raise ValueError('legacy title ZIP requires page mapping; no image download')
        return None

    def propose(self, meta, options):
        target,_=naming.gallery_path(self.root,meta,options)
        if exists(target) or (self.archives and exists(Path(str(target)+'.zip'))):
            if naming.settings(options)['gallery_name_conflict']=='error':raise ValueError('gallery name conflict; choose a different template or suffix-id')
            target,_=naming.gallery_path(self.root,meta,options,collision=True)
            if exists(target) or (self.archives and exists(Path(str(target)+'.zip'))):raise ValueError('gallery ID suffix also conflicts; resolve manually')
        return target

    def readable_archives(self, gid):
        with self.lock:
            self._ensure();paths=list(self.zips.get(str(gid),[]))
        for path in paths:
            yield path,zipfile.ZipFile(path)
