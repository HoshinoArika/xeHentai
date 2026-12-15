"""Whole-gallery cleanup. Only canonical scratch names with no live owner qualify."""
import json
import os
import re

from . import cleanup_versions as versions, quality_policy


RAW = re.compile(r'\.partials/(?:quality-)?([0-9]{6,9})\.part')
SOURCE = re.compile(r'\.originals/([0-9]{6,9})(?:-[a-f0-9]{12})?\.source')
# quality_upgrade.recover temporarily parks the previous display file here.
BACKUP = re.compile(r'\.partials/([0-9]{6,9})-[a-f0-9]{64}\.(?:jpe?g|png|gif|webp|tiff?|avif|bmp)')
MARKER = re.compile(r'\.partials/quality-([0-9]{6,9})\.resume')


def _match(name):
    match = RAW.fullmatch(name) or SOURCE.fullmatch(name) or MARKER.fullmatch(name) or BACKUP.fullmatch(name)
    if match and int(match[1]) and match[1] == '%06d' % int(match[1]):
        return str(int(match[1]))


def _require_ready(data, good, opts):
    total = data['total']
    if opts.get('download_range') or opts.get('_expected_total', total) != total:
        return '限定页码或当前页数有变化'
    if (not data.get('complete') or data.get('errors') or data.get('source_errors')
            or len(good) != total or len(data['pages']) != total or total <= 0):
        return '整本校验尚未通过'
    quality = opts.get('_current_quality') or {}
    if (quality.get('issues') or quality.get('missing') or quality.get('total', total) != total
            or quality.get('counts', {}).get('deferred')):
        return '画质检查或升级尚未完成'
    for index in range(1, total + 1):
        key = str(index)
        item = data['pages'].get(key)
        if not item or key not in good or not item.get('sha256') or item['sha256'] != good[key]['sha256']:
            return '缺少正式文件或哈希证据'
        if quality_policy.cached_choice(item, opts) not in ('original-confirmed', 'preview', 'keep'):
            return '第 %s 页画质未确认或仍需升级' % key
    return None


def _check_finals(folder, good, session):
    """Compare directory metadata with this full session, without decoding again."""
    from .gallery_cleanup import _cancel
    with os.scandir(folder) as entries:
        files = {entry.name: entry for entry in entries}
    stamps = {}
    for i, (key, item) in enumerate(good.items()):
        _cancel(session)
        session._filesystem_progress.update('复核整本成品状态', i, len(good))
        name = item['file']
        cached = session.cache.get(session._key(folder / name))
        if (name not in files or not cached or cached[1].get('sha256') != item['sha256']
                or not files[name].is_file(follow_symlinks=False)):
            raise ValueError('成品缺失或不在本轮校验结果内')
        # Windows DirEntry lacks stable file IDs. Ask for the actual identity.
        current = versions.normal_file(folder / name)
        if current != list(cached[0]):
            raise ValueError('成品在校验后发生变化')
        stamps[key] = (folder / name, current)
    return stamps


def _stale_marker(folder, name, key, gid, inventory):
    from .gallery_cleanup import _private
    if name[:-7] + '.part' in inventory:
        return False
    path = _private(folder, name)
    if versions.normal_file(path)[0] > 8192:
        return False
    saved = json.loads(path.read_text(encoding='utf8'))
    return (isinstance(saved, dict) and saved.get('version') == 1
            and isinstance(saved.get('identity'), list)
            and saved['identity'][:2] == [str(gid), int(key)])


