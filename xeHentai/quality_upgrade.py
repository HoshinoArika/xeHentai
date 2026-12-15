"""Recoverable same-volume image promotion. Only the foreground commits pages."""
import json
from pathlib import Path

from .gallery_cleanup import _private
from .image_names import _flat, _move, render
from .integrity import MANIFEST, atomic_json, staging_directory, store_image

JOURNAL = '.xeh-quality-commit.json'
SUFFIX = {'JPEG':'.jpg', 'PNG':'.png', 'GIF':'.gif', 'WEBP':'.webp',
          'TIFF':'.tiff', 'AVIF':'.avif', 'BMP':'.bmp'}


def scratch(folder, fid, suffix='part'):
    # Windows may resolve a missing parent differently once a peer creates
    # it. Establish the fixed directory before validating the full path.
    (folder/'.partials').mkdir(exist_ok=True)
    return _private(folder, '.partials/quality-%06d.%s' % (fid, suffix))


def verified(path, digest, session):
    info = session.inspect(path)
    if not digest or info['sha256'] != digest:
        raise ValueError('画质事务文件已变化，拒绝覆盖')
    return info


def recover(folder, data, session, *, restarting=True):
    marker = _flat(folder, JOURNAL)
    if not marker.exists():
        return
    entry = json.loads(marker.read_text(encoding='utf-8'))
    fid = entry['page']
    if (entry.get('version') != 1 or entry['gid'] != str(data['gid']) or
            type(fid) is not int or not 1 <= fid <= data['total']):
        raise ValueError('invalid quality journal')
    item, prior = entry['item'], entry['prior']
    key = str(fid)
    current = data['pages'].get(key)
    target = _flat(folder, item['file'])
    if target.suffix.lower() not in SUFFIX.values() or any(
            k != key and target == folder/v['file'] for k,v in data['pages'].items()):
        raise ValueError('quality target collision')
    staged = scratch(folder, fid, 'final' if entry['converted'] else 'part')
    if current and current.get('sha256') not in (item['sha256'], (prior or {}).get('sha256')):
        raise ValueError('quality manifest changed during promotion')
    backup = None
    if prior:
        if staged.exists() and (not current or current.get('file')!=prior['file'] or current.get('sha256')!=prior.get('sha256')):
            raise ValueError('prior image no longer matches the manifest')
        old = _flat(folder, prior['file'])
        if old.suffix.lower() not in (*SUFFIX.values(), '.jpeg', '.tiff') or not prior.get('sha256'):
            raise ValueError('unsafe quality source')
        if any(k != key and old == folder/v['file'] for k,v in data['pages'].items()):
            raise ValueError('quality source collision')
        directory = folder / ('.previous' if entry['keep'] else '.partials')
        if directory.is_symlink() or getattr(directory, 'is_junction', lambda: False)():
            raise ValueError('linked backup path')
        directory.mkdir(exist_ok=True)
        backup = _flat(directory, '%06d-%s%s' % (fid, prior['sha256'], old.suffix))
    if session._cancel.is_set():
        raise InterruptedError('quality commit cancelled')
    if staged.exists():
        info = verified(staged, item['sha256'], session)
        if target.exists() and (not prior or old != target):
            raise FileExistsError('quality destination already exists')
        if prior and old.exists():
            if backup.exists():
                raise FileExistsError('quality backup collision')
            _move(old, backup, verified(old, prior['sha256'], session), session)
        if prior and not backup.exists():
            raise ValueError('missing prior image during upgrade')
        _move(staged, target, info, session)
    info = verified(target, item['sha256'], session)
    if entry['converted']:
        original = _private(folder, '.originals/%06d-%s.source' % (fid, item['original_sha256'][:12]))
        if original != folder/item['original']:
            raise ValueError('quality source mismatch')
        original.parent.mkdir(exist_ok=True)
        raw = scratch(folder, fid)
        if raw.exists() and not original.exists():
            _move(raw, original, verified(raw, item['original_sha256'], session), session)
        verified(original, item['original_sha256'], session)
        if raw.exists():
            verified(raw, item['original_sha256'], session)
            raw.unlink()
    item.update(info)
    from .cleanup_versions import publish
    publish(data,entry)
    data['pages'][key] = item
    data.setdefault('known_files', {})[key] = target.name
    atomic_json(folder/MANIFEST, data)
    if backup and not entry['keep'] and backup.exists():
        verified(backup, prior['sha256'], session)
        backup.unlink()
    if restarting:
        # During a normal commit the pipeline removes its own marker. On replay
        # remove only a sidecar cryptographically tied to this transaction.
        resume = scratch(folder,fid,'resume')
        if resume.is_file() and resume.stat().st_size<=8192:
            try:
                saved=json.loads(resume.read_text('utf8'))
            except ValueError:
                saved=None
            if (isinstance(saved,dict) and saved.get('version')==1 and saved.get('complete')
                    and isinstance(saved.get('identity'),list) and saved['identity'][:2]==[entry['gid'],fid]
                    and saved.get('sha256')==item.get('original_sha256') and resume.stat().st_nlink==1):
                resume.unlink()
    marker.unlink()


