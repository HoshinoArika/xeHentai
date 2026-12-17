"""Manifest-owned cleanup: never infer ownership from a filename prefix alone."""
import copy
import hashlib
import json
from . import manifest as manifests
import os
from pathlib import Path
import re
from concurrent.futures import ThreadPoolExecutor,as_completed

from .integrity import MANIFEST, atomic_json, verify_manifest, remove_empty_directory
from .check_engine import signature, VerificationSession, VerificationRuntime
from . import configuration, cleanup_complete, cleanup_log, cleanup_versions as versions


def _cancel(session):
    if session._cancel.is_set():raise InterruptedError('gallery cleanup cancelled')


def _private(folder, relative):
    relative=Path(relative)
    if (relative.anchor or len(relative.parts)!=2 or relative.parts[0] not in ('.originals','.partials')
            or relative.name in ('.','..') or ':' in relative.name or relative.name.rstrip(' .') != relative.name):
        raise ValueError('cleanup path is not a recognized private gallery file')
    path=folder/relative
    # Inspect each component once, including broken links and Windows reparse
    # points. A missing leaf is allowed when replaying a deletion journal.
    import stat
    for component in (path.parent, path):
        try:
            attrs = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(attrs.st_mode) or getattr(attrs, 'st_file_attributes', 0) & 0x400:
            raise ValueError('cleanup refuses symlinks or junctions')
    if path.resolve() != folder.resolve() / relative:
        raise ValueError('cleanup path escaped gallery')
    return path


def _digest(path, session):
    _cancel(session)
    before=signature(path)
    cached=session.cache.get(session._key(path))
    if cached and cached[0]==before:return cached[1]['sha256'],before
    digest=hashlib.sha256()
    with session.runtime.io_lease(session.options,session._cancel):
        with path.open('rb') as stream:
            while data:=stream.read(1024*1024):
                _cancel(session);digest.update(data)
                with session._status_lock:session.stats['cleanup_bytes_read']=session.stats.get('cleanup_bytes_read',0)+len(data)
    if signature(path)!=before:raise ValueError('file changed while planning cleanup')
    return digest.hexdigest(),before


def clean(folder, data, good, options, session, log, dry_run=False):
    from .filesystem_progress import stage
    with stage(session,log,'画廊暂存清理',len(data.get('pages',{}))):
        try:
            result=_clean(folder,data,good,options,session,log,dry_run)
            _cancel(session)
        except (InterruptedError,KeyboardInterrupt):
            log.warning('[清理中断] 操作已停止，恢复时将重新核对已处理的文件。')
            raise
        cleanup_log.log_result(result,log)
        return result


