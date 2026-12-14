"""Source evidence is independent of the requested mode and of output encoding."""
from dataclasses import dataclass, field
import math
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, parse_qs, unquote
import re
import time

from .const import RE_IMGHASH


MODES = ('standard', 'prefer-original', 'original-only', 'prefer-smaller', 'prefer-larger')
POLICIES = ('inherit', 'accept-standard', 'prefer-original', 'keep-existing',
            'prefer-smaller', 'prefer-larger')
LIMITS = ('max_upgrade_images_per_run', 'max_upgrade_mib_per_run', 'max_quality_checks_per_run')
VERSION = 2


def validate(values):
    if values.get('download_quality') == 'original-only' and not values.get('verify_images', True):
        raise ValueError('original-only requires verify_images=True')
    for key, choices in (
        ('download_quality', MODES),
        ('resampled_image_policy', POLICIES),
        ('reencoded_image_policy', POLICIES),
        ('existing_image_upgrade', ('off', 'smart', 'force')),
        ('original_quota_policy', ('pause-upgrade', 'stop')),
    ):
        if key in values and values[key] not in choices:
            raise ValueError('invalid '+key)
        if (key.endswith('_image_policy') and values.get('download_quality') == 'original-only'
                and values.get(key, 'inherit') not in ('inherit', 'prefer-original')):
            raise ValueError('严格原图不能使用 '+key+' 降低要求')
    for key in LIMITS + ('quality_metadata_threads', 'quality_recheck_days', 'quality_check_lookahead',
                         'site_limit_extra_wait_seconds', 'site_limit_default_wait_seconds',
                         'site_limit_max_resume_attempts'):
        value = values.get(key, 1)
        if value is None and key in LIMITS:
            continue
        if type(value) is not int or value < int(key in ('quality_metadata_threads','site_limit_default_wait_seconds')):
            raise ValueError('invalid '+key)
    interval = values.get('quality_request_interval', 1.5)
    if type(interval) not in (float, int) or not 0 < interval < float('inf'):
        raise ValueError('invalid quality_request_interval')
    low = values.get('quality_request_min_interval', 1.1)
    high = values.get('quality_request_max_interval', 10.)
    if any(type(n) not in (int,float) or not 0 < n < float('inf') for n in (low, high)):
        raise ValueError('invalid quality request interval bounds')
    if low > high or (values.get('quality_adaptive_rate') and not low <= interval <= high):
        raise ValueError('quality request intervals require minimum <= initial <= maximum')


def state(item):
    if item.get('conversion', {}).get('target', 'original') != 'original' and (
            not item.get('original_sha256') or item.get('original_sha256') != item.get('sha256')):
        return 'converted'
    return source_state(item)


def source_state(item):
    q = item.get('source_quality') or {}
    if q.get('s') == 'o' and q.get('e') in ('endpoint', 'hash'):
        return 'original'
    return {'r':'resampled', 'e':'reencoded'}.get(q.get('s'), 'unknown')


def confirmed(item):
    return state(item) == 'original' or (state(item) == 'converted' and
            source_state(item) == 'original' and bool(item.get('original')))


def preference(kind, opts, existing):
    mode = opts['download_quality']
    if mode == 'original-only':
        return mode
    key = {'r':'resampled_image_policy', 'e':'reencoded_image_policy'}.get(kind)
    override = opts.get(key, 'inherit')
    if override == 'inherit' or (override == 'keep-existing' and not existing):
        return mode
    return override


def choose(kind, opts, existing, standard_bytes, original_bytes, uncertainty=0):
    """Return original, preview, keep or unknown without fetching either rendition."""
    mode = preference(kind, opts, existing)
    if mode == 'keep-existing':
        return 'keep'
    if mode in ('standard', 'accept-standard'):
        return 'preview'
    if mode in ('prefer-smaller', 'prefer-larger'):
        if not standard_bytes or not original_bytes or abs(standard_bytes-original_bytes) <= uncertainty:
            return 'unknown'
        return 'original' if (original_bytes > standard_bytes) == (mode == 'prefer-larger') else 'preview'
    return 'original'


def cached_choice(item, opts):
    if confirmed(item):
        return 'original-confirmed'
    q = item.get('source_quality') or {}
    if q.get('v') != VERSION or q.get('s') not in ('r', 'e'):
        return 'unknown'
    return choose(q['s'], opts, True, q.get('p') or item.get('bytes'),
                  q.get('b') or q.get('a'), q.get('u', 0))


