"""Verification hooks used by the original Task/CLI/RPC pipeline."""
import json
from . import manifest as manifest_store
from .errors import PageError
import os
from pathlib import Path
import shutil
import tempfile
import time

from .integrity import (MANIFEST, atomic_json, find_gallery, inspect_image,
                        legacy_pages, local_path, store_image, verify_manifest,
                        archive_gallery, check_zip)
from .check_engine import VerificationSession


def get_session(task):
    if not hasattr(task, '_verifier'):
        task._verifier = VerificationSession(task.config,
            Path(task.get_fpath()) / '.xeh-check-cache.json', task.logger.info,
            runtime=getattr(task,'_verification_runtime',None), resume=True)
        elapsed=getattr(task,'_directory_seconds',0.)
        task._verifier.stats['directory_seconds']+=elapsed
        task._verifier.started-=elapsed
        task._directory_seconds=0.
    if getattr(task,'_library',None):
        task._verifier.library = task._library
    if getattr(task,'_verification_cancel_requested',False): task._verifier.request_cancel()
    return task._verifier


def folder_for(task):
    if not hasattr(task, '_verified_path'):
        started=time.perf_counter()
        from .naming import gallery_path
        meta = dict(task.meta, gid=str(task.gid), url=task.url)
        library = getattr(task, '_library', None)
        path = library.bind(task, meta) if library else None
        root = Path(task.config['dir']).resolve()
        task._verified_path = str(path or find_gallery(root, meta, task.config, index=getattr(task,'_gallery_index',None)))
        if not Path(task._verified_path).resolve().is_relative_to(root):raise ValueError('gallery escaped download root')
        if getattr(task,'_background_manager',None):task._background_manager.reserve_folder(task._verified_path,task)
        try:
            proposed, decision = gallery_path(root,meta,task.config)
            decision.update(actual_path=task._verified_path, reused=Path(task._verified_path).exists() or (task.config.get('make_archive') and Path(task._verified_path+'.zip').exists()))
        except ValueError as exc:
            decision = dict(template=task.config.get('gallery_name','{title}'),actual_path=task._verified_path,
                            reused=True, proposal_error=str(exc))
        task._naming_decision = decision
        getattr(task.logger,'detail',task.logger.info)('Gallery naming: %s -> %s' % (decision['template'],task._verified_path))
        task._directory_seconds=time.perf_counter()-started
    return task._verified_path


def _name_error(exc):
    import errno
    return getattr(exc, 'winerror', None) in (123, 206) or exc.errno == errno.ENAMETOOLONG


def ensure_gallery_folder(task):
    """Only retry a failed initial mkdir, never redirect an active gallery."""
    from .naming import retry_paths, invalidate_index
    library = getattr(task, '_library', None)
    if library and hasattr(task, '_verified_path') and not getattr(task, '_existing_gallery', False):
        # A cached proposal can predate a move into either auxiliary root.
        del task._verified_path
    folder = Path(task.get_fpath())
    decision = getattr(task, '_naming_decision', {})
    if getattr(task, '_verification_cancel_requested', False):
        raise InterruptedError('gallery creation cancelled')
    try:
        if library:
            from .gallery_roots import LibraryChanged
            root = Path(task.config['dir'])
            library.require(root)
            if library.excludes(task.gid,refresh=True):
                raise LibraryChanged('画廊已移入待删除目录')
            existing = getattr(task,'_existing_gallery',False) or root == library.finished
            if existing and not folder.is_dir() and not (task.config.get('make_archive') and Path(str(folder)+'.zip').is_file()):
                raise LibraryChanged('已识别画廊已移走，不重新创建')
            if hasattr(task,'_verifier') and task._verifier.cache_path != folder/'.xeh-check-cache.json':
                # Never flush a precheck into a previous location or reuse its
                # image validation after a change of directory.
                task._verifier.cache_path = None
                task._verifier.close()
                del task._verifier
                task.logger.info('画廊位置已改变，按新路径重新校验。')
            if not existing or not folder.is_dir():
                folder.mkdir(parents=not existing, exist_ok=existing)
                task._existing_gallery = True
        else:
            folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        if (not _name_error(exc) or not decision or decision.get('reused')
                or getattr(task, '_verifier', None) or getattr(task, '_verification', None)):
            raise
        root = Path(task.config['dir']).resolve()
        meta = dict(task.meta, gid=task.gid)
        error = exc
        for candidate, new_decision in retry_paths(root,meta,task.config,folder):
            if getattr(task, '_verification_cancel_requested', False):
                raise InterruptedError('gallery creation cancelled')
            from .gallery_roots import check_target
            check_target(candidate, task.config)
            resolved = candidate.resolve()
            if not resolved.is_relative_to(root) or resolved==root:
                raise ValueError('fallback escaped download root')
            if getattr(task, '_background_manager', None):
                task._background_manager.reserve_folder(candidate,task)
            # A stale index or a second writer must never cause adoption by name.
            from .batch_index import exists
            if task.config.get('make_archive') and exists(Path(str(candidate)+'.zip')):
                raise FileExistsError('fallback conflicts with ZIP: '+str(candidate))
            if getattr(task, '_verification_cancel_requested', False):
                raise InterruptedError('gallery creation cancelled')
            task.logger.warning('创建画廊目录失败（%s），重试 %d UTF-8 字节：%s',
                                error, len(candidate.name.encode()), candidate.name)
            try:
                candidate.mkdir(parents=True, exist_ok=False)
            except OSError as retry_error:
                if not _name_error(retry_error):
                    raise
                error = retry_error
                continue
            folder = candidate
            if library:task._existing_gallery = True
            task._verified_path = str(folder)
            decision = dict(new_decision, actual_path=str(folder), reused=False, fallback=True)
            task._naming_decision = decision
            invalidate_index(root)
            task.logger.info('目录名称重试成功，已创建目录（%d UTF-8 字节）',len(folder.name.encode()))
            break
        else:
            raise error
    task.logger.info('保存目录：%s',folder)
    if decision.get('truncated') and not decision.get('reused'):
        task.logger.info('已精简目录名称，实际长度 %d UTF-8 字节',len(folder.name.encode()))
    if getattr(task, '_verification_cancel_requested', False):
        raise InterruptedError('gallery creation cancelled')
    return folder



