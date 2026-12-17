"""Local image validation helpers; no executable entry point."""
import hashlib

import io

import json
from . import manifest as manifests

import os

from pathlib import Path

import re

import tempfile

import zipfile

from contextlib import contextmanager
from threading import RLock
import time

_json_write_lock = RLock()

from PIL import Image, ImageFile, ImageOps, ImageSequence

ImageFile.LOAD_TRUNCATED_IMAGES = False

MANIFEST = manifests.NAME

EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif', '.tif', '.tiff'}

@contextmanager
def output_lock(folder, *, create=True):
    """OS lock releases on interruption; no stale lock-file recovery needed."""
    if create:folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.xeh.lock').open('a+b') as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('another process is using this output directory') from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)

def _is_unc_path(folder):
    return os.name == 'nt' and str(Path(folder).resolve()).startswith('\\\\')


def remove_empty_directory(path):
    """SMB may briefly report a nonempty directory after the last unlink."""
    for delay in (0, .05, .15, .4):
        if delay:
            time.sleep(delay)
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                raise ValueError('refusing to retry removal of linked directory')
        try:
            path.rmdir()
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if (getattr(exc, 'winerror', None) != 145 or delay == .4 or
                    not _is_unc_path(path) or next(path.iterdir(), None) is not None):
                raise


@contextmanager
def staging_directory(folder, prefix='.convert-'):
    """Keep local private permissions; inherit share ACLs if UNC rejects mode 0700."""
    import shutil
    import uuid
    folder = Path(folder)
    try:
        temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=folder)
    except PermissionError:
        if not _is_unc_path(folder):
            raise
        # Python 3.13+ supplies a special Windows DACL for mkdir(mode=0700).
        # Some SMB servers reject that DACL despite allowing normal writes.
        for attempt in range(20):
            candidate = folder / (prefix + uuid.uuid4().hex[:16])
            try:
                candidate.mkdir()  # inherit the destination share's configured ACL
                break
            except FileExistsError:
                continue
        else:
            raise FileExistsError('cannot allocate unique SMB staging directory')
        try:
            if candidate.resolve().parent != folder.resolve() or candidate.is_symlink():
                raise ValueError('staging directory escapes destination')
            if prefix==".convert-":atomic_json(candidate/".xeh-stage.json",dict(format="xeHentai-stage-v1",files=[],pages=[]))
            yield str(candidate)
        finally:
            if candidate.resolve().parent != folder.resolve() or candidate.is_symlink():
                raise ValueError('refusing to remove staging directory outside destination')
            try:
                shutil.rmtree(candidate)
            except OSError as exc:
                # Only retry the final empty root. Never repeat recursive removal.
                if (getattr(exc, 'winerror', None) != 145 or not exc.filename
                        or Path(exc.filename) != candidate or candidate.is_symlink()
                        or getattr(candidate, 'is_junction', lambda: False)()):
                    raise
                remove_empty_directory(candidate)
    else:
        with temporary as name:
            if prefix==".convert-":atomic_json(Path(name)/".xeh-stage.json",dict(format="xeHentai-stage-v1",files=[],pages=[]))
            yield name


def atomic_json(path, data):
    if Path(path).name in manifests.NAMES:
        return manifests.save(Path(path).parent,data)
    with _json_write_lock:
        return _atomic_json(path, data)


def _atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
        for attempt in range(10):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.01 * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)

def inspect_image(source, timings=None):
    """Verify structure and decode every frame; never trust the suffix."""
    stamp = time.perf_counter()
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    if timings is not None and not isinstance(source, bytes):
        timings['read'] += time.perf_counter() - stamp
    if not data:
        raise ValueError('empty file')
    stamp = time.perf_counter()
    with Image.open(io.BytesIO(data)) as im:
        im.verify()
    if timings is not None:
        timings['structure'] += time.perf_counter() - stamp
    stamp = time.perf_counter()
    with Image.open(io.BytesIO(data)) as im:
        fmt, size, frames = im.format, list(im.size), getattr(im, 'n_frames', 1)
        for frame in ImageSequence.Iterator(im):
            frame.load()
    if timings is not None:
        timings['decode'] += time.perf_counter() - stamp
    stamp = time.perf_counter()
    digest = hashlib.sha256(data).hexdigest()
    if timings is not None:
        timings['hash'] += time.perf_counter() - stamp
    return dict(format=fmt, size=size, frames=frames, bytes=len(data),
                sha256=digest)

