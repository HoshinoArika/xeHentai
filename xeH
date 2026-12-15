#!/usr/bin/env python
from xeHentai import const
from xeHentai.bootstrap import main, legacy_warning

SRC_UPDATE_FILE = const.SRC_UPDATE_FILE


def load_update():
    """Compatibility hook. Never inject an unverified legacy ZIP."""
    legacy_warning(SRC_UPDATE_FILE)


if __name__ == "__main__":
    main()
