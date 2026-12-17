#!/usr/bin/env python
# coding:utf-8
# constants module
# Contributor:
#      fffonion        <fffonion@gmail.com>

import os
import re
import sys
import locale

from .version import __version__

# Windows locale names can be localized. Use the language identifier there.
if os.name == 'nt':
    from ctypes import windll
    LOCALE = locale.windows_locale.get(windll.kernel32.GetUserDefaultLCID())
else:
    LOCALE = locale.getlocale()[0]

SCRIPT_NAME = "xeHentai"

# https://github.com/soimort/you-get/you-get
if getattr(sys, 'frozen', False):
    # The application is frozen
    FILEPATH = os.path.dirname(os.path.realpath(sys.executable))
else:
    # The application is not frozen
    FILEPATH = sys.path[0]
    if FILEPATH.endswith(".zip"):
        FILEPATH = sys.path[1]

RENAME_TMPDIR = "-xeh-conflict-"
RE_INDEX = re.compile(r'.+/(\d+)/([^\/]+)/*')
RE_GALLERY = re.compile(r'/([a-f0-9]{10})/[^\-]+\-(\d+)')
RE_IMGHASH = re.compile(r'/([a-f0-9]{40})-(\d+)-(\d+)-(\d+)-([a-z]{,4})')
RE_FULLIMG = re.compile(r'fullimg.php\?gid=([a-z0-9]+)&page=(\d+)&key=')

__restr_webpage = r'^https*://([^\.]+\.)*(?:[g\.]*e-|ex)hentai.org'
RE_URL_WEBPAGE = re.compile(__restr_webpage)
RE_URL_IMAGE = re.compile('(?!%s)' % __restr_webpage)
# matches all
RE_URL_ALL = re.compile('.')

RE_LOCAL_ADDR = re.compile(r'(^localhost)|(^127\.)|(^192\.168\.)|(^10\.)|(^172\.1[6-9]\.)|(^172\.2[0-9]\.)|(^172\.3[0-1]\.)|(^::1$)|(^[fF][cCdD])')

RESTR_SITE = r"https*://(?:[g\.]*e\-|ex)hentai\.org"

QUOTA_EXCEEDED_CONTENT_LENGTHS = (925, 28658, 144, 210, 1009)

DEFAULT_MAX_REDIRECTS = 30

XEH_STATE_RUNNING = 0
XEH_STATE_SOFT_EXIT = 1 # wait until current task finish and exit
XEH_STATE_FULL_EXIT = 2 # finish current task stage and exit
XEH_STATE_CLEAN = 3

TASK_STATE_PAUSED = 0
TASK_STATE_WAITING = 1
TASK_STATE_GET_META = 2
TASK_STATE_SCAN_PAGE = 3
TASK_STATE_SCAN_IMG = 4
TASK_STATE_SCAN_ARCHIVE = 5
TASK_STATE_DOWNLOAD = 10
TASK_STATE_MAKE_ARCHIVE = 19
TASK_STATE_FINISHED = 20
TASK_STATE_FAILED = -1

ERR_NO_ERROR = 0
ERR_URL_NOT_RECOGNIZED = 1000
ERR_CANT_DOWNLOAD_EXH = 1001
ERR_ONLY_VISIBLE_EXH = 1002
ERR_GALLERY_REMOVED = 1004
ERR_IMAGE_RESAMPLED = 1005
ERR_QUOTA_EXCEEDED = 1006
ERR_KEY_EXPIRED = 1007
ERR_NO_PAGEURL_FOUND = 1008
ERR_CONNECTION_ERROR = 1009
ERR_IP_BANNED = 1010
ERR_HATH_NOT_FOUND = 1011
ERR_IMAGE_BROKEN = 1012
ERR_SCAN_REGEX_FAILED = 1013
ERR_STREAM_NOT_IMPLEMENTED = 1014
# Explicit removed/unavailable HTML is distinct from an actual HTTP 404 response.
ERR_GALLERY_UNAVAILABLE = 1015
ERR_TASK_NOT_FOUND = 1101
ERR_SAVE_SESSION_FAILED = 1103
ERR_TASK_LEVEL_UNDEF = 1104
ERR_DELETE_RUNNING_TASK = 1105
ERR_TASK_CANNOT_PAUSE = 1106
ERR_TASK_CANNOT_RESUME = 1107
ERR_RPC_UNAUTHORIZED = 1200
ERR_CANNOT_CREATE_DIR = 1300
ERR_CANNOT_MAKE_ARCHIVE = 1301
ERR_NOT_RANGE_FORMAT = 1302
ERR_RPC_PARSE_ERROR = -32700
ERR_RPC_INVALID_REQUEST = -32600
ERR_RPC_METHOD_NOT_FOUND = -32601
ERR_RPC_INVALID_PARAMS = -32602
ERR_RPC_EXEC_ERROR = -32603


class DownloadAbortedException(Exception):
    pass