def local_path(folder, relative):
    target = (folder / relative).resolve()
    if not target.is_relative_to(folder.resolve()):
        raise ValueError('path escapes gallery directory')
    return target

def manifest_files(folder, manifest):
    paths={}
    base = Path(folder).resolve()
    # Flat image names dominate galleries. A single directory enumeration provides
    # reparse-point information without resolving every ordinary file over SMB.
    try:
        with os.scandir(base) as iterator:entries={entry.name:entry for entry in iterator}
    except OSError:entries={}
    for key, item in manifest['pages'].items():
        if isinstance(item, dict) and item.get('file'):
            relative=Path(item['file'])
            entry=entries.get(str(relative)) if len(relative.parts)==1 else None
            ordinary=False
            if entry is not None:
                try:
                    info=entry.stat(follow_symlinks=False)
                    ordinary=not entry.is_symlink() and not (getattr(info,'st_file_attributes',0)&0x400)
                except OSError:pass
            candidate=base/relative if ordinary else (base/relative).resolve()
            if not candidate.is_relative_to(base):
                raise ValueError('path escapes gallery directory')
            paths[key] = candidate
    return paths


def verify_manifest(folder, manifest, inspector=None):
    if type(manifest.get('total')) is not int or manifest['total'] <= 0 or not isinstance(manifest.get('pages'), dict):
        raise ValueError('invalid manifest: positive total and page mapping required')
    good, errors = {}, {}
    owners = {}
    paths = {}
    stamp=time.perf_counter()
    paths=manifest_files(folder,manifest)
    for key,path in paths.items():owners.setdefault(os.path.normcase(str(path)),[]).append(key)
    if inspector is not None:
        with inspector._lock:inspector.stats['path_seconds']+=time.perf_counter()-stamp
    if inspector is not None:
        inspector.check_many([(path, manifest['pages'][key]) for key, path in paths.items()
                              if len(owners[os.path.normcase(str(path))]) == 1])
    for page in range(1, manifest['total'] + 1):
        key = str(page)
        item = manifest.get('pages', {}).get(key)
        try:
            if not item:
                raise ValueError('missing page mapping')
            if len(owners.get(os.path.normcase(str(paths[key])), [])) > 1:
                raise ValueError('multiple pages map to the same local file')
            info = inspector.result(paths[key]) if inspector else inspect_image(paths[key])
            if item.get('sha256') and info['sha256'] != item['sha256']:
                raise ValueError('file changed since validation')
            good[key] = dict(item, **info)
        except Exception as exc:
            errors[key] = '%s: %s' % (type(exc).__name__, exc)
    return good, errors

def legacy_pages(folder, total):
    """Only numbered, unambiguous files can be adopted without remote mapping."""
    found = {}
    for path in folder.iterdir():
        if path.is_file() and path.suffix.lower() in EXTENSIONS and path.stem.isdigit():
            page = str(int(path.stem))
            if 1 <= int(page) <= total:
                found.setdefault(page, []).append(path.name)
    return {p: {'file': names[0]} for p, names in found.items() if len(names) == 1}

