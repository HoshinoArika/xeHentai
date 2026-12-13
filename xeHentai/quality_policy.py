"""Source evidence is independent of the requested mode and of output encoding."""
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, parse_qs
import re
import time

from .const import RE_IMGHASH


def validate(values):
    if values.get('download_quality') == 'original-only' and not values.get('verify_images', True):
        raise ValueError('original-only requires verify_images=True')
    for key, choices in (
        ('download_quality', ('standard', 'prefer-original', 'original-only')),
        ('existing_image_upgrade', ('off', 'smart', 'force')),
        ('original_quota_policy', ('pause-upgrade', 'stop')),
    ):
        if key in values and values[key] not in choices:
            raise ValueError('invalid '+key)
    for key in ('max_upgrade_images_per_run', 'max_upgrade_mib_per_run',
                'quality_metadata_threads', 'quality_recheck_days'):
        value = values.get(key, 1)
        if value is None and key.startswith('max_'):
            continue
        if type(value) is not int or value < int(key == 'quality_metadata_threads'):
            raise ValueError('invalid '+key)


def state(item):
    if item.get('conversion', {}).get('target', 'original') != 'original' and (
            not item.get('original_sha256') or item.get('original_sha256') != item.get('sha256')):
        return 'converted'
    return source_state(item)


def source_state(item):
    q = item.get('source_quality') or {}
    if q.get('s') == 'o' and q.get('e') in ('endpoint', 'hash'):
        return 'original'
    return 'resampled' if q.get('s') == 'r' else 'unknown'


def confirmed(item):
    return state(item) == 'original' or (state(item) == 'converted' and
            source_state(item) == 'original' and bool(item.get('original')))


def needs_check(item, opts):
    if confirmed(item) or opts['existing_image_upgrade'] == 'off' or not opts['quality_metadata_check']:
        return False
    if opts['existing_image_upgrade'] == 'force':
        return True
    age = time.time() - (item.get('source_quality') or {}).get('t', 0)
    return not 0 <= age < opts['quality_recheck_days'] * 86400


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.current = [dict(attrs).get('href') or '', '']
            self.links.append(self.current)

    def handle_endtag(self, tag):
        if tag == 'a':
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data


@dataclass(frozen=True)
class Page:
    preview: str
    name: str
    full: str = ''
    dimensions: tuple = ()
    exact_bytes: int = 0
    digest: str = ''
    scaled: bool = False

    def evidence(self, kind='u', proof='', cache=False):
        q = {'s': kind}
        if proof:
            q['e'] = proof
        if cache:
            q['t'] = int(time.time())
        if kind != 'o':
            if self.dimensions:
                q['d'] = list(self.dimensions)
            if self.exact_bytes:
                q['b'] = self.exact_bytes
        if self.digest:
            q['h'] = self.digest
        return q

    def decision(self, old, force):
        size = tuple(old.get('size') or ())
        if self.dimensions and size:
            if any(a < b for a, b in zip(self.dimensions, size)):
                return False, '本地尺寸更大，保留已有文件'
            if self.dimensions != size:
                return True, '原图分辨率更高'
        if self.exact_bytes and old.get('bytes') and self.exact_bytes != old['bytes']:
            return True, '原图精确字节数不同'
        if self.digest and old.get('conversion', {}).get('target') not in ('jpg','png','webp'):
            return True, '原图内容不同'
        return force, '原图差异未确认'


def describe(html, page_url, preview, filename, gid, fid):
    """Only a page-bound site endpoint or explicit original rendition is eligible."""
    parser = Links()
    parser.feed(html)
    dimensions, exact, full = (), 0, ''
    for href, label in parser.links:
        url = urljoin(page_url, href)
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or p.netloc != urlsplit(page_url).netloc:
            continue
        query = parse_qs(p.query)
        if p.path != '/fullimg.php' or query.get('gid') != [str(gid)] or query.get('page') != [str(fid)] or not query.get('key'):
            continue
        if not re.search(r'Download\s+original\b', label, re.I):
            continue
        full = url
        match = re.search(r'(\d+)\s*[x×]\s*(\d+)', label)
        if match:
            dimensions = tuple(map(int, match.groups()))
        count = re.search(r'\b([\d,]+)\s+bytes?\b', label, re.I)
        if count:
            exact = int(count[1].replace(',', ''))
        break
    preview = urljoin(page_url, unescape(preview))
    if urlsplit(preview).scheme not in ('https', 'http'):
        raise ValueError('invalid image scheme')
    hashes = RE_IMGHASH.findall(preview)
    original = bool(re.search(r'[/&?;]xres=(?:org|original)(?:[/;&]|$)', preview))
    scaled = bool(re.search(r'[/&?;]xres=\d+(?:[/;&]|$)', preview))
    digest = ''
    if original and hashes and not scaled:
        digest, size, width, height, _ = hashes[-1]
        if not full:
            dimensions, exact = (int(width), int(height)), int(size)
        elif (dimensions and (int(width), int(height)) != dimensions) or (exact and int(size) != exact):
            digest = ''
    return Page(preview, filename, full, dimensions, exact, digest, scaled)
