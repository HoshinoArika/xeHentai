# coding:utf-8
# Contributor:
#      fffonion        <fffonion@gmail.com>

class UpdateInfo(object):
    def __init__(self, update_id, download_link, ts, message):
        self.update_id = update_id
        self.download_link = download_link
        self.message = message
        self.ts = ts
