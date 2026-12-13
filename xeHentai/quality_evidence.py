"""Optional, read-only bridge from a verified offline inventory to gallery manifests."""
import json
import lzma
from pathlib import Path
import re
import time

from . import quality_policy as policy


def load(path):
    if not path:
        return {}
    with lzma.open(Path(path), 'rb') as stream:
        raw = stream.read(32 * 1024**2 + 1)
    if len(raw) > 32 * 1024**2:
        raise ValueError('quality evidence file too large')
    data = json.loads(raw)
    if data['version'] != policy.VERSION or not 0 < data['checked'] <= time.time():
        raise ValueError('unsupported or future quality evidence')
    if not isinstance(data['galleries'],dict):
        raise ValueError('invalid quality galleries')
    return data['galleries']


def apply(data, opts, inventory):
    # Called only after local verification. Do not overwrite a newer decision,
    # apply another gallery's evidence or attribute a conversion to the source.
    if not inventory or opts.get('verify_level') != 'full':
        return 0
    count = 0
    pages = inventory.get(str(data['gid']), {})
    for key, item in data['pages'].items():
        old = item.get('source_quality') or {}
        if (key not in pages or policy.confirmed(item) or old.get('v') == policy.VERSION
                or policy.state(item) == 'converted'):
            continue
        record = pages[key]
        identity = [item.get(k) for k in ('sha256','size','format','bytes')]
        if not isinstance(record,list) or len(record) != 5 or record[:4] != identity:
            continue
        if not re.fullmatch('[a-f0-9]{64}', identity[0] or ''):
            continue
        q = record[4]
        if not isinstance(q,dict) or q.get('v') != policy.VERSION:
            continue
        if q.get('s') == 'o':
            if (set(q) != {'v','s','e','h'} or q['e'] != 'hash'
                    or not re.fullmatch('[a-f0-9]{40}',q['h'])):
                continue
        elif q.get('s') in ('e','r'):
            if (set(q) != {'v','s','d','f','a','u'} or not policy.image_format(q['f'])
                    or len(q['d']) != 2 or any(type(x) is not int or x <= 0 for x in [*q['d'],q['a'],q['u']])
                    or any(a < b for a,b in zip(q['d'],identity[1]))
                    or (q['s']=='e') != (q['d']==identity[1])):
                continue
        else:
            continue
        item['source_quality'] = dict(q)
        count += 1
    return count