def _clean(folder, data, good, options, session, log, dry_run=False):
    opts=configuration.resolve(options)
    folder=Path(folder)
    if folder.is_symlink() or getattr(folder,'is_junction',lambda:False)():
        raise ValueError('cleanup refuses linked gallery')
    folder=folder.resolve();_cancel(session)
    library = getattr(session,'library',None)
    if library:
        library.protect(folder,data['gid'],opts,require_manifest=True)
    if versions.present(folder/'.xeh-quality-commit.json') or versions.present(folder/'.xeh-original-commit.json') or data.get('pending_original_commits'):
        return dict(status='deferred',reason='图片提交事务尚未完成')
    if versions.present(folder/'.xeh-name-migration.json'):
        return dict(status='deferred',reason='文件改名事务尚未完成')
    if session.options['level']!='full':return dict(status='deferred',reason='需要 full 校验后才能删除副本')
    # Offline evidence cannot authorize a complete sweep or version disposal.
    strict = opts.get('_unavailable_duplicates', False)
    policy = 'converted-only' if strict else opts['original_backup_policy']
    previous=data.get('cleanup',{})
    if previous.get('pending') and previous.get('policy')!=policy:
        log.warning('清理策略已改变，保留未完成清理记录和备份，请先检查原清理计划。')
        return dict(status='warning',reason='清理策略变化，已保留原计划与副本',pending=previous['pending'])
    inventory={}
    for private in ('.partials','.originals'):
        directory=folder/private
        try:
            with __import__('os').scandir(directory) as it:entries=list(it)
        except FileNotFoundError:continue
        # Validate the directory once even when it contains no owned candidates.
        if directory.is_symlink() or (hasattr(directory,'is_junction') and directory.is_junction()):
            raise ValueError('cleanup refuses linked directory')
        inventory.update({private+'/'+entry.name:entry for entry in entries})
    # A case variant on SMB must not hide a checkpoint from the ordinary pass.
    activity={name.casefold() for name in inventory}
    pages=copy.deepcopy(data['pages'])
    pending={}
    deferred=[]
    warnings=[]
    ranges=opts.get('download_range')
    def selected(key):return not ranges or any(a<=int(key)<=b for a,b in ranges)
    review=opts.get('_review') is not None
    notices=cleanup_log.Notices(inventory)
    if strict:
        if previous.get('versions') or any(n.endswith(('.resume','.final')) or
                (n.startswith('.partials/quality-') and n.endswith('.part')) for n in activity):
            return dict(status='deferred', reason='存在续传、升级或历史版本事务')
        if previous.get('pending') and previous.get('policy') != policy:
            return dict(status='deferred', reason='存在其他备份清理计划')
        if not inventory and not previous.get('pending'):
            return dict(status='completed', removed_files=0, freed_bytes=0)
        opts['legacy_cleanup_policy'] = 'duplicates'
    reserved,groups,delayed=versions.prepare(folder,data,good,opts,session,inventory,selected,notices)
    if review and previous.get('pending'):
        return dict(status='deferred',reason='请先恢复之前的清理计划')
    if review:reserved.update(inventory)
    sweep,finals=cleanup_complete.prepare(folder,data,good,opts,session,inventory,reserved,notices,log)
    # A referenced path excluded by the whole-gallery pass must not re-enter
    # via the older digest-based path or a stale interrupted plan.
    def canonical(path):return str(path).replace('\\','/').casefold()
    files={canonical(value) for value in data.get('known_files',{}).values() if value}
    files.update(canonical(item['file']) for item in pages.values() if item.get('file'))
    refs=versions.referenced(data)
    for name in inventory:
        if name in reserved:continue
        if canonical(name) in files or (name.startswith('.partials/') and canonical(name) in refs):
            reserved.add(name)
            notices.add(name,'policy','当前清单仍引用该文件')
    originals={}
    for key,item in pages.items():
        if item.get('original') and item['original']!=item['file']:originals.setdefault(canonical(item['original']),[]).append(key)

    digests={}
    wanted=set()
    for key,item in pages.items():
        if key not in good or not selected(key):continue
        wanted.add('.partials/%06d.part'%int(key))
        original=item.get('original')
        if original and (policy=='never' or (policy=='converted-only' and item.get('original_sha256',item['sha256'])==item['sha256'])):
            wanted.add(str(original).replace('\\','/'))
    # Recovered entries are checked for canonical names and identity below
    # before being read. Never open a path solely because a journal supplied it.
    paths=[name for name in wanted if name in inventory and name not in reserved]
    def digest_candidate(name):
        try:return _digest(_private(folder,name),session)
        except InterruptedError:raise
        except Exception as exc:return exc
    if paths:
        session._filesystem_progress.update('核对候选文件',0,len(paths))
        with ThreadPoolExecutor(max_workers=min(session.options['io_threads'],len(paths)),thread_name_prefix='xeh-clean-hash') as pool:
            futures={pool.submit(digest_candidate,name):name for name in paths}
            for number,future in enumerate(as_completed(futures),1):
                _cancel(session);digests[futures[future]]=future.result()
                session._filesystem_progress.update('核对候选文件',number,len(paths))

    def candidate(relative, expected, page, owners=None):
        normalized=str(relative).replace('\\','/')
        parts=normalized.split('/')
        if len(parts)!=2 or parts[0] not in ('.partials','.originals') or parts[1] in ('','.','..'):raise ValueError('unsafe cleanup candidate')
        if normalized in reserved or review:return False
        if strict and (page not in good or expected != good[page]['sha256']
                       or cleanup_complete._match(normalized) != page):
            if normalized in inventory:
                notices.add(normalized, 'unconfirmed', '缺少与当前成品一致的来源证据', page)
            return False
        if normalized not in inventory:return not strict
        if versions.active(activity,int(page)):
            notices.add(normalized,'unconfirmed','活动续传或升级文件仍存在',page)
            return False
        path=folder/relative
        try:
            result=digests.get(normalized)
            if result is None:result=_digest(_private(folder,relative),session)
            if isinstance(result,Exception):raise result
            digest,stamp=result
        except FileNotFoundError:return True
        if strict and versions.normal_file(path) != stamp:
            raise ValueError('暂存副本身份已变化')
        if digest!=expected and (strict or not (path.parent.name=='.partials' and stamp[0]==0)):
            notices.add(normalized,'unconfirmed','文件哈希与当前清单记录不同',page)
            return False
        pending[str(relative)]=dict(path=str(relative),sha256=digest,signature=stamp,page=str(page),owners=list(owners or [str(page)]))
        return True

    for entry in previous.get('pending',[]):
        key=str(entry.get('page',''))
        relative=str(entry['path']).replace('\\','/')
        if (not key.isdecimal() or cleanup_complete._match(relative)!=key or
                not (relative.startswith('.originals/') or relative=='.partials/%06d.part'%int(key))
                or relative.casefold() in refs):
            # Currently referenced originals are reconsidered only by the live
            # owner loop below, including all owners and their retention rules.
            if relative.casefold() not in refs:
                notices.add(relative,'unconfirmed','旧清理计划路径与页码不符，已忽略',key)
            continue
        if strict and (key not in good or entry.get('owners') != [key] or
                       entry.get('sha256') != good[key]['sha256']):
            return dict(status='deferred', reason='存在无法按当前成品核实的旧计划')
        if relative in inventory:
            try:unchanged=versions.normal_file(_private(folder,relative))==entry.get('signature')
            except (OSError,ValueError):unchanged=False
            if not unchanged:
                notices.add(relative,'unconfirmed','中断后文件发生变化，已保留',key)
                reserved.add(relative)
                deferred.append(entry)
                continue
        if any(owner not in good or not selected(owner) for owner in entry.get('owners',[key])):deferred.append(entry);continue
        expected=pages[key].get('original_sha256') or pages[key]['sha256']
        candidate(entry['path'],expected,key,entry.get('owners'))

    for number,(key,item) in enumerate(pages.items()):
        session._filesystem_progress.update('核对副本',number,len(pages))
        if key not in good or not selected(key):continue
        _cancel(session)
        source_hash=item.get('original_sha256') or item['sha256']
        raw='.partials/%06d.part'%int(key)
        candidate(raw,source_hash,key)
        original=item.get('original')
        if not original or original==item['file']:continue
        same=source_hash==item['sha256']
        discard=policy=='never' or (policy=='converted-only' and same)
        if not discard:
            owned=str(original).replace('\\','/')
            if owned in inventory and not review:notices.add(owned,'policy','按原图备份策略保留',key)
            continue
        # Original backup paths must be both manifest-owned and downloader-shaped.
        source=Path(original.replace('\\','/'))
        match=re.fullmatch(r'(\d{6,})(?:-[a-f0-9]{12})?\.source',source.name)
        if source.parent.as_posix()!='.originals' or not match or int(match[1])!=int(key):
            warnings.append('原图路径不属于可自动清理的格式，保留：'+str(original));continue
        owners=originals.get(canonical(original),[])
        # A manifest can move between POSIX and Windows. Group all spellings
        # of a source before applying the retention policy to any one owner.
        if any(pages[owner]['original'].replace('\\','/')!=source.as_posix() for owner in owners):
            notices.add(original,'unconfirmed','多个页面的原件路径大小写或写法冲突',key)
            continue
        if strict and owners != [key]:
            notices.add(original,'policy','失效画廊保留多页共享的来源文件',key)
            continue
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
    known={str(item['original']).replace('\\','/') for item in data['pages'].values() if item.get('original')}
    known.update('.partials/%06d.part'%int(key) for key in pages)
    known.update(str(entry['path']).replace('\\','/') for entry in plan+deferred)
    for key,item in pages.items():
        digest=item.get('retained_source_sha256')
        if not digest or review:continue
        _,source=versions.names(int(key))
        if source in sweep:
            pages[key].pop('retained_source_sha256',None)
            continue
        if source in inventory:
            known.add(source)
            try:versions.check_old(folder,source,digest,None,session)
            except InterruptedError:raise
            except (OSError,ValueError):notices.add(source,'unconfirmed','历史来源文件已变化',key)
            else:notices.add(source,'policy','按策略保留一份历史来源',key)
    for name in sorted(inventory.keys()-known-reserved):
        notices.add(name,'unconfirmed','未确认归属的文件或目录')
    planned=[record for record,_,_ in groups]
    if strict:
        cleanup_complete.check_transactions(folder)
        cleanup_complete.check_transfers(folder, {})
        if manifests.load(folder, opts) != data:
            raise ValueError('失效画廊清单在检查期间发生变化')
        cleanup_complete._check_finals(folder, good, session)
    if dry_run:
        cleanup_complete.execute(folder,sweep,finals,session,notices,True,log)
        stage_files,stage_bytes,stage_warnings=(0,0,[]) if review or strict else _clean_stages(folder,good,selected,session,dry_run=True)
        for record,names,_ in groups:
            for name in names:notices.add(name,'candidate','预计清理旧版副本',record['page'],record['files'][name][0])
        for entry in plan:notices.add(entry['path'],'candidate','预计清理暂存或重复副本',entry['page'],entry['signature'][0])
        warnings.extend(stage_warnings)
        candidates=[r for r in notices.rows.values() if r['state']=='candidate']
        result=dict(status='preview',files=len(candidates)+stage_files,bytes=stage_bytes+sum(r['bytes'] for r in candidates),
                    removed_files=0,freed_bytes=0,warnings=warnings)
        return notices.finish(result,opts,warnings)
    if strict and not plan and not previous.get('pending'):
        return notices.finish(dict(status='completed',removed_files=0,freed_bytes=0,
                                   pending=[],warnings=warnings),opts,warnings)
    if review and not groups and not previous.get('versions'):
        return notices.finish(dict(status='completed',removed_files=0,freed_bytes=0,
                                   pending=[],warnings=warnings),opts,warnings)
    if library:
        library.protect(folder,data['gid'],opts,require_manifest=True)
    # Persist both plans before deleting anything. Resume reconciles missing paths.
    data.update(pages=pages,cleanup=dict(status='pending',policy=policy,pending=plan+deferred,
                                         versions=planned+delayed,warnings=warnings))
    atomic_json(folder/MANIFEST,data)
    cleanup_complete.check_transactions(folder)
    if strict:
        committed = versions.normal_file(folder / manifests.NAME)
    versions.execute(folder,data,session,groups,delayed,notices)
    cleanup_complete.execute(folder,sweep,finals,session,notices,False,log)
    remaining=list(deferred)
    for number,entry in enumerate(plan):
        session._filesystem_progress.update('已核对暂存副本处置结果',number,len(plan))
        _cancel(session)
        if strict and versions.normal_file(folder / manifests.NAME) != committed:
            raise ValueError('清理期间清单发生变化，停止处置')
        try:
            with session.runtime.io_lease(session.options,session._cancel):
                path=_private(folder,entry['path'])
                try:current=versions.normal_file(path)
                except FileNotFoundError:
                    notices.add(entry['path'],'missing','执行时已不存在，未计入删除')
                    continue
                if current!=entry['signature']:
                    notices.add(entry['path'],'unconfirmed','计划后文件发生变化')
                    remaining.append(entry);continue
                for owner in entry.get('owners',[entry['page']]):
                    item=good[owner]
                    final=folder/item['file']
                    cached=session.cache.get(session._key(final))
                    if (not cached or cached[1].get('sha256')!=item['sha256']
                            or versions.normal_file(final)!=list(cached[0])):
                        raise ValueError('成品在核验后变化')
                    versions.require_idle(folder,int(owner))
                if strict:
                    cleanup_complete.check_transactions(folder)
                    if entry['sha256'] != item['sha256']:
                        raise ValueError('副本与当前成品不一致')
                _cancel(session)
                path.unlink()
                notices.add(entry['path'],'removed','暂存或重复副本已删除',entry['page'],current[0])
        except InterruptedError:raise
        except (OSError,ValueError) as exc:
            notices.add(entry['path'],'failed','操作未确认（%s）'%type(exc).__name__,entry['page'])
            remaining.append(entry)
    _cancel(session)
    removed,freed,stage_warnings=(0,0,[]) if review or strict else _clean_stages(folder,good,selected,session)
    warnings.extend(stage_warnings)
    for entry in notices.rows.values():
        if entry['state']=='removed':
            removed+=1;freed+=entry['bytes']
    for name in ('.partials','.originals'):
        _cancel(session)
        if (review or strict) and not any(r['path'].startswith(name+'/') and r['state']=='removed'
                              for r in notices.rows.values()):continue
        directory=folder/name
        if directory.is_dir() and not directory.is_symlink() and not (hasattr(directory,'is_junction') and directory.is_junction()):
            try:remove_empty_directory(directory)
            except OSError:pass  # Never recurse over unrecognized data.
    _cancel(session)
    session._filesystem_progress.update('清单收尾',len(plan),len(plan))
    summary=dict(status='warning' if warnings or remaining or delayed else 'completed',policy=policy,pending=remaining,
                 versions=delayed,removed_files=removed,freed_bytes=freed,warnings=warnings)
    data['cleanup']=summary
    if strict and versions.normal_file(folder / manifests.NAME) != committed:
        raise ValueError('清理期间清单发生变化，保留恢复记录')
    atomic_json(folder/MANIFEST,data)
    # Successful full galleries need no duplicate check cache. Incomplete work keeps it.
    _cancel(session)
    if not strict and not review and not remaining and not delayed and data.get('complete') and not opts['keep_check_cache_after_success']:
        session.flush_cache()
        cache=folder/'.xeh-check-cache.json'
        try:
            cache.unlink(missing_ok=True)
            if session.cache_path and session.cache_path.resolve()==cache.resolve():session.cache_path=None
        except OSError as exc:
            warnings.append('校验缓存清理失败：'+str(exc));summary['status']='warning'
            atomic_json(folder/MANIFEST,data)
    notices.finish(summary,opts,warnings)
    return summary


