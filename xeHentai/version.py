"""Fork identity and the release tag grammar shared by runtime and tooling."""
from functools import lru_cache
from pathlib import Path
import platform
import re
import sys

__version__ = '3.0.0'
UPSTREAM = '2.023'
REPOSITORY = 'HoshinoArika/xeHentai'
PROJECT = 'https://github.com/' + REPOSITORY
RELEASES = PROJECT + '/releases'
ARCHIVE = getattr(globals().get('__loader__'), 'archive', None)
ROOT = Path(ARCHIVE).resolve().parent if ARCHIVE else Path(__file__).resolve().parents[1]


def key(version):
    match = re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:(a|b|rc)([1-9]\d*))?', version, re.ASCII)
    if not match:
        raise ValueError('Expected X.Y.Z or a prerelease such as X.Y.Zb1')
    major, minor, patch, stage, serial = match.groups()
    return int(major), int(minor), int(patch), ('a','b','rc',None).index(stage), int(serial or 0)


@lru_cache(maxsize=1)
def revision():
    # Do not execute Git on every launcher invocation. Only report a validated hash.
    git = ROOT/'.git'
    try:
        if git.is_file():
            git = git.parent / git.read_text().strip().removeprefix('gitdir: ')
        head = (git/'HEAD').read_text().strip()
        if head.startswith('ref: refs/'):
            ref = head[5:]
            if '..' in ref or '\\' in ref:
                return None
            try:
                head = (git/ref).read_text().strip()
            except FileNotFoundError:
                head = next((row.split()[0] for row in (git/'packed-refs').read_text().splitlines()
                             if row.endswith(' '+ref)), '')
        if re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', head):
            return head[:12]
    except (OSError, UnicodeError):
        pass
    return None


def identity():
    overlay = re.fullmatch(r'\.xeh-update-([a-f0-9]{64})\.zip', Path(ARCHIVE).name) if ARCHIVE else None
    return dict(version=__version__, upstream=UPSTREAM, commit=revision(),
                overlay_sha256=overlay[1] if overlay else None,
                python=platform.python_version(), platform=sys.platform)


def display():
    return '%s (upstream %s, %s, Python %s, %s)' % (
        __version__, UPSTREAM, revision() or 'release', platform.python_version(), sys.platform)
