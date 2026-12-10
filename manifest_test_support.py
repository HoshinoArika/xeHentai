"""Read public manifest formats in acceptance tests without assuming text encoding."""
from xeHentai import manifest

def read_manifest_json(path):
    return manifest.load(path)
