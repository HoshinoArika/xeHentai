# xeHentai

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

Download galleries in batches, verify local images and resume interrupted work. Use a local folder or an SMB share. Choose image sources, repair missing pages, preserve reading order and optionally create ZIP archives.

## Windows quick start

Install Python 3.10 or later. Open PowerShell in the project root and run these commands once.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\User\download.bat
```

The first launch creates missing personal files. If it stops for missing credentials or URLs, fill in the files below and run [User/download.bat](User/download.bat) again. Existing files are preserved.

| File | Purpose |
|---|---|
| `User/config.py` | Destination, quality, naming, verification and cleanup. See the [example](examples/config.example.py) |
| `User/urls.txt` | One gallery URL per line. Blank lines and lines starting with `#` are ignored |
| `User/cookie.txt` | A single Cookie header value. Keep it private |
| `User/naming_aliases.local.json` | Optional naming aliases |

## Command line

Run these commands in your Python environment. On Windows, substitute `.\.venv\Scripts\python.exe` for `python` to use the environment above.

```sh
python -m pip install -r requirements.txt
python xeH.py --help
python xeH.py --version
python xeH.py --show-config
```

- `python xeH.py --urls-file User/urls.txt` reads the URL list. Positional URLs are combined with this list. Add `--no-urls-file` to use only positional URLs.
- `--download-range 5-10,15` selects pages 5 through 10 and page 15. Omit it to process all pages.
- `--check-only --verify-level full` verifies local images offline. Use `--preview-names` or `--preview-image-names` separately to preview folder or image names.
- Use `-i` for interactive mode. Repeat `-p` to configure multiple proxies. Installing with `python -m pip install .` also provides the `xeH` command.

## Recovery

Keep the gallery directory and its recovery data together. Rerun the same URLs after an interruption. If the site asks you to wait, requests pause until a single recovery request can be checked. Resolve any login or browser verification prompts before continuing.

By default the runtime directory keeps the last ten runs. Start with `run.json` and `foreground.log`. Check `failed_urls.txt` for failures and `pending_urls.txt` for unfinished work or pending quality checks. Remove personal information before sharing logs.

## Documentation

[Local Web UI and RPC](docs/features/RPC.md) · [User folder](User/README.md) · [Usage](docs/features/SAFE_DOWNLOAD.zh.md) · [Configuration](docs/configuration/UNIFIED_CONFIG.zh.md) · [Manifest](docs/features/MANIFEST_FORMAT.zh.md) · [Privacy](docs/configuration/PRIVACY.zh.md) · [Releases](docs/RELEASE.zh.md) · [Changelog](CHANGELOG.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
