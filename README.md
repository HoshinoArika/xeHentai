# xeHentai

[![Offline regression](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml) · [Project releases](https://github.com/HoshinoArika/xeHentai/releases)

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

**xeHentai downloads galleries from E-Hentai and ExHentai and helps maintain an existing library on a local drive or NAS.** Download entire galleries or selected pages, repair missing files, upgrade individual images, organize filenames and optionally create ZIP archives.

## What you can do

- **Work through a list of galleries.** Put URLs in a text file. While one gallery downloads, background checks can inspect upcoming folders, images and filenames. At the end, separate lists tell you which links failed and which still need attention.
- **Check and repair an existing library.** Run `--check-only --verify-level full` offline to detect empty files and decoding errors and find missing pages against a manifest. Rerun the original URLs to repair the library and reuse valid files.
- **Choose what to keep.** For example, prefer originals but accept same-size versions re-encoded by the site. Keep the received formats and use the gallery ID and zero-padded page number to preserve reading order across file types when sorting by name.

**Suppose a 300-page gallery is missing page 18 and the file for page 76 cannot be decoded.** If the other 298 pages can be mapped and verified, only those two pages need repair. If a valid local copy of page 76 is available, only page 18 needs an image download. This assumes optional quality upgrades are off. A normal run may still request web pages.

## What changed since xeHentai 2.023

| Task | Original capabilities | Improvements in this version |
|---|---|---|
| Check completeness | Checked transfer length and recognized completion markers, ZIPs and nonempty numbered files on reruns | Full verification decodes each image and all animation frames, compares SHA-256 when a baseline exists and distinguishes a selected range from a whole gallery |
| Move a library | Located folders by title and could save task sessions | Each gallery carries a compressed manifest with its identity, page mappings, filenames and source evidence. Keep it with the images and point to the new root, even without old run history |
| Choose image versions | Could request originals | Set separate policies for resized and same-size re-encoded images, reuse source evidence, upgrade eligible pages and cap upgrade count and traffic |
| Keep reading order | Supported numbered or original filenames and duplicate-page copies | Combine the ID, padded index and original filename. Resume interrupted renames from page mappings. Duplicate pages remain independently readable when copied to another device |
| Manage long titles and NAS workloads | Named folders by title | Combine titles, artists and categories while prioritizing the title within SMB byte limits. Share parallel verification workers and a bounded prefetch budget across galleries |
| Recover from interruptions | Retried requests, refreshed image URLs and restored tasks | Coordinate site waits, retry failed pages after recovery and resume eligible quality transfers at a byte offset when the server and file identity allow it |
| Understand results | Console and file logs with speed reporting | Follow each gallery by stage, distinguish missing pages, repairs and upgrades, and keep reports and retry lists for the last ten completed runs by default |

**What is enabled?** Built-in defaults use `full` verification, preserve the received format and disable upgrades of existing images and ZIP creation. The [example profile](examples/config.example.py) also enables parallel checks, background preparation and renaming of existing files. Existing profiles are preserved. Run `python xeH.py --show-config` to check your settings.

## Choose a workflow

| Goal | Start here |
|---|---|
| Routine Windows batches | [Full launcher](User/download.bat) and the personal files below |
| One gallery, a page range or a custom profile | [Complete command-line reference](docs/CLI.md) |
| Check an existing library | Offline commands below |
| Manage the queue from a browser | [Local panel and JSON-RPC](docs/features/RPC.md) |

[Changelog](CHANGELOG.md) · [Detailed changes and verification scope](CHANGE_RECORD.zh.md)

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
| `User/naming_aliases.local.json` | Naming aliases. For manual setup, copy the [example](examples/naming_aliases.json) to this path or set `paths.name_aliases_file` to `None` |

## Command line and profiles

Run commands from the source root. On Windows use `.\.venv\Scripts\python.exe` in place of `python` for the environment above. On Linux or macOS run `python3 -m venv .venv`, then `. .venv/bin/activate` and `python -m pip install -r requirements.txt`. Installing with `python -m pip install .` provides the `xeH` command. Give an installed copy the path to your profile with `xeH --config "path/to/config.py" --show-config`.

```sh
python xeH.py --version
python xeH.py --help
python xeH.py --show-config
python xeH.py --config User/config.py --verify-mode parallel --verify-cores 4 --show-config
```

The last example shows a temporary override without downloading. Check the output directory, URL file and Cookie file before starting. The output can include private paths. See the [full option and configuration reference](docs/CLI.md) for valid choices, aliases and built-in defaults.

- Select a profile with `--config` or `XEH_CONFIG_FILE`. Otherwise the source checkout looks for `User/config.py` and then the legacy root `config.py`. Unspecified fields inherit built-in defaults. Explicit CLI settings override profile values. Only use trusted profiles because Python executes them.
- Without the Windows launcher, copy the [example](examples/config.example.py) to `User/config.py` if missing and create the input files above. The example enables parallel checks, existing filename migration and background preparation. Built-in defaults differ. Edit the existing configuration groups and preserve local changes.
- Profile paths are relative to the profile folder. CLI `-d` uses the working directory. For SMB, set `paths.dir` to a path such as `r"\\server\share\Comics"` and check permissions to read, write and rename files.

In `paths`, set `finished_dir` to verify and upgrade existing galleries in place. IDs in `pending_delete_dir` take precedence and are skipped without deletion. Both settings default to `None`. New galleries go to `dir` only. Remove the corresponding URLs before emptying the pending folder to prevent a later download.

## Downloading and selecting versions

Replace `GALLERY_URL` with your URL. Positional links are combined with the URL file. **Use `--no-urls-file` to process only explicit links.** The configured Cookie file still applies.

```sh
python xeH.py --no-urls-file "GALLERY_URL" --download-range "5-10,15" -a False
python xeH.py --urls-file User/urls.txt --cookie-file User/cookie.txt -d "./downloads"
python xeH.py --urls-file User/urls.txt --download-quality prefer-original --reencoded-image-policy accept-standard --existing-image-upgrade smart --quality-metadata-check True --image-format original
```

1. The first command selects seven pages, 5 through 10 and 15. Page numbers start at one. A successful range check only covers the selection. Without a range, the entire gallery is selected.
2. The second processes a list. The normal workflow uses gallery manifests and page mappings to reuse valid files. Missing or damaged pages can trigger downloads. Metadata queries and selected quality upgrades can still use the network.
3. The last command prefers originals but accepts same-size site re-encodes. It also checks suitable existing pages. Confirmed originals are kept. For strict originals enable verification, use `--download-quality original-only` and set both image policies to `inherit` or `prefer-original`. The example’s `accept-standard` conflicts with strict mode. `prefer-smaller` and `prefer-larger` compare file sizes when reliable evidence exists.

`--image-format original` avoids local re-encoding, so JPEG, PNG and WebP can coexist. Only newly encoded JPEGs use `--image-quality`. It has no effect on original files, PNG or lossless WebP. Sort by name with `--image-name-mode id-index-original --image-index-width 6` to place `42_000002_photo.webp` before `42_000010_cover.jpg`.

With `-a False`, ZIP-only galleries may download again because only folders count. With `-a True`, archiving may remove the source folder. With verification enabled, the program checks the archive first and keeps folders with unarchived files. Back up separately if you need both copies.

## Offline workflows

Point each command to the parent directory containing your galleries. Choose one offline operation at a time.

```sh
python xeH.py -d "./downloads" --check-only --verify-level full
python xeH.py -d "./downloads" --preview-names --gallery-name "{title_enriched} {compact_meta}"
python xeH.py -d "./downloads" --preview-image-names --image-name-mode id-index-original --check-image-names True
python xeH.py -d "./downloads" --cleanup-existing --gallery-id 42 --dry-run
python xeH.py -d "./downloads" --compact-manifests --dry-run
```

- Full verification decodes images and can write progress or reports. It cannot discover new pages online. Without a manifest it can check present images but cannot confirm page completeness. A folder of valid unmapped images yields `unmapped` and exit code 1. Inspect `check_report.html` or `check_report.json`. Rerun the original links to repair missing pages.
- Preview commands leave names unchanged. To apply verified page mappings replace `--preview-image-names` with `--rename-existing --rename-existing-images True`. Folder migrations run during normal processing.
- Replace 42 with your gallery ID. Omitting the ID broadens the scope to the download root. Review the preview before removing `--dry-run`. The default `complete` policy may remove managed historical files after the entire gallery passes safety checks. Cleanup and compaction previews exit with code 1 when no records match.
- Compaction only changes metadata. Normal runs also compact eligible older manifests. Keep the hidden `.xeh-manifest.json.xz` or legacy manifest, images and recovery data together when moving a gallery.

## Running modes and proxies

- `python xeH.py -i --no-urls-file` prompts for links and settings. Separate links with commas. An explicit queue finishes and exits. Without input URLs the process can wait for RPC tasks. Stop with Ctrl+C.
- `--daemon` forks on POSIX and ignores interactive mode. `-d` selects the destination. Background prechecks are independent. Windows batches normally share one process. Set `launcher.batch_reuse=False` for a process per URL.
- Use `-p http://127.0.0.1:8080` or `-p socks5h://127.0.0.1:1080` with a proxy you control. Repeated options replace the profile list. SOCKS5h resolves names on the proxy, SOCKS5 locally. Legacy Glype support requires a trusted endpoint.
- Proxies normally handle pages and images. Set both `network.proxy_image` and `network.proxy_image_only` to False for page requests only. `--proxy-image-only` takes precedence for image hosts only.
- For browser control, set a private RPC secret and start `python xeH.py --no-urls-file --rpc-interface 127.0.0.1 --rpc-port 8010`. Open `http://127.0.0.1:8010/ui/`. See [local panel and RPC examples](docs/features/RPC.md).

## Recovery and diagnostics

Press Ctrl+C once, wait for shutdown, then rerun the same list and destination. Quality transfers can resume at a validated byte offset when a strong ETag and server range support are available. Otherwise a page may restart. Preserve `.partials`, `.originals` and pending rename records.

| Symptom | What to check |
|---|---|
| Site countdown | Network requests pause. Local work may continue. One recovery request is checked before normal traffic resumes. Resolve login or browser challenges directly. |
| Pending quality checks | Account quotas and local limits on upgrade count, MiB and source checks are separate. `unlimited` only removes a local budget. |
| Failed or unfinished work | In the latest `runtime/runs/` folder inspect `run.json`, `foreground.log`, `background_precheck.log`, `failed_urls.txt` and `pending_urls.txt`. Pass the desired list via `--urls-file`. Copy it outside rotating history first. |
| Repeated connection failures | Check `network_summary.json` and `diagnostic.log`. Replay warnings and errors offline with `python xeH.py --replay-log "path/to/log"`. |
| No automatic update | Updates default to `off`. Only standalone source releases load verified updates. Git and pip installations can check for updates. See [releases](docs/RELEASE.zh.md). |

Download CLI exit codes include 0 for completion, 1 for failure, 2 for argument errors, 3 when a site pause ends the batch and 130 for user cancellation. Check quality warnings even on success. Use the launcher summary for BAT results. By default ten completed runs are retained. Remove private details before sharing logs.

## Documentation

[Local Web UI and RPC](docs/features/RPC.md) · [User folder](User/README.md) · [Usage](docs/features/SAFE_DOWNLOAD.zh.md) · [Configuration](docs/configuration/UNIFIED_CONFIG.zh.md) · [Manifest](docs/features/MANIFEST_FORMAT.zh.md) · [Privacy](docs/configuration/PRIVACY.zh.md) · [Releases](docs/RELEASE.zh.md) · [Changelog](CHANGELOG.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
