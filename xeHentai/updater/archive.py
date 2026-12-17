"""Source distributions use an immutable, digest-named overlay. Never extract files."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from ..version import ROOT, key, __version__

LIMIT = 32 * 1024 * 1024
POINTER = '.xeh-update.json'
REQUIRED = {'integrity.py', 'verification.py', 'check_engine.py', 'naming.py', 'manifest.py',
            'verify_scheduler.py', 'unavailable.py', 'version.py', 'bootstrap.py', 'cli.py',
            'configuration.py', 'core.py', 'config.py', '__init__.py', 'updater/archive.py',
            'updater/__init__.py', 'updater/github.py', 'updater/updater.py',
            'worker.py', 'site_gate.py', 'errors.py', 'filters.py', 'proxy.py', 'task.py',
            'partial.py', 'quality.py', 'quality_policy.py', 'quality_upgrade.py',
            'rpc.py', 'webui.py', 'const.py', 'util/__init__.py', 'util/logger.py',
            'i18n/__init__.py', 'i18n/en_us.py', 'i18n/zh_hans.py', 'i18n/zh_hant.py',
            'batch_index.py', 'gallery_roots.py', 'cleanup_complete.py', 'cleanup_log.py', 'cleanup_versions.py',
            'file_ops.py', 'filesystem_progress.py', 'gallery_cleanup.py', 'gallery_migration.py',
            'image_names.py', 'legacy_records.py', 'local_adoption.py', 'original_commit.py',
            'outcomes.py', 'precheck.py', 'run_history.py'}


def standalone(root=ROOT):
    return (root/'xeH.py').is_file() and not (root/'.git').exists()


def validate(archive, path, version):
    prefix = path.rstrip('/') + '/'
    names = archive.namelist()
    if not {prefix+n for n in REQUIRED}.issubset(names):
        raise ValueError('Update package lacks local verification extensions')
    if len(names) != len(set(names)) or sum(i.file_size for i in archive.infolist()) > LIMIT:
        raise ValueError('Invalid release archive')
    for name in names:
        if name.startswith('/') or '\\' in name or '..' in name.split('/') or name.endswith(('.pyc','.pyo')):
            raise ValueError('Invalid archive member')
    tree = ast.parse(archive.read(prefix+'version.py'))
    declared = [ast.literal_eval(stmt.value) for stmt in tree.body if isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id=='__version__' for t in stmt.targets)]
    if declared != [version] or key(version) <= key(__version__):
        raise ValueError('Release version mismatch or downgrade')
    if archive.testzip() is not None:
        raise ValueError('Corrupt release archive')


def publish(root, name, data):
    stream = tempfile.NamedTemporaryFile(dir=root, prefix='.xeh-update-', delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, root/name)
    finally:
        temp.unlink(missing_ok=True)


def stage(data, info, root=ROOT):
    import io
    digest = hashlib.sha256(data).hexdigest()
    if len(data) > LIMIT or digest != info.sha256:
        raise ValueError('Release SHA-256 mismatch or oversized archive')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        validate(archive, 'xeHentai', info.update_id)
    publish(root, '.xeh-update-'+digest+'.zip', data)
    publish(root, POINTER, json.dumps(dict(version=info.update_id, sha256=digest)).encode())


def pending(beta, root=ROOT, *, run=None):
    # A legacy BAT batch launches a fresh interpreter for every gallery. Never
    # switch versions in the middle of a run when another worker stages an update.
    if run:
        build = json.loads((Path(run)/'run.json').read_text(encoding='utf8')).get('build', {})
        if not build.get('overlay_sha256'):
            return None
        meta = dict(sha256=build['overlay_sha256'], version=build['version'])
    else:
        meta = json.loads((root/POINTER).read_text(encoding='utf8'))
    digest, version = meta['sha256'], meta['version']
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Invalid update digest')
    if key(version)[3] < 3 and not beta:
        return None
    target = root/('.xeh-update-'+digest+'.zip')
    if target.stat().st_size > LIMIT or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise ValueError('Cached update SHA-256 mismatch')
    with zipfile.ZipFile(target) as archive:
        validate(archive, 'xeHentai', version)
    return target
