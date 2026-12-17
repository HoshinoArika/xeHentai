"""Opt-in fork updates. No updates are written to Git or installed environments."""
from urllib.parse import urljoin, urlparse

import requests

from ..i18n import i18n
from ..util import logger
from .github import GithubUpdater
from .archive import LIMIT, standalone, stage


def _validate_host(url):
    parsed = urlparse(url)
    if (parsed.scheme != 'https' or parsed.username is not None or parsed.port not in (None, 443)
            or '\\' in parsed.netloc or parsed.hostname not in (
                'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com')):
        raise ValueError('Unexpected release host')


def fetch(session, info):
    url = info.download_link
    for _ in range(6):
        _validate_host(url)
        with session.get(url, timeout=(5, 30), stream=True, allow_redirects=False) as response:
            response.raise_for_status()
            _validate_host(response.url)
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('Location')
                if not location:
                    raise ValueError('Missing release redirect target')
                url = urljoin(response.url, location)
                continue
            if response.status_code != 200:
                raise ValueError('Unexpected release status')
            data = bytearray()
            for part in response.iter_content(65536):
                if len(data) + len(part) > LIMIT:
                    raise ValueError('Release exceeds size limit')
                data.extend(part)
        stage(data, info)
        return
    raise ValueError('Too many release redirects')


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