def raw_path(task, fid):
    folder = Path(task.get_fpath()) / '.partials'
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / ('%06d.part' % fid))


def selected(task, fid):
    ranges = task.config.get('download_range')
    return not ranges or any(start <= fid <= end for start, end in ranges)


def scan(task):
    task.log_stage('local','2/4 检查本地文件')
    preparation_started=time.perf_counter()
    task._current_images_complete=False
    from .const import TASK_STATE_FINISHED
    folder = ensure_gallery_folder(task)
    path = manifest_store.path(folder)
    if not path.exists() and any((folder/name).exists() for name in ('.xeh-name-migration.json','.xeh-original-commit.json','.xeh-quality-commit.json',manifest_store.STATE)):
        raise ValueError('rename transaction exists but its manifest is missing; refusing image download')
    if not path.exists() and task.config.get('make_archive'):
        from .integrity import readable_archives
        archive_sources=(task._gallery_index.readable_archives(task.gid) if getattr(getattr(task,'_gallery_index',None),'archives',False) else readable_archives(Path(task.config['dir'])))
        for archive_path, archive in archive_sources:
            with archive:
                if not manifest_store.archive_name(archive):
                    continue
                archived = manifest_store.load_archive(archive,task.config)
                if str(archived.get('gid')) != str(task.gid):
                    continue
                for item in archived.get('pages', {}).values():
                    if item['file'] in archive.namelist():
                        content = archive.read(item['file'])
                        inspect_image(content)
                        dest = local_path(folder, item['file'])
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(content)
                    if item.get('original') and item['original'] in archive.namelist():
                        content = archive.read(item['original'])
                        info = inspect_image(content)
                        if info['sha256'] == item.get('original_sha256'):
                            dest = local_path(folder, item['original'])
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(content)
                atomic_json(path, archived)
                break
    if path.exists():
        data = manifest_store.load(path,task.config)
        if str(data['gid']) != str(task.gid):
            raise ValueError('gallery ID mismatch')
    else:
        from .local_adoption import discover
        pages,unknown=discover(folder,task.gid,task.meta['total'])
        if unknown and len(pages)<task.meta['total']:
            resolver=getattr(task,'_local_mapping_resolver',None)
            if resolver:pages=resolver(folder,pages,unknown)
            else:raise ValueError('legacy files need explicit page mapping; refusing to redownload everything')
        data = dict(gid=str(task.gid), url=task.url, title=task.meta['title'], pages=pages)
    manifest_store.pack(data)  # Reject unregistered legacy fields before metadata updates or renames.
    data['total'] = task.meta['total']
    from .naming import metadata
    data['metadata'] = metadata(task.meta, task.gid, task.url)
    data['naming'] = getattr(task,'_naming_decision',{})
    data.setdefault('known_files', {}).update({k: v['file'] for k, v in data['pages'].items()})
    data=manifest_store.bind(data,task.config)
    task._verification = data
    preparation=max(0.,time.perf_counter()-preparation_started-getattr(task,'_directory_seconds',0.))
    created=not hasattr(task,'_verifier')
    session = get_session(task)
    session.stats['preparation_seconds']+=preparation
    if created:session.started-=preparation
    from .image_names import recover, migrate
    from .original_commit import recover as recover_original
    from .quality_upgrade import recover as recover_quality
    recover_quality(folder,data,session)
    recover_original(folder,data,session)
    recover(folder,data,session,task.logger)
    from .local_adoption import discover
    adopted,unknown=discover(folder,task.gid,data['total'],data['pages'])
    data['pages']=adopted
    present={entry.name for entry in folder.iterdir() if entry.is_file()}
    physically_complete=all(str(n) in adopted and adopted[str(n)]['file'] in present for n in range(1,data['total']+1))
    if unknown and not physically_complete:
        resolver=getattr(task,'_local_mapping_resolver',None)
        if resolver:data['pages']=resolver(folder,adopted,unknown);unknown=[]
        else:raise ValueError('legacy files need explicit page mapping; refusing to download over local candidates')
    good, errors = verify_manifest(folder, data, inspector=session)
    if task.config.get('download_ori') and not getattr(task,'_quality',None):
        # Legacy Task-only API keeps the original request-mode cache contract.
        # It does not attach source evidence or assert a quality result.
        for key,item in list(good.items()):
            if not item.get('download_ori',False):
                del good[key]
                errors[key]='original-resolution download requested; source unverified'
    # Existing checksum/source evidence can repair a bad mapping from a retained original
    # or an extra local file. Never download before trying these trustworthy candidates.
    from .local_adoption import page_hint
    for key,item in list(data['pages'].items()):
        if key not in errors:continue
        if task.config.get('download_ori') and not getattr(task,'_quality',None) and not item.get('download_ori',False):continue
        expected=item.get('original_sha256') or item.get('sha256')
        if not expected:continue
        if task.config.get('image_format','original')=='original' and item.get('conversion',{}).get('target') not in (None,'original') and not item.get('original_sha256'):continue
        candidates=[]
        if item.get('original'):candidates.append(item['original'])
        candidates += [name for name in unknown if name==item.get('source_name') or page_hint(name,task.gid)==key]
        for candidate in dict.fromkeys(candidates):
            try:
                source=local_path(folder,candidate)
                if session.inspect(source)['sha256']!=expected:continue
                from .image_names import source_name
                original_name,origin=source_name(item,task.gid,key)
                restored=materialize(task,source,int(key),original_name)
                if item.get('source_quality'):
                    restored['source_quality']=item['source_quality']
                restored.update(download_ori=item.get('download_ori',False),source_name=original_name,source_name_origin=origin)
                good[key]=restored;del errors[key];break
            except InterruptedError:raise
            except Exception:continue
    if unknown and errors:raise ValueError('unmapped local files coexist with failed pages; refusing blind image download')
    if getattr(task,'_quality',None):
        # Retain just the page numbers, before invalid rows are removed. A
        # missing path and a present file that failed validation differ.
        task._quality.repairs = {int(k) for k in errors
                                 if data['pages'].get(k,{}).get('file') in present}
    data['pages'] = good
    task._flist_done = set()
    for fid in range(1, data['total'] + 1):
        key = str(fid)
        if not selected(task, fid):
            task._flist_done.add(fid)
        elif key in good:
            item = good[key]
            target = task.config.get('image_format', 'original')
            expected = {'jpg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}.get(target)
            if target=='original' and item.get('original_retention')=='discarded' and item.get('conversion',{}).get('target') not in (None,'original'):
                raise ValueError('original encoding was not retained; restore requires the source again')
            restore_original = target == 'original' and item.get('original') and item.get('conversion', {}).get('target') not in (None, 'original')
            quality_changed = target == 'jpg' and item.get('conversion', {}).get('target') == 'jpg' and item.get('conversion', {}).get('quality') != task.config.get('image_quality', 95)
            converted = bool((expected and item['format'] != expected) or restore_original or quality_changed)
            if converted:
                source = local_path(folder, item.get('original', item['file']))
                if not source.exists():
                    if restore_original:
                        raise ValueError('retained original is unavailable for restoring original encoding')
                    source = local_path(folder, item['file'])
                from .image_names import source_name
                original_name, origin = source_name(item,task.gid,key)
                updated = materialize(task, source, fid, original_name)
                if item.get('source_quality'):
                    updated['source_quality']=item['source_quality']
                updated.update(download_ori=item.get('download_ori', False), source_name=original_name, source_name_origin=origin)
                item = updated
                data['pages'][key] = item
            if task.config.get('image_name_mode') is None and task.config.get('rename_ori') and item.get('source_name') and not converted:
                rename_original(folder, data, key, item, task.config)
                item.update(session.remember(local_path(folder, item['file']), item))
            task.renamed_map[fid] = item['file']
            task._flist_done.add(fid)
    from .gallery_migration import maybe_relocate
    folder=maybe_relocate(task,data,good,session)
    path=folder/MANIFEST
    if task.config.get('check_image_names',False):
        task._verification['image_naming'] = migrate(folder,data,good,task.config,session,task.logger)
        for key,item in good.items():
            task.renamed_map[int(key)] = item['file']
    # Only the verified pages present before downloading can be restart
    # candidates. Do not hash every page again or persist a new index.
    task._duplicate_sizes = {}
    if not task.config.get('download_ori') and len(task._flist_done) < data['total']:
        for key, item in good.items():
            if item.get('conversion', {}).get('target', 'original') == 'original' and item.get('bytes'):
                task._duplicate_sizes.setdefault(item['bytes'], []).append(int(key))
    task.meta['finished'] = len(task._flist_done)
    atomic_json(path, data)
    if data.get('naming',{}).get('truncated') and not data['naming'].get('reused'):
        task.logger.info('完整原标题及元数据已保存至 Manifest')
    if getattr(task, '_quality', None):
        task.logger.info('本地完整性：%d/%d 页有效，选定范围缺失或未通过校验 %d 页，画质另行检查。' %
                         (len(good), data['total'], data['total'] - task.meta['finished']))
        task._quality.execute(session)
        if getattr(task,'_batch_repair',None):
            return
    else:
        task.logger.info('Local validation: %d/%d pages; %d selected pages need download' %
                         (len(good), data['total'], data['total'] - task.meta['finished']))
    if task.meta['finished'] == data['total']:
        finish(task)
        task.state = TASK_STATE_FINISHED


def local_duplicate(task, imgurl):
    """Match the actual image URL, never a filename or a short page token."""
    import hashlib
    from .const import RE_IMGHASH
    matches = RE_IMGHASH.findall(imgurl)
    if not matches:
        return None
    digest, size = matches[-1][:2]
    for fid in getattr(task, '_duplicate_sizes', {}).get(int(size), ()):
        item = task._verification['pages'][str(fid)]
        path = local_path(Path(task.get_fpath()), item['file'])
        sha1 = hashlib.sha1(usedforsecurity=False)
        with path.open('rb') as stream:
            while block := stream.read(1024 * 1024):
                if getattr(task, '_verification_cancel_requested', False):
                    raise InterruptedError('duplicate check cancelled')
                sha1.update(block)
        if sha1.hexdigest() == digest:
            return fid
    return None


def stage_duplicate(task, source_id, fid):
    """Duplicate the verified original bytes before the ordinary page commit."""
    from .gallery_cleanup import _private
    folder = Path(task.get_fpath())
    item = task._verification['pages'][str(source_id)]
    if item.get('conversion', {}).get('target', 'original') == 'original':
        source = local_path(folder, item['file'])
        expected = item['sha256']
    else:
        source = local_path(folder, item['original'])
        expected = item['original_sha256']
    target = _private(folder, '.partials/%06d.part' % fid)
    target.parent.mkdir(exist_ok=True)
    session = get_session(task)
    if session._cancel.is_set():
        raise InterruptedError('duplicate page cancelled')
    # Replace stale scratch files without following a link or writing through
    # a hardlink. Every target still passes the configured image checks.
    target.unlink(missing_ok=True)
    session.retire_path(target)
    with source.open('rb') as src, target.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    if session.inspect(target)['sha256'] != expected:
        raise ValueError('duplicate source changed since verification')


def record(task, fid):
    with task._f_lock:
        folder = Path(task.get_fpath())
        source = Path(raw_path(task, fid))
        info = get_session(task).inspect(source)
        from .original_commit import receive
        direct=receive(task,source,fid,task.renamed_map.get(fid,'%06d'%fid),info)
        if direct is not None:
            task.renamed_map[fid]=direct['file']
            return
        original = folder / '.originals' / ('%06d.source' % fid)
        original.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, original)
        item = materialize(task, original, fid, task.renamed_map.get(fid, '%06d' % fid))
        item.update(download_ori=bool(task.config.get('download_ori')), source_name=task.renamed_map.get(fid, item['file']))
        task._verification['pages'][str(fid)] = item
        task._verification.setdefault('known_files', {})[str(fid)] = item['file']
        task.renamed_map[fid] = item['file']
        atomic_json(folder / MANIFEST, task._verification)