def commit(task, fid, name, evidence, session):
    folder, data, opts = Path(task.get_fpath()), task._verification, task.config
    raw = scratch(folder, fid)
    info = session.inspect(raw)
    prior = data['pages'].get(str(fid))
    target = opts.get('image_format', 'original')
    converted = target != 'original' and info['format'] != {'jpg':'JPEG','png':'PNG','webp':'WEBP'}[target]
    marker = _flat(folder, JOURNAL)
    if marker.exists():
        raise ValueError('unfinished quality commit')
    if prior and prior['sha256'] == info['sha256'] and not converted:
        prior.update(source_quality=evidence, download_ori=True)
        atomic_json(folder/MANIFEST, data)
        raw.unlink()
        return False
    item = dict(info)
    if converted:
        with staging_directory(folder) as temp:
            item = store_image(raw, Path(temp), fid, target, opts['image_quality'], inspector=session)
            _move(Path(temp)/item['file'], scratch(folder, fid, 'final'), item, session)
    suffix = SUFFIX[item['format']]
    if prior:
        name = prior.get('source_name') or name
        from .naming import file_name
        filename = file_name(Path(prior['file']).with_suffix(suffix).name,folder,opts)
    else:
        filename = render(folder, task.gid, fid, data['total'], name, suffix, opts)
    dest = _flat(folder, filename)
    if dest.exists() and (not prior or prior['file'] != filename):
        # Never overwrite even a corrupt or unowned name. Let the existing
        # repair path deal with a verified bad page under its exact old name.
        if not prior and data.get('known_files', {}).get(str(fid)) == filename:
            from .verification import record, raw_path
            _move(raw, Path(raw_path(task, fid)), info, session)
            task.renamed_map[fid] = name
            record(task, fid)
            data['pages'][str(fid)]['source_quality'] = evidence
            atomic_json(folder/MANIFEST, data)
            return True
        raise FileExistsError('quality target already exists')
    item.update(file=filename, source_name=name, source_name_origin='remote',
                original_sha256=info['sha256'], download_ori=evidence['s']=='o', source_quality=evidence)
    if converted:
        item.update(original='.originals/%06d-%s.source' % (fid, info['sha256'][:12]), original_info=info)
    else:
        item.update(original=filename, original_retention='same-as-final', conversion={'target':'original'})
    from .cleanup_versions import capture
    evidence_for_cleanup=capture(folder,data,fid,prior,item,opts)
    atomic_json(marker, dict(version=1, gid=str(task.gid), page=fid, prior=prior, item=item,
                             superseded=evidence_for_cleanup,
                             keep=opts['keep_previous_image'], converted=converted))
    recover(folder, data, session, restarting=False)
    return True
