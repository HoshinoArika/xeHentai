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


class GalleryIndex:
    def __init__(self, root, log=None, cancelled=lambda:False, options=None):
        self.root=Path(root).resolve()
        self.options=options
        self.archives=(options or {}).get('make_archive', True)
        self.log=log
        self.cancelled=cancelled
        self.lock=RLock()
        self.built=False
        self.folders={};self.zips={};self.legacy_zips={};self.containers={};self.container_names={}
        self.builds=0
        self.orphan_conflicts=set()

    def _check(self):
        if self.cancelled():raise InterruptedError('gallery discovery cancelled')

    def _stamp(self, path):
        stat=path.stat()
        return stat.st_mtime_ns,stat.st_ino

    def _children(self, folder):
        with os.scandir(folder) as iterator:
            return tuple(sorted(entry.name for entry in iterator if not entry.is_symlink() and
                ((entry.is_dir(follow_symlinks=False) and not entry.name.startswith(('.', '_', 'xeh-stage-'))) or (self.archives and entry.name.lower().endswith('.zip')))))

    def _build(self):
        self._check()
        folders={};archives={};legacy={};containers={};children={};conflicts=set()
        stack=[self.root]
        while stack:
            self._check();folder=stack.pop()
            if folder.is_symlink() or not folder.resolve().is_relative_to(self.root):continue
            # Access errors must propagate, never become a negative lookup.
            with os.scandir(folder) as iterator:entries=list(iterator)
            manifest=next((entry for entry in entries if entry.name in manifests.NAMES),None)
            if manifest:
                try:
                    data=manifests.load(folder,self.options)
                    folders.setdefault(str(data['gid']),[]).append(folder)
                except (ValueError,KeyError,TypeError) as exc:
                    if self.log:self.log.warning('Cannot index manifest %s: %s',folder/MANIFEST,exc)
                    from .local_adoption import identity
                    inferred=identity(folder,entries)
                    if inferred:folders.setdefault(inferred,[]).append(folder)
            else:
                from .local_adoption import identity
                from .local_adoption import identities
                ids=identities(folder,entries)
                if len(ids)>1:conflicts.update(ids)
                inferred=identity(folder,entries) if len(ids)<=1 else None
                if inferred:folders.setdefault(inferred,[]).append(folder)
                containers[folder]=self._stamp(folder)
                children[folder]=self._children(folder)
            for entry in entries:
                if entry.is_symlink():continue
                if entry.is_dir(follow_symlinks=False):
                    if not manifest and not entry.name.startswith(('.', '_', 'xeh-stage-')):
                        stack.append(Path(entry.path))
                elif self.archives and entry.name.lower().endswith('.zip'):
                    try:
                        with zipfile.ZipFile(entry.path) as archive:
                            if manifests.archive_name(archive):
                                data=manifests.load_archive(archive,self.options)
                                archives.setdefault(str(data['gid']),[]).append(Path(entry.path))
                            else:
                                for gid in re.findall(rb'/g/(\d+)/',archive.comment):
                                    legacy.setdefault(gid.decode('ascii'),[]).append(Path(entry.path))
                    except (OSError,ValueError,zipfile.BadZipFile) as exc:
                        if self.log:self.log.warning('Cannot index ZIP %s: %s',entry.path,exc)
        self.folders,self.zips,self.legacy_zips,self.containers=folders,archives,legacy,containers
        self.orphan_conflicts=conflicts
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
            gid=str(data['gid'])
            candidates=self.folders.setdefault(gid,[])
            if folder not in candidates:candidates.append(folder)
            self.containers.pop(folder,None)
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

    def locate(self, meta, options=None):
        with self.lock:
            if options is not None and options.get('make_archive', self.archives) != self.archives:
                # RPC can override the batch's mode per task. Do not mix indexes.
                from .integrity import find_gallery
                return find_gallery(self.root,meta,options)
            self._ensure();gid=str(meta['gid'])
            # NTFS/SMB directory timestamps can be delayed/coarse. Before a negative
            # lookup, compare only grouping-directory entries, never image contents.
            if gid not in self.folders and gid not in self.zips and gid not in self.legacy_zips:
                for parent in list(self.containers):
                    if self._children(parent)!=self.container_names[parent]:
                        self._build();break
            candidates=[]
            for path in self.folders.get(gid,[]):
                if path.is_symlink() or not path.resolve().is_relative_to(self.root):raise ValueError('gallery directory escapes output root')
                try:data=manifests.load(path,self.options)
                except FileNotFoundError:
                    from .local_adoption import identity
                    if identity(path)==gid:candidates.append(path)
                    continue
                if str(data['gid'])==gid:candidates.append(path)
            if len(candidates)>1:raise ValueError('multiple directories for gallery ID; resolve manually')
            if candidates:return candidates[0]
            if gid in self.orphan_conflicts:raise ValueError('ambiguous local gallery identity; refusing blind download')
            archives=[]
            for path in self.zips.get(gid,[]):
                try:path.stat()
                except FileNotFoundError:continue
                with zipfile.ZipFile(path) as archive:
                    if str(manifests.load_archive(archive,self.options)['gid'])==gid:archives.append(path)
            if len(archives)>1:raise ValueError('multiple ZIPs for gallery ID; resolve manually')
            if archives:return archives[0].with_name(archives[0].name[:-4])
            if self.legacy_zips.get(gid):raise ValueError('matching legacy ZIP requires page mapping; no images downloaded')
            titles=[naming.safe_component(meta['title'],legacy=True),naming.safe_component(meta.get('gjname',''),legacy=True),
                    re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',meta['title']).rstrip(' .')[:100]]
            for title in dict.fromkeys(titles):
                if not title or title in ('.','..'):continue
                path=self.root/title
                try:
                    if is_directory(path) and not path.is_symlink() and not manifests.exists(path):return path
                except PermissionError:raise
                if self.archives and exists(self.root/(title+'.zip')):raise ValueError('legacy title ZIP requires page mapping; no image download')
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