def rename_original(folder, data, key, item, options=None):
    from . import util
    from .naming import file_name
    original_name = str(Path(Path(item['source_name']).name).with_suffix(Path(item['file']).suffix))
    name = file_name(original_name,folder,options)
    used = {v['file'] for k, v in data['pages'].items() if k != key}
    if name in used:
        name = file_name(original_name,folder,options,collision='-%06d' % int(key))
    if name != item['file']:
        destination = folder / name
        counter = 1
        while destination.exists() and data.get('known_files', {}).get(key) != destination.name:
            destination = folder / file_name(original_name,folder,options,collision='-%06d-%d' % (int(key),counter))
            counter += 1
        os.replace(folder / item['file'], destination)
        if item.get('original_retention')=='same-as-final':item['original']=destination.name
        item['file'] = destination.name


def materialize(task, source, fid, source_name):
    """Convert in isolation, never use another page's final name as scratch."""
    from . import util
    folder = Path(task.get_fpath())
    data = task._verification
    source = Path(source)
    session = get_session(task)
    info = session.inspect(source)
    # Legacy files may not yet have a separate original. Preserve before replacing.
    if not source.is_relative_to(folder / '.originals'):
        backup = folder / '.originals' / ('%06d-%s.source' % (fid, info['sha256'][:12]))
        backup.parent.mkdir(exist_ok=True)
        if not backup.exists():
            shutil.copyfile(source, backup)
        source = backup
    from .integrity import staging_directory
    with staging_directory(folder) as staging:
        staged = Path(staging)
        item = store_image(source, staged, fid, task.config.get('image_format', 'original'),
                           task.config.get('image_quality', 95), inspector=session)
        from .image_names import render
        from .naming import file_name
        name = render(folder,task.gid,fid,task.meta['total'],source_name,Path(item['file']).suffix,task.config)
        owners = {entry['file']: key for key, entry in data['pages'].items()}
        destination = folder / name
        base = name
        counter = 1
        while (name in owners and owners[name] != str(fid)) or (
            destination.exists() and owners.get(name) != str(fid) and data.get('known_files', {}).get(str(fid)) != name):
            if task.config.get('image_name_mode') == 'id-index-original':
                raise FileExistsError('image naming conflict; refusing overwrite: ' + str(destination))
            name = file_name(base,folder,task.config,collision='-%06d-%d' % (fid,counter))
            destination = folder / name
            counter += 1
        os.replace(staged / item['file'], destination)
        item.update(session.remember(destination, item))
        item.update(file=destination.name, original=str(source.relative_to(folder)), original_sha256=info['sha256'], original_info=info)
        return item


