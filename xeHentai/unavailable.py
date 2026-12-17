"""A failed web lookup may still have a verifiable, self-contained local copy."""
from pathlib import Path
from . import configuration, manifest, gallery_cleanup, cleanup_complete
from .batch_index import GalleryIndex
from .check_engine import VerificationSession
from .cleanup_versions import normal_file, present
from .integrity import verify_manifest


LABELS = {'verified': '本地校验通过', 'partial': '文件缺失或校验未通过',
          'unresolved': '无法确认本地副本', 'off': '本地检查已关闭'}


def _check_path(root, folder):
    if folder == root or not folder.is_relative_to(root) or folder.resolve(strict=True) != folder:
        raise ValueError('本地目录不在已选下载根目录内')
    path = folder
    while path != root:
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('不处理链接或目录联接')
        path = path.parent


def _can_clean(opts, data):
    return (opts['unavailable_gallery_local_policy'] == 'verified-duplicates'
            and opts['cleanup_temp_after_success'] and opts['cleanup_superseded_images']
            and opts['legacy_cleanup_policy'] != 'report' and not opts['keep_previous_image']
            and opts['original_backup_policy'] != 'always' and not opts['download_range']
            and not data.get('download_range') and not data.get('errors')
            and not data.get('source_errors') and data.get('complete')
            and not opts.get('make_archive'))


def inspect_local(gid, options, log, *, task=None, dry_run=False):
    """Do not adopt loose files, guess a title, create an output folder, or open ZIPs."""
    opts = configuration.resolve(options)
    gid = str(gid)
    result = dict(status='unresolved', quality='unknown', valid=0, total=None)
    if not opts['verify_images'] or opts['unavailable_gallery_local_policy'] == 'off':
        return dict(result, status='off')
    root = Path(opts['dir']).resolve(strict=True)
    index = getattr(task, '_gallery_index', None)
    library = getattr(task, '_library', None)
    if library:
        index, folder = library.select({'gid':gid},dict(opts,make_archive=False),by_id=True)
        if not folder:
            return dict(result, reason='没有唯一匹配的本地目录')
        root = index.root
        opts['dir'] = str(root)
    if not index or index.root != root or index.archives:
        index = GalleryIndex(root, options=dict(opts, make_archive=False),
                             cancelled=lambda: getattr(task, '_verification_cancel_requested', False))
    folder = index.directory_hints([gid]).get(gid)
    if not folder:
        return dict(result, reason='没有唯一匹配的本地目录')
    manager = getattr(task, '_background_manager', None)
    if manager:
        manager.reserve_folder(folder, task)
    _check_path(root, folder)
    if present(folder / manifest.MIGRATION):
        return dict(result, reason='清单迁移尚未完成')
    cleanup_complete.check_transactions(folder)
    record = manifest.path(folder)
    if not present(record):
        return dict(result, reason='无本地清单')
    stamp = normal_file(record)
    data = manifest.load(folder, opts)
    manifest.pack(data)
    if str(data['gid']) != gid or data.get('pending_original_commits'):
        return dict(result, reason='清单标识不符或存在未完成的提交')
    for item in data['pages'].values():
        name = item.get('file', '')
        if not name or Path(name).name != name or any(c in name for c in ('/', '\\', ':')) or name.startswith('.'):
            return dict(result, reason='清单的正式文件路径无法安全核实')
        path = folder / name
        if present(path):
            normal_file(path)
    result.update(title=data.get('title', ''), total=data['total'])
    log.info('[失效画廊] 仅按本地清单执行 full 校验，共 %d 页；线上版本和画质未知。', data['total'])
    # A speculative session is reusable only in the same folder and at full
    # strength. No cache path on newly created sessions: previews never write.
    prior = getattr(task, '_verifier', None)
    reuse = (prior is not None and prior.options['level'] == 'full'
             and prior.cache_path == folder / '.xeh-check-cache.json')
    session = prior if reuse else VerificationSession(
        dict(opts, verify_level='full'), progress=log.info,
        runtime=getattr(task, '_verification_runtime', None))
    if task is not None:
        if prior and not reuse:
            prior.close()
        task._verifier = session
        if getattr(task, '_verification_cancel_requested', False):
            session.request_cancel()
    try:
        good, errors = verify_manifest(folder, data, session)
        for key in list(good):
            if not data['pages'][key].get('sha256'):
                errors[key] = '缺少清单 SHA-256'
                del good[key]
        source_errors = {}
        if opts['verify_originals']:
            from .verification import _original_baseline
            from .gallery_cleanup import _private
            sources = {}
            for key, item in good.items():
                name = item.get('original')
                if not name or name == item['file']:
                    continue
                path = _private(folder, name)
                sources[key] = (path, _original_baseline(item))
            session.check_many(sources.values())
            for key, (path, baseline) in sources.items():
                try:
                    if session.result(path)['sha256'] != baseline.get('sha256'):
                        source_errors[key] = '来源文件缺少匹配的哈希证据'
                except ValueError as exc:
                    source_errors[key] = str(exc)
        complete = not errors and not source_errors and len(good) == data['total'] == len(data['pages'])
        result.update(status='verified' if complete else 'partial', valid=len(good), errors=errors,
                      source_errors=source_errors, verification=session.summary())
        if complete and _can_clean(opts, data):
            _check_path(root, folder)
            if stamp != normal_file(record) or index.directory_hints([gid]).get(gid) != folder:
                raise ValueError('清单或目录标识有变化')
            session.library = library
            result['cleanup'] = gallery_cleanup.clean(folder, data, good,
                dict(opts, _unavailable_duplicates=True), session, log, dry_run=dry_run)
        elif complete:
            result['reason'] = '按当前范围或保留策略仅检查，未执行删除。'
        return result
    finally:
        session.close()


def handle(task):
    try:
        result = inspect_local(task.gid, task.config, task.logger, task=task)
    except InterruptedError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = dict(status='unresolved', quality='unknown', reason=str(exc))
    task._unavailable_local = result
    if result.get('title'):
        task._display_title = result['title']
    task.logger.warning('[失效画廊] 线上失败；%s，%s/%s 页。%s | URL: %s',
                        LABELS[result['status']], result.get('valid', 0), result.get('total') or '?',
                        result.get('reason', '') or '无法确认线上画质。', task.url)


def add_to_row(task, row):
    result = getattr(task, '_unavailable_local', None)
    if result and row.get('status') == 'failed':
        row['local_gallery'] = {k:v for k,v in result.items() if k != 'cleanup'}
        if 'cleanup' in result:
            row['cleanup'] = result['cleanup']
