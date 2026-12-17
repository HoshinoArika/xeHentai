"""Validate local Markdown file links without making any HTTP requests."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def main():
    errors = []
    checked = 0
    for path in [*ROOT.glob('*.md'), ROOT/'User/README.md', *(ROOT/'docs').rglob('*.md')]:
        for href in re.findall(r'\]\(([^)\n]+)\)', path.read_text(encoding='utf8')):
            url = urlsplit(href)
            if url.hostname == 'github.com':
                parts = url.path.lower().strip('/').split('/')
                if len(parts) > 1 and parts[1].startswith('xehentai') and parts[:2] != ['hoshinoarika','xehentai']:
                    errors.append((path.name,'link to a different xeHentai repository'))
            if url.scheme or not url.path:
                continue
            target = (path.parent/unquote(url.path)).resolve()
            if not target.is_relative_to(ROOT) or not target.exists():
                errors.append((path.name,href))
            checked += 1
    if errors:
        raise ValueError(errors)
    print('Checked', checked, 'local links')


if __name__ == '__main__':
    main()