def finish(task):
    with task._f_lock:
        return _finish(task)


def _finish(task):
    task.log_stage('final','4/4 最终完整性校验')
    folder = Path(task.get_fpath())
    session = get_session(task)
    good, errors = verify_manifest(folder, task._verification, inspector=session)
    task._last_verified_count=len(good)
    task._verification['errors']=errors
    if errors:task._current_images_complete=False
    selected_errors = {k: v for k, v in errors.items() if selected(task, int(k))}
    if selected_errors:
        raise PageError('verification failed: %s' % selected_errors)
    source_errors = {}
    if session.options['originals']:
        source_jobs = [(local_path(folder, item['original']), _original_baseline(item))
                       for item in good.values() if item.get('original')]
        session.check_many(source_jobs)
        for key, item in good.items():
            if not item.get('original'):
                continue
            try:
                original = session.inspect(local_path(folder, item['original']), _original_baseline(item))
                expected = item.get('original_sha256') or (item['sha256'] if item.get('conversion', {}).get('target') == 'original' else None)
                if expected and original['sha256'] != expected:
                    raise ValueError('original hash mismatch')
            except Exception as exc:
                source_errors[key] = str(exc)
    task._verification['source_errors'] = source_errors
    task._verification.update(pages=good, errors=errors, complete=not errors,
                              selected_complete=True, download_range=task.config.get('download_range'))
    task._current_images_complete=not errors
    if getattr(task, '_library', None):
        task._library.protect(folder, task.gid, task.config, require_manifest=True)
    atomic_json(folder / MANIFEST, task._verification)
    session.flush_cache()
    row = dict(gid=str(task.gid), url=task.url, input_url=getattr(task,'input_url',None) or task.url,title=task.meta['title'],images_complete=not errors,total=task.meta['total'], valid=len(good), errors=errors,
               status='warning' if source_errors else ('passed' if not errors else ('partial' if not selected_errors else 'failed')),
               source_errors=source_errors,
               checked_at=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
               verification=session.summary())
    quality = getattr(task,'_quality_result',None)
    if quality:
        row['quality']=quality
        if quality['issues']:
            row.update(status='warning', error='已有图片可用，部分页面画质待确认或升级')
            if quality['strict']:
                raise PageError('严格原图要求未满足，已有文件保留')
    if source_errors:
        write_report(task.config['dir'], [row], merge=True,options=task.config)
        raise PageError('retained originals failed validation: %s' % source_errors)
    if task.config.get('cleanup_temp_after_success',False):
        from .gallery_cleanup import clean
        from .gallery_roots import LibraryChanged
        try:
            cleanup_options=dict(task.config,_current_quality=quality,_expected_total=task.meta['total'])
            row['cleanup']=clean(folder,task._verification,good,cleanup_options,session,task.logger)
        except (InterruptedError,LibraryChanged):raise
        except Exception as exc:
            row['cleanup']=dict(status='warning',error=str(exc))
            task.logger.warning('图片已验证，临时清理未完成：%s；不会重新下载有效图片。',exc)
    row['verification']=session.summary()
    row['foreground_seconds']=max(0.,time.perf_counter()-getattr(task,'_foreground_started',session.started))
    row['image_naming']=task._verification.get('image_naming',{})
    if row.get('cleanup',{}).get('status') in ('warning','deferred') or row['image_naming'].get('unmapped'):row['status']='warning'
    task._verification['last_verification']={key:row[key] for key in ('status','checked_at','total','valid','errors','source_errors')}
    atomic_json(folder/MANIFEST,task._verification)
    write_report(task.config['dir'], [row], merge=True,options=task.config)
    metrics=session.summary()
    task.logger.info('Verified %s: %d/%d pages; selected range complete; %s; 前台%.2f秒，内容校验%.2f秒，校验池排队%.2f秒',
        task.gid,len(good),task.meta['total'],session.options['level'],row['foreground_seconds'],metrics['content_check_seconds'],metrics['queue_wait_seconds'])
    getattr(task.logger,'detail',task.logger.info)('Verification: %s; %d logical CPUs; %d file checks, %d cache hits, %d resumed; %.2fs' %
        (session.options['mode'], session.options['cores'], session.stats['checked'],
         session.stats['cache_hits'], session.stats['resumed'], session.summary()['active_seconds']))
    getattr(task.logger,'detail',task.logger.info)('Verification timing: %.2fs active, %.2fs session; %.2fs discover, %.2fs prepare, %.2fs state, %.2fs paths, %.2fs cache; %d pool creations/%d reuses' %
        (session.summary()['active_seconds'],session.summary()['session_age_seconds'],session.stats['directory_seconds'],session.stats['preparation_seconds'],session.stats['stat_seconds'],
         session.stats['path_seconds'],session.stats['cache_read_seconds']+session.stats['cache_write_seconds'],
         session.stats['pool_creations'],session.stats['pool_reuses']))
    getattr(task.logger,'detail',task.logger.info)('Verification workers (cumulative): %.2fs read, %.2fs decode, %.2fs hash; %.2fs pool setup, %.2fs queue wait; prefetch %.2f/%d MiB' %
        (session.stats['read'],session.stats['decode'],session.stats['hash'],session.stats['pool_setup_seconds'],
         session.stats['queue_wait_seconds'],session.stats['prefetch_peak_bytes']/(1024*1024),session.options['prefetch_mib']))
    getattr(task.logger,'detail',task.logger.info)('Verification scheduling: %.2fs cumulative budget wait; %d waiting peak; %d submitted peak, %d executing peak; %.2fs cumulative ready-to-worker delay; %.2fs parent CPU; %d frames decoded' %
        (session.stats['budget_wait_seconds'],session.stats['budget_wait_peak'],session.stats['submitted_peak'],
         session.stats['executing_peak'],session.stats['dispatch_seconds'],session.stats['parent_cpu_seconds'],session.stats['frames_checked']))
    return []


