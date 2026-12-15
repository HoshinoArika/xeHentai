"""Opt-in fork updates. No updates are written to Git or installed environments."""
from urllib.parse import urlparse

import requests

from ..const import SRC_UPDATE_FILE
from ..i18n import i18n
from ..util import logger
from .github import GithubUpdater
from .archive import LIMIT, standalone, stage, validate


def fetch(session, info):
    url = info.download_link
    with session.get(url, timeout=(5, 30), stream=True) as response:
        response.raise_for_status()
        final = urlparse(response.url)
        if final.scheme != 'https' or final.hostname not in (
                'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'):
            raise ValueError('Unexpected release host')
        data = bytearray()
        for part in response.iter_content(65536):
            if len(data) + len(part) > LIMIT:
                raise ValueError('Release exceeds size limit')
            data.extend(part)
    stage(data, info)


def check_update(l=None, config=None):
    config = config or {}
    mode = config.get('auto_update', 'off')
    if mode not in ('check', 'download'):
        return
    l = l or logger.Logger()
    dev = config.get('update_beta_channel', False)
    l.debug(i18n.UPDATE_CHANNEL % (i18n.UPDATE_DEV_CHANNEL if dev else i18n.UPDATE_RELEASE_CHANNEL))
    try:
        with requests.Session() as session:
            info = GithubUpdater(session).get_latest_release(dev)
            if not info:
                l.debug(i18n.UPDATE_NO_UPDATE)
                return
            l.info(i18n.UPDATE_AVAILABLE % (info.ts, info.message, info.update_id))
            if mode != 'download' or not standalone() or not info.download_link:
                l.info(i18n.UPDATE_DOWNLOAD_MANUALLY)
                return
            fetch(session, info)
            l.info(i18n.UPDATE_COMPLETE)
    except Exception as ex:
        l.warn(i18n.UPDATE_FAILED % str(ex))


def make_src_update_file(infile, path, info):
    """Legacy API refuses an unverified ZIP, even when its file list looks correct."""
    validate(infile, path, info.update_id)
    raise ValueError('Use a release with a verified SHA-256 digest')
