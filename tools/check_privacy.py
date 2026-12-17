"""Audit public files and archives. Never print matched content."""
import argparse
import ast
import hashlib
import io
import sys
from urllib.parse import unquote, urlsplit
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



def _git(*args, data=None):
    return subprocess.check_output(['git', *args], cwd=ROOT, input=data, stderr=subprocess.PIPE)


def staged_files():
    # Respect GIT_INDEX_FILE (including git commit --only). Never substitute working copies.
    changed = set(_git('diff', '--cached', '--no-renames', '--name-only', '--diff-filter=ACMRT',
                       '--no-ext-diff', '-z').split(b'\0'))
    entries = []
    for row in _git('ls-files', '--stage', '-z').split(b'\0'):
        if not row:
            continue
        meta, path = row.split(b'\t', 1)
        if path not in changed:
            continue
        mode, oid, stage = meta.split()
        if stage != b'0' or mode not in (b'100644', b'100755'):
            raise ValueError('unsafe index entry')
        entries.append((path.decode('utf8'), oid))
    if not entries:
        return
    stream = io.BytesIO(_git('cat-file', '--batch', data=b''.join(oid+b'\n' for _, oid in entries)))
    for name, oid in entries:
        actual, kind, size = stream.readline().split()
        raw = stream.read(int(size))
        if actual != oid or kind != b'blob' or len(raw) != int(size) or stream.read(1) != b'\n':
            raise ValueError('invalid staged object')
        yield name, raw


def _normalized(text):
    # Treat literal and Python/JSON-escaped Windows separators identically.
    return re.sub(r'\\+', '/', unquote(text).replace('\\/', '/')).casefold()


def _fingerprint(text):
    return hashlib.sha256(text.strip().replace('\r\n', '\n').encode('utf8')).digest()


def private_markers():
    """Read standard local inputs as data. Never load a profile or follow its paths."""
    markers = set()
    for folder in (ROOT, ROOT/'User'):
        for name in ('config.py', 'cookie.txt', 'urls.txt', 'url.txt', 'naming_aliases.local.json'):
            file = folder/name
            if not file.exists():
                continue
            if file.is_symlink() or file.resolve().parent != folder or not file.is_file():
                raise ValueError('non-local input')
            text = file.read_text(encoding='utf-8-sig')
            if len(text.strip()) >= 12:
                markers.add(('private file copy', _fingerprint(text)))
            if name == 'config.py':
                for item in ast.walk(ast.parse(text)):
                    if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                        continue
                    value = item.value.strip()
                    if re.match(r'(?i)^(?:https?|socks[45]h?)://', value):
                        endpoint = urlsplit(value)
                        if endpoint.hostname and endpoint.port:
                            if endpoint.hostname in ('localhost', '127.0.0.1', '::1'):
                                if endpoint.port not in (1080, 8080):
                                    markers.add(('local loopback port', str(endpoint.port)))
                            else:
                                markers.add(('local proxy', _normalized(endpoint.netloc.split('@')[-1])))
                        if endpoint.password and len(endpoint.password) >= 6:
                            markers.add(('local credential', _normalized(endpoint.password)))
                    elif re.match(r'^(?:[a-zA-Z]:[\\/]|\\\\)', value) and len(value) >= 6:
                        markers.add(('local path', _normalized(value).rstrip('/')))
            elif name == 'cookie.txt':
                for part in re.split(r'[;\r\n]', text):
                    key, _, value = part.partition('=')
                    value = value.strip().strip('"')
                    if key.strip() and len(value) >= 6:
                        markers.add(('local cookie', _normalized(value)))
            elif name in ('urls.txt', 'url.txt'):
                for token in re.findall(r'(?i)/g/\d+/([0-9a-f]{10})(?![0-9a-f])', text):
                    markers.add(('local gallery token', token.lower()))
    return markers


def check_staged():
    try:
        markers = private_markers()
        errors = set()
        for name, raw in staged_files():
            utf16 = raw.startswith((b'\xff\xfe', b'\xfe\xff'))
            text = raw.decode('utf-16' if utf16 else 'utf8', errors='replace')
            errors.update(issues(name, text.encode('utf8') if utf16 else raw))
            if name.lower().endswith(('.bundle', '.backup', '.env', '.7z', '.rar', '.tar.gz')):
                errors.add('private archive or settings')
            normalized = _normalized(name + '\n' + text)
            if re.search(r'(?i)\bsocks[45]h?://(?:127\.0\.0\.1|localhost|\[::1\]):(?!1080\b)\d+', normalized):
                errors.add('non-example loopback SOCKS port')
            digest = _fingerprint(text.lstrip('\ufeff'))
            for reason, marker in markers:
                if reason == 'private file copy':
                    if digest == marker:
                        errors.add(reason)
                elif reason == 'local loopback port':
                    if re.search(r'(?:127\.0\.0\.1|localhost|\[::1\]):'+re.escape(marker)+r'\b', normalized):
                        errors.add(reason)
                elif marker and marker in normalized:
                    errors.add(reason)
        if errors:
            print('Commit blocked by privacy check: ' + ', '.join(sorted(errors)), file=sys.stderr)
            return 1
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError, RuntimeError):
        print('Privacy check failed. Check Git index and local input files.', file=sys.stderr)
        return 2
    return 0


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
    parser.add_argument('--staged', action='store_true', help='Check staged Git blobs against local private inputs')
    args = parser.parse_args()
    if args.staged:
        if args.archives:
            parser.error('--staged cannot be combined with archives')
        sys.exit(check_staged())
    if not args.archives:
        audit((name,(ROOT/name).read_bytes()) for name in tracked())
    for artifact in args.archives:
        audit(archive_files(artifact))