def progress_rows(tasks, status, options):
    """Persist a safe per-run snapshot before another gallery can start."""
    if not options.get('run_directory') or not options.get('verify_images'):
        return
    from datetime import datetime,timezone
    rows=[]
    for task in tasks:
        data=getattr(task,'_verification',{})
        quality=getattr(task,'_quality_result',None)
        row=dict(gid=str(getattr(task,'gid','')),url=task.url,status=status,
                 input_url=getattr(task,'input_url',task.url),title=getattr(task,'_display_title',''),
                 checked_at=datetime.now(timezone.utc).isoformat(),
                 total=task.meta.get('total',data.get('total')), valid=getattr(task,'_last_verified_count',None),
                 images_complete=bool(getattr(task,'_current_images_complete',False)),
                 phase=getattr(task,'_last_log_phase',None),quality=quality)
        if getattr(task,'skipped',False):
            row.update(status='skipped', reason='pending_delete')
        elif status in ('failed','paused','interrupted'):
            row['error']=getattr(task,'_last_error','任务中断，重新运行可恢复')
        from .unavailable import add_to_row
        add_to_row(task, row)
        rows.append(row)
    if rows:
        write_report(options['dir'],rows,merge=True,options=options)


def write_report(root, results, merge=False, options=None):
    """Serialize existing results only. This function never opens an image."""
    import html
    from .integrity import _json_write_lock
    from .run_history import report_root,failed_path
    source_root=root
    root = report_root(root,options)
    with _json_write_lock:
        if merge:
            try:
                previous = json.loads((root / 'check_report.json').read_text(encoding='utf-8'))
                if not isinstance(previous, list): previous = []
                previous = [row for row in previous if isinstance(row, dict) and row.get('status') in ('passed','failed','warning','partial','unmapped','interrupted','pending','running','paused','deferred','not-started','skipped')]
            except (OSError, ValueError): previous = []
            keys = {str(row.get('gid') or row.get('url') or row.get('path')) for row in results}
            results = [row for row in previous if str(row.get('gid') or row.get('url') or row.get('path')) not in keys] + results
        atomic_json(root / 'check_report.json', results)
        summaries=[]
        for row in results:
            clean=row.get('cleanup',{})
            if 'removed_files' not in clean:continue
            summaries.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in
                (row.get('gid',''),clean['removed_files'],clean.get('retained_files','未知'),
                 clean.get('failed_files','未知'),len(clean.get('versions',[]))+len(clean.get('pending',[]))))+'</tr>')
        table=('<h2>画廊清理</h2><table border="1"><tr><th>画廊 ID</th><th>已删除</th><th>已保留</th>'
               '<th>删除失败或待核</th><th>待恢复记录</th></tr>'+''.join(summaries)+'</table>') if summaries else ''
        (root / 'check_report.html').write_text('<meta charset="utf-8">'+table+'<p>每条记录按 checked_at 标识实际检查时间；下载模式仅更新当前画廊。</p><pre>' +
            html.escape(json.dumps(results, ensure_ascii=False, indent=2)) + '</pre>', encoding='utf-8')
        failed_path(source_root,options).write_text(''.join(row['url'] + '\n' for row in results
            if row.get('url') and row['status'] in ('failed','interrupted','unmapped')), encoding='utf-8')
    return results


