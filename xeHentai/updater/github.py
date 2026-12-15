"""Only trust versioned GitHub Release assets published by this fork."""
import re
from . import Updater, UpdateInfo
from ..version import RELEASES, REPOSITORY, __version__, key


class GithubUpdater(Updater):
    def __init__(self, session):
        self.session = session

    def get_latest_release(self, dev=False):
        response = self.session.get('https://api.github.com/repos/'+REPOSITORY+'/releases',
                                    params={'per_page': 100}, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('Release API returned HTTP %s' % response.status_code)
        best = key(__version__)
        result = None
        for release in response.json():
            tag = release.get('tag_name', '')
            if release.get('draft') or not tag.startswith('v'):
                continue
            try:
                version = key(tag[1:])
            except ValueError:
                continue
            if version <= best or ((release.get('prerelease') or version[3] < 3) and not dev):
                continue
            best = version
            name = 'xeHentai-'+tag[1:]+'.zip'
            link = RELEASES+'/download/'+tag+'/'+name
            result = UpdateInfo(tag[1:], None, release.get('published_at'), tag)
            for asset in release.get('assets', []):
                digest = asset.get('digest') or ''
                if (asset.get('name') == name and asset.get('browser_download_url') == link
                        and re.fullmatch('sha256:[0-9a-f]{64}', digest)):
                    result.download_link = link
                    result.sha256 = digest[7:]
                    break
        return result

    def get_src_path_in_archive(self, info):
        return 'xeHentai'
