"""Audit public files and archives. Never print matched content."""
import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
INPUTS = {'User/README.md', 'User/download.bat'}
BLOCKED = {'cookie.txt','urls.txt','url.txt','h.json','site-wait.json','run.json',
           'failed_urls.txt','pending_urls.txt','naming_aliases.local.json','diagnostic.log'}
RULES = {
    'gallery': r'(?i)(?:e-hentai|exhentai)\.org/g/\d{4,}/[a-f0-9]{10}',
    'image key': r'(?i)(?:e-hentai|exhentai)\.org/fullimg(?:\.php\?|/)[^ \n]+(?:key=|/)[a-f0-9]{8,}',
    'image': r'(?i)(?:e-hentai|exhentai)\.org/s/[a-f0-9]{10}/\d{4,}-\d+',
    'cookie': r'(?i)\b(?:ipb_pass_hash|igneous|ipb_member_id)\b[\'"]?\s*[:=]\s*[\'"]?(?:[a-f0-9]{16,}|\d{6,})',
    'proxy': r'(?i)(?:socks5?h?|https?)://[^/:\s<>]+:[^/@\s<>]+@(?!example\.)',
    'profile': r'(?i)[a-z]:[\\/]+users[\\/]+(?!public\b|user\b|example\b|<)[\w.-]+[\\/]',
    'server': r'(?i)(?<![\w\\])\\{2,4}(?!x00-)(?!(?:server|host|nas|example|share)\\)[a-z0-9_.-]{3,}\\+[\w$]',
    'token': r'\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{25,}',
    'key': r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----',
}


def tracked():
    data = subprocess.check_output(['git','ls-files','-z'], cwd=ROOT)
    return [n.decode('utf8') for n in data.split(b'\0') if n]


def issues(name, raw):
    path = PurePosixPath(name)
    parts = [part.lower() for part in path.parts]
    lower = path.name.lower()
    if (path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name
            or ('user' in parts and '/'.join(path.parts[parts.index('user'):]) not in INPUTS)
            or lower in BLOCKED or (lower.startswith(('cookie.', 'cookies.', 'urls.', 'url.'))
            and lower not in ('cookie.example.txt','urls.example.txt')) or lower.startswith(('.env','.xeh-'))
            or lower.endswith(('.pem','.key','.bak','.log','.private.py','.local.json','.pyc','.zip'))
            or any(p in parts for p in ('runtime','temp_downloads','.partials','.originals','.git','.venv','private','private_backups','downloads'))
            or (lower=='config.py' and path.parent.name!='xeHentai')):
        yield 'private path'
    text = raw.decode('utf8',errors='replace')
    # Exact, published synthetic test values only. No exemption for real credentials.
    if 'tests' in path.parts:
        text = re.sub(r'/abcdef1234(?![a-f0-9])', '/SYNTHETIC', text)
        for fake in ('http:'+'//name:pass@host:8','http:'+'//secret:password@old:1234'):
            text = text.replace(fake, 'SYNTHETIC')
    for label, rule in RULES.items():
        if re.search(rule, text):
            yield label


def archive_files(path):
    if path.name.endswith('.tar.gz'):
        with tarfile.open(path) as archive:
            for item in archive:
                if item.isfile():
                    yield item.name, archive.extractfile(item).read()
                elif not item.isdir():
                    raise ValueError('unexpected archive link')
    else:
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if item.external_attr >> 28 == 10:
                    raise ValueError('unexpected archive link')
                if not item.is_dir():
                    yield item.filename, archive.read(item)


def audit(files):
    count = 0
    errors = []
    for name, data in files:
        count += 1
        errors.extend((name, reason) for reason in issues(name, data))
    if errors:
        raise ValueError('Public file audit failed: '+str(errors))
    if not count:
        raise ValueError('No files audited')
    print('Audited', count, 'files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archives', type=Path, nargs='*')
    args = parser.parse_args()
    if not args.archives:
        audit((name,(ROOT/name).read_bytes()) for name in tracked())
    for artifact in args.archives:
        audit(archive_files(artifact))