def _original_baseline(item):
    baseline = dict(item.get('original_info') or {})
    if item.get('original_sha256'):
        baseline['sha256'] = item['original_sha256']
    elif item.get('conversion', {}).get('target') == 'original':
        baseline = dict(item)
    return baseline


def _zip_result(path, session):
    from .integrity import EXTENSIONS
    import zipfile
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if not manifest_store.archive_name(archive):
            members = [name for name in names if Path(name).suffix.lower() in EXTENSIONS]
            session.check_many([(path, None, member) for member in members])
            errors = {}
            for member in members:
                try: session.inspect(path, member=member)
                except Exception as exc: errors[member] = str(exc)
            return dict(path=str(path), status='failed' if errors else 'unmapped', checked=len(members), errors=errors)
        data = manifest_store.load_archive(archive,session.manifest_options)
        if type(data.get('total')) is not int or data['total'] <= 0 or not isinstance(data.get('pages'), dict):
            raise ValueError('invalid ZIP manifest')
        members = [item.get('file') for item in data['pages'].values()]
        jobs = [(path, item, item['file']) for item in data['pages'].values() if item.get('file') in names]
        if session.options['originals']:
            jobs += [(path, _original_baseline(item), item['original']) for item in data['pages'].values()
                     if item.get('original') in names]
        session.check_many(jobs)
        errors, source_errors, valid = {}, {}, 0
        ranges = data.get('download_range')
        for page in range(1, data['total'] + 1):
            key = str(page); item = data['pages'].get(key)
            if not item and ranges and not any(a <= page <= b for a, b in ranges): continue
            try:
                if not item or members.count(item['file']) != 1: raise ValueError('missing or duplicate page mapping')
                info = session.inspect(path, item, item['file'])
                if item.get('sha256') and info['sha256'] != item['sha256']: raise ValueError('hash mismatch')
                valid += 1
            except Exception as exc: errors[key] = str(exc)
            if item and session.options['originals'] and item.get('original'):
                try:
                    original = session.inspect(path, _original_baseline(item), item['original'])
                    if item.get('original_sha256') and original['sha256'] != item['original_sha256']: raise ValueError('original hash mismatch')
                except Exception as exc: source_errors[key] = str(exc)
        return dict(gid=str(data.get('gid', '')), path=str(path), total=data['total'], valid=valid,
                    errors=errors, source_errors=source_errors,
                    status='failed' if errors else ('warning' if source_errors else ('passed' if valid == data['total'] else 'partial')))