def needs_check(item, opts):
    if confirmed(item) or opts['existing_image_upgrade'] == 'off' or not opts['quality_metadata_check']:
        return False
    choice = cached_choice(item, opts)
    if choice in ('keep', 'preview'):
        return False
    q = item.get('source_quality') or {}
    if q.get('v') != VERSION or opts['existing_image_upgrade'] == 'force':
        return True
    if choice == 'original' and q.get('d'):
        return True
    age = time.time() - q.get('t', 0)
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

    original_format: str = ''
    estimate: int = 0
    uncertainty: int = 0
    preview_hash: str = ''
    preview_bytes: int = 0
    preview_size: tuple = ()
    preview_format: str = ''
    fetched: float = field(default_factory=time.monotonic)

    reload_url: str = field(default='', repr=False, compare=False)

    def source_kind(self):
        if self.digest:
            return 'o'
        if self.full and self.dimensions and self.preview_size:
            if self.dimensions == self.preview_size:
                if (self.original_format and self.preview_format and self.original_format != self.preview_format
                        or self.exact_bytes and self.exact_bytes != self.preview_bytes
                        or self.estimate and abs(self.estimate-self.preview_bytes) > self.uncertainty):
                    return 'e'
                return 'u'
            if all(a >= b for a,b in zip(self.dimensions,self.preview_size)):
                return 'r'
            return 'u'
        return 'r' if self.scaled else 'u'

    def choice(self, opts, existing, size=0):
        if self.digest:
            return 'original'
        return choose(self.source_kind(), opts, existing, self.preview_bytes or size,
                      self.exact_bytes or self.estimate, self.uncertainty)

    def evidence(self, kind='u', proof='', cache=False):
        q = {'s': kind, 'v': VERSION}
        if proof:
            q['e'] = proof
        if cache:
            q['t'] = int(time.time())
        if kind != 'o':
            if self.dimensions:
                q['d'] = list(self.dimensions)
            if self.exact_bytes:
                q['b'] = self.exact_bytes
            if self.estimate:
                q.update(a=self.estimate, u=self.uncertainty)
            if self.original_format:
                q['f'] = self.original_format
            if self.preview_bytes:
                q['p'] = self.preview_bytes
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


def image_format(ext):
    fmt = {'JPG':'JPEG', 'WBP':'WEBP', 'TIF':'TIFF', 'APNG':'PNG'}.get(ext.upper(), ext.upper())
    return fmt if fmt in ('JPEG','WEBP','PNG','GIF','AVIF','TIFF','BMP') else ''


def describe(html, page_url, preview, filename, gid, fid):
    """Only accept a labeled, same-origin endpoint bound to this gallery and page."""
    parser = Links()
    parser.feed(html)
    origin = urlsplit(page_url)
    dimensions, exact, full = (), 0, ''
    fmt, estimate, uncertainty = '', 0, 0
    for href, label in parser.links:
        if not re.search(r'Download\s+original\b', label, re.I):
            continue
        url = urljoin(page_url, href)
        p = urlsplit(url)
        if (p.scheme not in ('http', 'https') or p.scheme != origin.scheme or p.netloc != origin.netloc
                or p.hostname not in ('exhentai.org', 'e-hentai.org', 'g.e-hentai.org')
                or p.username is not None or p.fragment):
            continue
        query = parse_qs(p.query, keep_blank_values=True)
        modern = re.fullmatch(r'/fullimg/(\d+)/(\d+)/([^/]+)/([^/]+)',p.path)
        if modern:
            if (modern.groups()[:2] != (str(gid), str(fid)) or
                    any(unquote(part) in ('.', '..') or re.search(r'[/\\\x00-\x1f]', unquote(part))
                        for part in modern.groups()[2:]) or 'gid' in query or 'page' in query):
                continue
            fmt = image_format(unquote(modern[4]).rpartition('.')[-1])
        elif not (p.path == '/fullimg.php' and query.get('gid') == [str(gid)]
                  and query.get('page') == [str(fid)] and len(query.get('key', [])) == 1 and query['key'][0]):
            continue
        full = url
        match = re.search(r'(\d+)\s*[x×]\s*(\d+)', label)
        if match:
            dimensions = tuple(map(int, match.groups()))
        count = re.search(r'\b([\d,]+(?:\.\d+)?)\s*(bytes?|[kmgt]?i?b)\b', label, re.I)
        if count:
            value, unit = count[1].replace(',', ''), count[2].lower()
            if unit in ('byte','bytes','b') and value.isdigit():
                exact = int(value)
            elif unit[0] in 'kmgt':
                factor = 1024 ** (' kmgt'.index(unit[0]))
                estimate = round(float(value)*factor)
                uncertainty = math.ceil(factor*10**(-len(value.partition('.')[2])))
                if 'i' not in unit:
                    uncertainty += abs(estimate-round(float(value)*1000**(' kmgt'.index(unit[0]))))
        break
    preview = urljoin(page_url, unescape(preview))
    if urlsplit(preview).scheme not in ('https', 'http'):
        raise ValueError('invalid image scheme')
    hashes = RE_IMGHASH.findall(preview)
    original = bool(re.search(r'[/&?;]xres=(?:org|original)(?:[/;&]|$)', preview))
    scaled = bool(re.search(r'[/&?;]xres=\d+(?:[/;&]|$)', preview))
    digest, ph, pb, ps, pf = '', '', 0, (), ''
    if hashes:
        ph, size, width, height, ext = hashes[-1]
        pb, ps, pf = int(size), (int(width),int(height)), image_format(ext)
        if original and not scaled and (not dimensions or dimensions == ps) and (not exact or exact == pb):
            digest, dimensions, exact = ph, ps, pb
    return Page(preview, filename, full, dimensions, exact, digest, scaled,
                fmt, estimate, uncertainty, ph, pb, ps, pf)