def cleanup_existing(root, options, log, ids=None, dry_run=False, *, scopes=None, library=None):
    from .naming import manifest_paths
    root=Path(root).resolve();rows=[];runtime=VerificationRuntime()
    options=configuration.resolve(options)
    from .gallery_roots import Library, enabled
    if enabled(options):
        if not library:library=Library(options)
        if scopes is None:scopes=library.scopes()
    options['verify_level']='full'
    review_path=options.get('legacy_cleanup_audit')
    audit=versions.read_audit(review_path,ids) if review_path else None
    # Audit selection and duplicate checks must span both roots before the first deletion.
    paths = []
    for base, opts in scopes or [(root, options)]:
        base = Path(base).resolve()
        if manifests.exists(base):paths.append(manifests.path(base))
        paths.extend(manifest_paths(base, opts))
    try:
        if audit:
            selected={}
            for path in paths:
                gid=str(manifests.load(path,options)['gid'])
                if gid not in ids:continue
                if gid in selected:raise ValueError('同一画廊 ID 对应多个目录，取消历史清理')
                selected[gid]=path
            if set(selected)!=ids:raise ValueError('所选画廊目录不完整')
            paths=list(selected.values())
        for path in paths:
            data=manifests.load(path,options)
            gid=str(data['gid'])
            if ids and gid not in ids:continue
            if audit:
                if gid not in ids:raise ValueError('核查期间画廊归属变化')
                options['_review']=audit[gid]
            cache=None if dry_run or audit else path.parent/'.xeh-check-cache.json'
            with VerificationSession(options,cache,log.info,resume=bool(cache),runtime=runtime) as session:
                session.library = library
                log.info('[画廊清理] GID %s · %s',gid,'仅预览，不执行删除' if dry_run else '核对文件')
                if (path.parent/'.xeh-quality-commit.json').exists():
                    log.warning('[等待恢复] 升级事务尚未完成，本次未删除文件。')
                    rows.append(dict(gid=str(data['gid']),status='deferred',reason='resume quality upgrade first'));continue
                if (path.parent/'.xeh-name-migration.json').exists():
                    log.warning('[等待恢复] 改名事务尚未完成，本次未删除文件。')
                    rows.append(dict(gid=str(data['gid']),status='deferred',reason='finish filename migration first'));continue
                good,errors=verify_manifest(path.parent,data,session)
                data.update(complete=not errors)
                cleanup=clean(path.parent,data,good,options,session,log,dry_run)
                if not dry_run and not audit:
                    from datetime import datetime,timezone
                    data['last_verification']=dict(status='failed' if errors else 'passed',checked_at=datetime.now(timezone.utc).isoformat(),total=data['total'],valid=len(good),errors=errors,level='full')
                    atomic_json(path,data)
                rows.append(dict(gid=str(data['gid']),path=str(path.parent),status='partial' if errors else (
                                     'warning' if cleanup.get('status') in ('deferred','warning') else 'passed'),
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
            if not dry_run:marker.unlink();remove_empty_directory(directory)
        except InterruptedError:raise
        except (OSError,ValueError,KeyError,TypeError) as exc:warnings.append('未知/未确认转换暂存，保留：%s (%s)'%(directory.name,exc))
    return removed,freed,warnings