def prepare(folder, data, good, opts, session, inventory, reserved, notices, log):
    from .gallery_cleanup import _cancel, _private
    if (not inventory or opts['legacy_cleanup_policy'] != 'complete' or opts.get('_review') is not None
            or not opts['cleanup_temp_after_success'] or not opts['cleanup_superseded_images']
            or opts['keep_previous_image'] or opts['original_backup_policy'] == 'always'):
        return {}, {}
    excluded = versions.referenced(data)
    excluded.update(str(entry['path']).replace('\\','/').casefold()
                    for entry in data.get('cleanup', {}).get('pending', []))
    # Keep explicit audit and upgrade transactions separate from this sweep.
    candidates = {}
    for name in inventory:
        key = _match(name)
        if not key or name in reserved or name.casefold() in excluded:
            continue
        if name.startswith('.partials/quality-') and not opts['cleanup_invalid_owned_partials']:
            notices.add(name, 'policy', '已关闭失效断点清理', key)
            reserved.add(name)
            continue
        candidates[name] = key
    if not candidates:
        return {}, {}
    reason = _require_ready(data, good, opts)
    plan = {}
    try:
        if not reason:
            for name in inventory:
                if name.startswith('.partials/') and name.casefold().endswith(('.resume', '.final')):
                    if (not MARKER.fullmatch(name) or name not in candidates or
                            not _stale_marker(folder, name, candidates[name], data['gid'], inventory)):
                        reason = '仍有活动断点或未完成的暂存事务'
                        break
        if not reason:
            for name, key in candidates.items():
                _cancel(session)
                try:
                    stamp = versions.normal_file(_private(folder, name))
                except (OSError, ValueError):
                    notices.add(name, 'unconfirmed', '文件身份不安全或无法访问', key)
                    continue
                plan[name] = (key, stamp)
            finals = _check_finals(folder, good, session)
    except InterruptedError:
        raise
    except (OSError, ValueError, KeyError, TypeError):
        reason = '成品状态变化或续传记录无法核实'
    if reason:
        log.warning('[历史副本清理] 暂缓整本清理，%s。', reason)
        # Existing hash-based handling of known, verified duplicates remains available.
        return {}, {}
    reserved.update(candidates)
    return plan, finals


def check_transactions(folder):
    for name in ('.xeh-name-migration.json', '.xeh-original-commit.json', '.xeh-quality-commit.json'):
        if versions.present(folder / name):
            raise ValueError('清理期间出现新事务')


def check_transfers(folder, plan):
    directory = folder / '.partials'
    if not versions.present(directory):
        return
    if directory.is_symlink() or getattr(directory, 'is_junction', lambda: False)():
        raise ValueError('暂存目录已变成链接')
    with os.scandir(directory) as entries:
        for entry in entries:
            name = '.partials/' + entry.name
            lower = entry.name.casefold()
            if lower.endswith(('.resume', '.final')) or (lower.startswith('quality-') and lower.endswith('.part')):
                if name not in plan or versions.normal_file(directory / entry.name) != plan[name][1]:
                    raise ValueError('出现新的续传或升级文件')


def execute(folder, plan, finals, session, notices, dry_run, log):
    from .gallery_cleanup import _cancel, _private
    if not plan:
        return
    removed = 0
    # A transfer may have started between preparing the sweep and saving the
    # ordinary cleanup journal. Check the live directory before the first unlink.
    entries = sorted(plan.items(), key=lambda pair: not pair[0].startswith('.partials/quality-'))
    if not dry_run:
        try:
            check_transactions(folder)
            check_transfers(folder, plan)
            for path, stamp in finals.values():
                _cancel(session)
                if versions.normal_file(path) != stamp:
                    raise ValueError('成品在清理前变化')
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            for name, (key, _) in entries:
                notices.add(name, 'unconfirmed', '成品、事务或断点状态变化，停止整本清理（%s）' %
                            type(exc).__name__, key)
            return
    for i, (name, (key, stamp)) in enumerate(entries):
        _cancel(session)
        session._filesystem_progress.update('历史副本清理', i, len(plan))
        if dry_run:
            notices.add(name, 'candidate', '整本通过，预计清理历史文件', key, stamp[0])
            continue
        try:
            path = _private(folder, name)
            if key in finals and versions.normal_file(finals[key][0]) != finals[key][1]:
                raise ValueError('成品在核查后变化')
            versions.require_idle(folder, int(key), removing=path)
            if versions.normal_file(path) != stamp:
                raise ValueError('旧文件在核查后变化')
            _cancel(session)
            path.unlink()
        except InterruptedError:
            raise
        except FileNotFoundError:
            notices.add(name, 'unconfirmed', '复核期间文件消失，停止整本清理', key)
            break
        except (ValueError, OSError) as exc:
            notices.add(name, 'failed' if isinstance(exc, OSError) else 'unconfirmed',
                        '整本清理中止（%s）' % type(exc).__name__, key)
            break
        removed += 1
        notices.add(name, 'removed', '整本通过，已删除历史文件', key, stamp[0])
    _cancel(session)
    if not dry_run and removed < len(plan):
        for rest, (page, _) in entries[removed+1:]:
            notices.add(rest, 'unconfirmed', '整本清理提前中止，未处理剩余文件', page)
    if not dry_run:
        log.info('[历史副本清理] 已删除 %d 个历史文件，计划 %d 个。', removed, len(plan))