def check_directory(root, options=None, progress=None):
    """Explicit offline deep check. No network and no image/manifest writes."""
    from .integrity import EXTENSIONS
    root = Path(root)
    results, mapped = [], set()
    with VerificationSession(options, root / '.xeh-check-cache.json', progress, resume=True) as session:
        manifests = []
        from .naming import manifest_paths, gallery_directories
        for path in manifest_paths(root, options):
            mapped.add(path.parent)
            try:
                data = manifest_store.load(path,options)
                manifests.append((path, data))
            except Exception as exc: results.append(dict(path=str(path), status='failed', error=str(exc)))
        if (options or {}).get('run_directory'):
            session.attach_gallery_caches([path.parent for path,data in manifests])
        # Batch all galleries into a single bounded pool; do not start a pool per gallery.
        jobs = []
        from .integrity import manifest_files
        for path,data in manifests:
            try:
                stamp=__import__('time').perf_counter()
                paths=manifest_files(path.parent,data)
                session.stats['path_seconds']+=__import__('time').perf_counter()-stamp
                for key,file in paths.items():
                    item=data['pages'][key];jobs.append((file,item))
                    if session.options['originals'] and item.get('original'):
                        jobs.append((local_path(path.parent,item['original']),_original_baseline(item)))
            except Exception:pass  # Structural failures are reported per gallery below.
        if progress:
            progress('Checking %d files: %s, %s, logical CPUs %s' %
                     (len(jobs), session.options['level'], session.options['mode'], session.options['cpus']))
        if progress and session._resume_paths:
            progress('Resuming interrupted verification; unchanged completed files will be reused.')
        session.check_many(jobs)
        for path, data in manifests:
            try:
                good, errors = verify_manifest(path.parent, data, inspector=session)
                source_errors = {}
                if session.options['originals']:
                    for key, item in data['pages'].items():
                        if not item.get('original'): continue
                        try:
                            original = session.inspect(local_path(path.parent, item['original']), _original_baseline(item))
                            expected = item.get('original_sha256') or (item['sha256'] if item.get('conversion', {}).get('target') == 'original' else None)
                            if expected and original['sha256'] != expected: raise ValueError('original hash mismatch')
                        except Exception as exc: source_errors[key] = str(exc)
                results.append(dict(gid=str(data['gid']), url=data.get('url'), total=data['total'], valid=len(good),
                    errors=errors, source_errors=source_errors,
                    status='failed' if errors else ('warning' if source_errors else 'passed')))
            except Exception as exc: results.append(dict(path=str(path), status='failed', error=str(exc)))
        for folder in gallery_directories(root, options):
            if folder in mapped: continue
            files = [p for p in folder.iterdir() if p.suffix.lower() in EXTENSIONS and p.is_file()]
            if not files: continue
            session.check_many([(file, None) for file in files])
            errors = {}
            for file in files:
                try: session.inspect(file)
                except Exception as exc: errors[file.name] = str(exc)
            results.append(dict(path=str(folder), status='failed' if errors else 'unmapped', checked=len(files), errors=errors))
        archive_paths = (p for folder in [root]+list(gallery_directories(root, options)) for p in folder.glob('*.zip')) if (options or {}).get('make_archive',True) else ()
        from .gallery_roots import allowed
        for path in archive_paths:
            if not allowed(path, options):continue
            try: results.append(_zip_result(path, session))
            except Exception as exc: results.append(dict(path=str(path), status='failed', error=str(exc)))
        summary = session.summary()
    if (options or {}).get('run_directory') and not (options or {}).get('keep_check_cache_after_success'):
        # A normally completed full run must not turn into an indefinite resume cache.
        for path,data in manifests:
            try:(path.parent/'.xeh-check-cache.json').unlink(missing_ok=True)
            except OSError:pass
    # Pool shutdown and history writing are included in the final elapsed time.
    summary = session.summary()
    for row in results:
        row['checked_at'] = __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
        row['check_scope'] = 'final-and-original' if session.options['originals'] else 'final-images'
        row['check_level'] = session.options['level']
    if (options or {}).get('run_directory'):
        by_id={row.get('gid'):row for row in results if row.get('gid')}
        for path,data in manifests:
            row=by_id.get(str(data.get('gid')))
            if row:
                data['last_verification']={key:row[key] for key in ('status','checked_at','total','valid','errors','source_errors','check_level','check_scope') if key in row}
                atomic_json(path,data)
    write_report(root, results, options=options)
    from .run_history import report_root
    timing = report_root(root,options) / 'check_timing.json'
    if (options or {}).get('_multi_timings') is not None:
        values = options['_multi_timings']
        values.append(summary)
        combined = dict(summary, roots=values)
        for name in ('checked','resumed','quick_reused','frames_checked','bytes_read','errors',
                     'elapsed_seconds','active_seconds','worker_cpu_seconds','content_check_seconds'):
            combined[name] = sum(item.get(name,0) for item in values)
        atomic_json(timing, combined)
    else:atomic_json(timing, summary)
    if progress:
        progress('Verification complete: %d checks, %d resumed, %d quick reuse; %.2fs wall; %.2fs cumulative worker CPU' %
                 (summary['checked'], summary['resumed'], summary['quick_reused'], summary['elapsed_seconds'], summary['worker_cpu_seconds']))
    return results


def preview_names(root, options=None):
    """Read only local manifests. Missing historic metadata stays explicitly missing."""
    from .naming import manifest_paths, gallery_path
    root = Path(root).resolve()
    rows = []
    for path in manifest_paths(root, options):
        try:
            data = manifest_store.load(path,options)
            saved = data.get('metadata') or {}
            meta = dict(gid=str(data['gid']),title=saved.get('title_selected') or data.get('title',''),
                gnname=saved.get('title_main') or data.get('title',''),gjname=saved.get('title_jpn',''),
                tags=saved.get('tags',{}),total=data.get('total',0),category=saved.get('category',''),
                posted=saved.get('posted',''),uploader=saved.get('uploader',''))
            proposed, decision = gallery_path(root,meta,options)
            rows.append(dict(gid=meta['gid'],actual=str(path.parent),proposed=str(proposed),
                reused=True,metadata_available=bool(saved),naming=decision))
        except Exception as exc: rows.append(dict(path=str(path),error=str(exc)))
    return rows