def store_image(source, folder, page, target='original', quality=95, inspector=None):
    check = inspector.inspect if inspector else inspect_image
    info = check(source)
    if target != 'original' and info['frames'] > 1:
        raise ValueError('animated image requires an explicit policy; original preserved in staging')
    expected = {'jpg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}.get(target, info['format'])
    suffix = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp', 'GIF': 'gif',
              'TIFF': 'tiff', 'BMP': 'bmp', 'AVIF': 'avif'}.get(expected)
    if not suffix:
        raise ValueError('unsupported output format: ' + str(expected))
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / ('%06d.%s' % (page, suffix))
    tmp = output.with_name(output.name + '.tmp')
    marker=folder/'.xeh-stage.json'
    if marker.is_file():
        stage=json.loads(marker.read_text(encoding='utf-8'))
        if stage.get('format')=='xeHentai-stage-v1':
            stage['files']=sorted(set(stage.get('files',[]))|{output.name,tmp.name})
            stage['pages']=sorted(set(stage.get('pages',[]))|{str(page)})
            atomic_json(marker,stage)
    try:
        if info['format'] == expected:
            tmp.write_bytes(Path(source).read_bytes())
        else:
            with Image.open(source) as im:
                im = ImageOps.exif_transpose(im)
                icc = im.info.get('icc_profile')
                if expected == 'JPEG':
                    rgba = im.convert('RGBA')
                    rgb = Image.new('RGB', im.size, 'white')
                    rgb.paste(rgba, mask=rgba.getchannel('A'))
                    im = rgb
                elif expected == 'WEBP':
                    im = im.convert('RGBA' if 'A' in im.getbands() else 'RGB')
                elif im.mode not in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA', 'I', 'I;16'):
                    im = im.convert('RGBA')
                options = {'quality': quality, 'subsampling': 0} if expected == 'JPEG' else {}
                if expected == 'WEBP':
                    options = {'lossless': True, 'quality': 100}
                if icc:
                    options['icc_profile'] = icc
                im.save(tmp, format=expected, **options)
        checked = check(tmp)
        if checked['format'] != expected:
            raise ValueError('output format mismatch')
        # EXIF orientation may exchange width and height.
        if sorted(checked['size']) != sorted(info['size']):
            raise ValueError('output dimensions changed')
        if info['format'] == expected and checked['sha256'] != info['sha256']:
            raise ValueError('copied image bytes changed')
        os.replace(tmp, output)
        if inspector:
            checked = inspector.remember(output, checked)
        result = dict(checked, file=output.name, conversion=dict(target=target, quality=quality))
        source_path = Path(source).resolve()
        if source_path != output.resolve() and source_path.is_relative_to(folder.resolve()):
            result['original'] = str(source_path.relative_to(folder.resolve()))
            result['original_sha256'] = info['sha256']
        return result
    finally:
        tmp.unlink(missing_ok=True)

def find_gallery(root, meta, options=None, index=None):
    if index is not None:return index.locate(meta,options)
    from .naming import find_id, gallery_path, safe_component, settings
    root = Path(root).resolve()
    match = find_id(root,meta['gid'],options)
    if match: return match
    # The normal (non-background) entry must also find mixed-name galleries without a manifest.
    from .local_adoption import identity,identities
    from .naming import gallery_directories
    orphans=[]
    for folder in gallery_directories(root):
        if folder.is_symlink() or (hasattr(folder,'is_junction') and folder.is_junction()) or not folder.resolve().is_relative_to(root):continue
        if manifests.exists(folder):
            try:
                value=manifests.load(folder,options)
                if isinstance(value,dict) and str(value.get('gid','')).isdigit():continue
            except (ValueError,TypeError):pass
        entries=list(os.scandir(folder))
        ids=identities(folder,entries)
        if str(meta['gid']) in ids and len(ids)>1:raise ValueError('ambiguous local gallery identity; refusing blind download')
        if identity(folder,entries)==str(meta['gid']):orphans.append(folder)
    if len(orphans)>1:raise ValueError('multiple directories for gallery ID; resolve manually')
    if orphans:return orphans[0]
    archived = []
    archives = (options or {}).get('make_archive', True)
    for archive_path, archive in (readable_archives(root) if archives else ()):
        with archive:
            if manifests.archive_name(archive):
                data = manifests.load_archive(archive)
                if str(data.get('gid')) == str(meta['gid']): archived.append(archive_path)
            elif re.search(rb'/g/' + str(meta['gid']).encode('ascii') + rb'/', archive.comment):
                raise ValueError('matching legacy ZIP requires page mapping; no images downloaded')
    if len(archived)>1: raise ValueError('multiple ZIPs for gallery ID; resolve manually')
    if archived: return archived[0].with_name(archived[0].name[:-4])
    # Adopt only exact original titles or the previous enhanced title spelling.
    from . import util
    titles = [safe_component(meta['title'],legacy=True)]
    titles += [safe_component(meta.get('gjname') or meta.get('japanese_title') or '',legacy=True)]
    titles += [re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_',meta['title']).rstrip(' .')[:100]]
    for title in dict.fromkeys(titles):
        if not title or title in ('.','..'): continue
        legacy = root / title
        if legacy.is_dir() and not legacy.is_symlink() and not manifests.exists(legacy): return legacy
        if archives and (root / (title+'.zip')).exists():
            raise ValueError('legacy title ZIP requires page mapping; no image download')
    target, decision = gallery_path(root,meta,options)
    if target.exists() or (archives and Path(str(target)+'.zip').exists()):
        if settings(options)['gallery_name_conflict'] == 'error':
            raise ValueError('gallery name conflict; choose a different template or suffix-id')
        target, decision = gallery_path(root,meta,options,collision=True)
        if target.exists() or (archives and Path(str(target)+'.zip').exists()):
            raise ValueError('gallery ID suffix also conflicts; resolve manually')
    return target

def readable_archives(root):
    from .naming import gallery_directories
    for path in [p for folder in [Path(root)]+list(gallery_directories(root)) for p in folder.glob('*.zip')]:
        try:
            archive = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile):
            print('[WARN] Cannot read ZIP: %s (use offline check for details)' % path, flush=True)
            continue
        yield path, archive

