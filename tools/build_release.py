"""Build a source distribution for Windows or Unix without packaging local state."""
import os
from pathlib import Path
import runpy
import stat
import tempfile
import zipfile
if __package__:
    from .check_privacy import ROOT, INPUTS, audit, archive_files, tracked
else:
    from check_privacy import ROOT, INPUTS, audit, archive_files, tracked

FILES = INPUTS | {
    'xeH','xeH.py','requirements.txt','pyproject.toml','setup.py','LICENSE.txt',
    'README.md','README.chs.md','README.cht.md','CHANGELOG.md','CHANGE_RECORD.zh.md',
    'examples/config.example.py','examples/cookie.example.txt','examples/urls.example.txt',
    'examples/naming_aliases.json','examples/download_simple.bat','assets/icon3.ico',
}


def public(paths):
    return {p for p in paths if p in FILES or
            (p.startswith('xeHentai/') and p.endswith('.py')) or
            (p.startswith('docs/') and p.endswith('.md'))}


def build():
    names = public(tracked())
    missing = FILES - names
    if missing:
        raise ValueError('Missing public files: '+str(sorted(missing)))
    version = runpy.run_path(str(ROOT/'xeHentai/version.py'))['__version__']
    out = ROOT/'dist'
    out.mkdir(exist_ok=True)
    target = out/('xeHentai-'+version+'.zip')
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as stream:
        temp = Path(stream.name)
    try:
        with zipfile.ZipFile(temp, 'w') as archive:
            for name in sorted(names):
                source = ROOT/name
                if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
                    raise ValueError('Release files must be local regular files')
                item = zipfile.ZipInfo(name)
                item.create_system = 3
                item.external_attr = (stat.S_IFREG | (0o755 if name=='xeH' else 0o644)) << 16
                data = source.read_bytes()
                if name.endswith('.bat'):
                    data = data.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
                archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
        audit(archive_files(temp))
        os.replace(temp,target)
    finally:
        temp.unlink(missing_ok=True)
    print(target)


if __name__ == '__main__':
    build()
