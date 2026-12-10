"""Manifest-owned cleanup: never infer ownership from a filename prefix alone."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re

from .integrity import MANIFEST, atomic_json, local_path, verify_manifest
from .check_engine import signature, VerificationSession, VerificationRuntime
from . import configuration


def _cancel(session):
    if session._cancel.is_set():raise InterruptedError('gallery cleanup cancelled')


def _private(folder, relative):
    relative=Path(relative)
    if relative.is_absolute() or len(relative.parts)!=2 or relative.parts[0] not in ('.originals','.partials'):
        raise ValueError('cleanup path is not a recognized private gallery file')
    path=folder/relative
    if path.is_symlink() or (folder/relative.parts[0]).is_symlink():raise ValueError('cleanup refuses symlinks')
    if hasattr(path,'is_junction') and ((folder/relative.parts[0]).is_junction() or path.is_junction()):raise ValueError('cleanup refuses junctions')
    if local_path(folder,str(relative))!=path.resolve():raise ValueError('cleanup path escaped gallery')
    return path


def _digest(path, session):
    _cancel(session)
    before=signature(path)
    cached=session.cache.get(session._key(path))
    if cached and cached[0]==before:return cached[1]['sha256'],before
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        while data:=stream.read(1024*1024):
            _cancel(session);digest.update(data)
    if signature(path)!=before:raise ValueError('file changed while planning cleanup')
    return digest.hexdigest(),before


def clean(folder, data, good, options, session, log, dry_run=False):
    opts=configuration.resolve(options)
    folder=Path(folder).resolve();_cancel(session)
    if (folder/'.xeh-name-migration.json').exists():
        return dict(status='deferred',reason='unfinished filename migration')
    if session.options['level']!='full':return dict(status='deferred',reason='temporary deletion requires full validation')
    policy=opts['original_backup_policy']
    previous=data.get('cleanup',{})
    if previous.get('pending') and previous.get('policy')!=policy:
        log.warning('清理策略已改变，保留未完成清理记录和备份，请先检查原清理计划。')
        return dict(status='warning',reason='policy changed during pending cleanup',pending=previous['pending'])
    pages=copy.deepcopy(data['pages'])
    pending={}
    deferred=[]
    warnings=[]
    ranges=opts.get('download_range')
    def selected(key):return not ranges or any(a<=int(key)<=b for a,b in ranges)
    originals={}
    for key,item in pages.items():
        if item.get('original') and item['original']!=item['file']:originals.setdefault(item['original'],[]).append(key)

    def candidate(relative, expected, page, owners=None):
        path=_private(folder,relative)
        try:digest,stamp=_digest(path,session)
        except FileNotFoundError:return True
        if digest!=expected and not (path.parent.name=='.partials' and stamp[0]==0):
            warnings.append('内容不符合已记录的暂存/原图哈希，保留：'+str(relative));return False
        pending[str(relative)]=dict(path=str(relative),sha256=digest,signature=stamp,page=str(page),owners=list(owners or [str(page)]))
        return True

    for entry in previous.get('pending',[]):
        key=str(entry.get('page',''))
        if any(owner not in good or not selected(owner) for owner in entry.get('owners',[key])):deferred.append(entry);continue
        expected=pages[key].get('original_sha256') or pages[key]['sha256']
        candidate(entry['path'],expected,key)

    for key,item in pages.items():
        if key not in good or not selected(key):continue
        _cancel(session)
        source_hash=item.get('original_sha256') or item['sha256']
        raw='.partials/%06d.part'%int(key)
        candidate(raw,source_hash,key)
        original=item.get('original')
        if not original or original==item['file']:continue
        same=source_hash==item['sha256']
        discard=policy=='never' or (policy=='converted-only' and same)
        if not discard:continue
        # Original backup paths must be both manifest-owned and downloader-shaped.
        source=Path(original)
        match=re.fullmatch(r'(\d{6,})(?:-[a-f0-9]{12})?\.source',source.name)
        if source.parent.as_posix()!='.originals' or not match or int(match[1])!=int(key):
            warnings.append('原图路径不属于可自动清理的格式，保留：'+str(original));continue
        owners=originals.get(original,[])
        if any(owner not in good or not selected(owner) for owner in owners):continue
        if any((pages[owner].get('original_sha256') or pages[owner]['sha256'])!=source_hash or
               (policy=='converted-only' and pages[owner]['sha256']!=source_hash) for owner in owners):continue
        if candidate(original,source_hash,key,owners):
            # A shared original can only disappear after every owner has a valid replacement.
            for owner in owners:
                entry=pages[owner];identical=source_hash==entry['sha256']
                entry['original_retention']='same-as-final' if identical else 'discarded'
                entry['original']=entry['file'] if identical else None
                if identical:entry['original_info']={field:copy.deepcopy(good[owner][field]) for field in ('format','size','frames','bytes','sha256','validation') if field in good[owner]}
    plan=list(pending.values())
    if deferred:warnings.append('部分清理计划对应页面尚未通过本轮校验，保留。')
    if dry_run:
        stage_files,stage_bytes,stage_warnings=_clean_stages(folder,good,selected,session,dry_run=True)
        return dict(status='preview',files=len(plan)+stage_files,bytes=sum(entry['signature'][0] for entry in plan)+stage_bytes,warnings=warnings+stage_warnings)
    # Publish valid source references + a resumable delete plan before deleting any file.
    data.update(pages=pages,cleanup=dict(status='pending',policy=policy,pending=plan,warnings=warnings))
    atomic_json(folder/MANIFEST,data)
    removed=0;freed=0;remaining=list(deferred)
    for entry in plan:
        _cancel(session)
        try:
            path=_private(folder,entry['path'])
            try:current=signature(path)
            except FileNotFoundError:continue
            if current!=entry['signature']:
                warnings.append('计划后文件发生变化，保留：'+entry['path']);remaining.append(entry);continue
            path.unlink();removed+=1;freed+=current[0]
        except OSError as exc:
            warnings.append('无法清理 %s: %s'%(entry['path'],exc));remaining.append(entry)
    stage_removed,stage_bytes,stage_warnings=_clean_stages(folder,good,selected,session)
    removed+=stage_removed;freed+=stage_bytes;warnings.extend(stage_warnings)
    for name in ('.partials','.originals'):
        directory=folder/name
        known={str(Path(item.get('original',''))) for item in pages.values() if item.get('original')}
        known.update('.partials/%06d.part'%int(key) for key in pages)
        known.update(str(Path(entry['path'])) for entry in plan+deferred)
        if directory.is_dir() and not directory.is_symlink() and not (hasattr(directory,'is_junction') and directory.is_junction()):
            for entry in directory.iterdir():
                if str(entry.relative_to(folder)) not in {str(Path(value)) for value in known}:
                    warnings.append('未确认归属的文件/目录，保留：'+str(entry.relative_to(folder)))
    for name in ('.partials','.originals'):
        directory=folder/name
        if directory.is_dir() and not directory.is_symlink() and not (hasattr(directory,'is_junction') and directory.is_junction()):
            try:directory.rmdir()
            except OSError:pass  # Never recurse over unrecognized data.
    summary=dict(status='warning' if warnings or remaining else 'completed',policy=policy,pending=remaining,
                 removed_files=removed,freed_bytes=freed,warnings=warnings)
    data['cleanup']=summary
    atomic_json(folder/MANIFEST,data)
    # Successful full galleries need no duplicate check cache. Incomplete work keeps it.
    if not remaining and data.get('complete') and not opts['keep_check_cache_after_success']:
        session.flush_cache()
        cache=folder/'.xeh-check-cache.json'
        try:
            cache.unlink(missing_ok=True)
            if session.cache_path and session.cache_path.resolve()==cache.resolve():session.cache_path=None
        except OSError as exc:
            warnings.append('校验缓存清理失败：'+str(exc));summary['status']='warning'
            atomic_json(folder/MANIFEST,data)
    if warnings:log.warning('图片已验证，清理有 %d 项需处理；不会因此重新下载图片。',len(warnings))
    log.info('画廊清理：删除 %d 个已确认暂存/重复副本，释放 %.2f MiB；%s',removed,freed/(1024*1024),summary['status'])
    return summary


def cleanup_existing(root, options, log, ids=None, dry_run=False):
    from .naming import manifest_paths
    root=Path(root).resolve();rows=[];runtime=VerificationRuntime()
    options=configuration.resolve(options)
    options['verify_level']='full'
    paths=([root/MANIFEST] if (root/MANIFEST).is_file() else [])+manifest_paths(root)
    try:
        for path in paths:
            data=json.loads(path.read_text(encoding='utf-8'))
            if ids and str(data['gid']) not in ids:continue
            with VerificationSession(options,path.parent/'.xeh-check-cache.json',log.info,resume=True,runtime=runtime) as session:
                if dry_run:session.cache_path=None
                from .image_names import recover
                if (path.parent/'.xeh-name-migration.json').exists():
                    rows.append(dict(gid=str(data['gid']),status='deferred',reason='finish filename migration first'));continue
                good,errors=verify_manifest(path.parent,data,session)
                data.update(complete=not errors)
                cleanup=clean(path.parent,data,good,options,session,log,dry_run)
                if not dry_run:
                    from datetime import datetime,timezone
                    data['last_verification']=dict(status='failed' if errors else 'passed',checked_at=datetime.now(timezone.utc).isoformat(),total=data['total'],valid=len(good),errors=errors,level='full')
                    atomic_json(path,data)
                rows.append(dict(gid=str(data['gid']),path=str(path.parent),status='partial' if errors else 'passed',
                                 valid=len(good),total=data['total'],errors=errors,cleanup=cleanup,verification=session.summary()))
    finally:runtime.close()
    return rows


def _clean_stages(folder,good,selected,session,dry_run=False):
    removed=freed=0;warnings=[]
    for directory in folder.glob('.convert-*'):
        _cancel(session)
        try:
            if not directory.is_dir() or directory.is_symlink() or (hasattr(directory,'is_junction') and directory.is_junction()):raise ValueError('linked or unknown stage')
            marker=directory/'.xeh-stage.json'
            if marker.is_symlink():raise ValueError('linked marker')
            stage=json.loads(marker.read_text(encoding='utf-8'))
            if stage.get('format')!='xeHentai-stage-v1':raise ValueError('unowned stage')
            pages=stage['pages'];names=set(stage['files'])
            if not pages or any(key not in good or not selected(key) for key in pages):continue
            if any(Path(name).name!=name or not re.fullmatch(r'\d{6,}\.[a-z0-9]+(?:\.tmp)?',name) for name in names):raise ValueError('invalid stage inventory')
            entries=list(directory.iterdir())
            if any(entry.name not in names|{'.xeh-stage.json'} or not entry.is_file() or entry.is_symlink() for entry in entries):raise ValueError('unknown stage content')
            for entry in entries:
                if entry.name=='.xeh-stage.json':continue
                _cancel(session);size=entry.stat().st_size
                if not dry_run:entry.unlink()
                removed+=1;freed+=size
            if not dry_run:marker.unlink();directory.rmdir()
        except (OSError,ValueError,KeyError,TypeError) as exc:warnings.append('未知/未确认转换暂存，保留：%s (%s)'%(directory.name,exc))
    return removed,freed,warnings