def archive_gallery(folder, manifest, inspector=None):
    good, errors = verify_manifest(folder, manifest, inspector=inspector)
    ranges = manifest.get('download_range')
    selected_errors = {k: v for k, v in errors.items() if not ranges or any(a <= int(k) <= b for a, b in ranges)}
    if selected_errors:
        raise ValueError('cannot archive incomplete selected range')
    target = folder.with_suffix(folder.suffix + '.zip')
    tmp = target.with_name(target.name + '.tmp')
    with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr(MANIFEST, manifests.encode(manifest))
        for item in good.values():
            archive.write(local_path(folder, item['file']), item['file'])
            if item.get('original') and item['original']!=item['file'] and local_path(folder, item['original']).is_file():
                archive.write(local_path(folder, item['original']), item['original'])
    with zipfile.ZipFile(tmp) as archive:
        if archive.testzip():
            raise ValueError('ZIP CRC check failed')
        for item in good.values():
            digest = hashlib.sha256(archive.read(item['file'])).hexdigest()
            if digest != item['sha256']:
                raise ValueError('ZIP image hash mismatch')
    os.replace(tmp, target)
    return target

def check_zip(path):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise ValueError('ZIP CRC check failed')
        if not manifests.archive_name(archive):
            images = [n for n in archive.namelist() if Path(n).suffix.lower() in EXTENSIONS]
            errors = {}
            for name in images:
                try:
                    inspect_image(archive.read(name))
                except Exception as exc:
                    errors[name] = str(exc)
            return dict(path=str(path), status='unmapped', checked=len(images), errors=errors,
                        note='No manifest: image validity checked; gallery completeness unknown')
        manifest = manifests.load_archive(archive)
        if type(manifest.get('total')) is not int or manifest['total'] <= 0 or not isinstance(manifest.get('pages'), dict):
            raise ValueError('invalid ZIP manifest')
        errors = {}
        full = True
        ranges = manifest.get('download_range')
        paths = [item.get('file') for item in manifest['pages'].values()]
        for page in range(1, manifest['total'] + 1):
            selected = not ranges or any(a <= page <= b for a, b in ranges)
            if str(page) not in manifest['pages'] and not selected:
                full = False
                continue
            try:
                item = manifest['pages'][str(page)]
                if paths.count(item['file']) != 1:
                    raise ValueError('multiple pages map to the same ZIP member')
                info = inspect_image(archive.read(item['file']))
                if info['sha256'] != item['sha256']:
                    raise ValueError('hash mismatch')
            except Exception as exc:
                errors[str(page)] = str(exc)
                full = False
        return dict(path=str(path), gid=str(manifest.get('gid', '')), status='failed' if errors else ('passed' if full else 'partial'),
                    total=manifest['total'], errors=errors)
