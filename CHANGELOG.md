# Changelog

Current fork additions, compatibility notes, configuration and regression scope are documented in [CHANGE_RECORD.zh.md](CHANGE_RECORD.zh.md).


## Unreleased

- Group terminal help by task and publish matching references in [English](docs/CLI.md), [简体中文](docs/CLI.zh.md) and [繁體中文](docs/CLI.cht.md).
- Document range selection, source policies, proxy behavior, offline maintenance, recovery, exit codes and authenticated RPC calls.
- Compare gallery maintenance features with xeHentai 2.023 and clarify manual profile setup, missing manifests and image encoding.
- Serve a local task panel at /ui/ and keep RPC credentials out of URLs and console output.
- Use system or proxy DNS and the downloader’s existing retry controls for site requests.
- Keep site credentials off external image requests and retain range headers across redirects.
- Check release redirects before following them and reject packages missing runtime modules.
- Update the three getting-started guides and remove obsolete setup and download instructions.

## 3.0.0

- Preserve the original flat package layout, Windows launcher and command-line entry points. Share startup logic across source and installed commands.
- Default updates to off. Check this fork's versioned GitHub releases on request, validate downloaded assets and pin the version across one launcher run.
- Add offline CI, release file checks and package installation tests. See the [release guide](docs/RELEASE.zh.md).
