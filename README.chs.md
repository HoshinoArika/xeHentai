# xeHentai

[![离线回归状态](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml) · [本仓库发布页](https://github.com/HoshinoArika/xeHentai/releases)

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

**xeHentai 是一个面向 E-Hentai 和 ExHentai 的批量下载与本地图库维护工具。** 可以整本下载、指定页码，也可以检查电脑或 NAS 上已有的画廊，补齐缺页、按页升级画质、整理文件名，再按需打包成 ZIP。

## 你可以用它做什么

- **下载一批画廊**　把链接放进一个文本文件。下载当前画廊时，可在后台检查后续画廊的目录、图片和命名。结束后分别列出失败链接和待继续的任务。
- **检查并修复旧图库**　用 `--check-only --verify-level full` 离线检查空文件和解码错误，并按清单查找缺页。需要修复时重跑原链接，程序优先复用有效文件。
- **按自己的标准收藏**　例如优先原图，但接受同尺寸的站点转码版。可以保留收到的图片编码，按画廊 ID 和补零页码排序，让阅读器按文件名升序排列时保留原页序。

**例如，一本 300 页的画廊缺了第 18 页，第 76 页有文件却无法解码。** 如果其余 298 页都能确认页序并通过校验，普通补缺只需处理这两页。若第 76 页有可用的本地副本，就只需下载第 18 页。这个例子假设未开启额外画质升级，正常运行仍可能请求网页信息。

## 相比原版 xeHentai 2.023 的提升

| 使用场景 | 原版已有能力 | 本版的改进 |
|---|---|---|
| 确认一本是否完整 | 下载时检查接收长度，重跑时识别完成标记、ZIP 和非空编号文件 | `full` 按页解码，动画检查全部帧，有历史 SHA-256 时比对内容。报告区分整本和选定范围 |
| 换电脑、移动图库 | 按标题定位目录，可保存任务会话 | 每个画廊自带压缩清单，保存作品身份、页码、文件名和来源。保留清单并指定新根目录后，即使没有旧运行记录也能识别 |
| 选择图片版本 | 可请求原图 | 分别处理缩放图与同尺寸转码版，复用画质证据，支持只升级符合条件的已有页，并限制升级数量和流量 |
| 整理名称和重复页 | 可用页码或原名，支持复制重复页 | 可同时保留 ID、页码和原名，按映射恢复中断的改名。重复页各自保存为可打开的文件，复制到其他设备后仍可阅读 |
| 使用 NAS 和长标题 | 按作品标题建目录 | 支持标题、作者、分类等字段组合，按 SMB 字节预算优先保留标题。可并行校验、限制预读内存，并让多个画廊共享校验资源 |
| 网络中断或站点限流 | 重试请求、刷新图片地址、恢复任务 | 前后台协调等待，恢复后补救失败页。画质下载在服务器支持且文件身份匹配时可从已接收字节继续 |
| 查找失败原因 | 控制台和文件日志、下载速度 | 分画廊和阶段显示进度，区分补缺、修复与升级。按轮保存报告、失败和待处理列表，默认保留最近 10 轮 |

**哪些功能需要开启？** 内置默认使用 `full` 校验、保留接收格式、关闭已有图片升级和 ZIP。[公开模板](examples/config.example.py)还启用了并行校验、后台预检查和已有文件改名。已有个人配置会保留，用 `python xeH.py --show-config` 核对实际设置。更多示例见[使用指南](docs/features/SAFE_DOWNLOAD.zh.md)。

## 怎样选择入口

| 目的 | 操作 |
|---|---|
| 日常批量下载 | 准备好下方的个人文件后运行 [User/download.bat](User/download.bat) |
| 临时换目录、选页、调整画质 | 用 `python xeH.py` 加参数，查[全部命令行参数和内置值](docs/CLI.zh.md) |
| 验证已有图片、预览改名或清理 | 先用下方离线命令，指定包含各画廊的父目录 |
| 在浏览器中管理任务 | 使用内置的[本地管理页与 JSON-RPC](docs/features/RPC.md) |

[版本记录](CHANGELOG.md) · [改动记录与验证范围](CHANGE_RECORD.zh.md)

## Windows 快速开始

使用 Python 3.10 或更新版本。在项目根目录打开 PowerShell，首次运行以下命令。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\User\download.bat
```

第一次启动会创建缺少的个人文件。如果提示缺少登录信息或链接，先填写下表中的文件，再双击 [User/download.bat](User/download.bat)。已有文件会保留。

| 文件 | 用途 |
|---|---|
| `User/config.py` | 设置下载目录、画质、命名、校验和清理策略。参阅[公开示例](examples/config.example.py) |
| `User/urls.txt` | 每行一个画廊链接，空行和以 `#` 开头的行会被忽略 |
| `User/cookie.txt` | 单行 Cookie，仅保存在本机 |
| `User/naming_aliases.local.json` | 名称替换表。手动安装时把 [公开表](examples/naming_aliases.json) 复制到本行路径，或将 `paths.name_aliases_file` 设为 `None` |

## 命令行与配置

在项目根目录执行以下命令。Windows 用上面的虚拟环境时，把 `python` 换成 `.\.venv\Scripts\python.exe`。Linux 和 macOS 可用 `python3 -m venv .venv`，再执行 `. .venv/bin/activate` 和 `python -m pip install -r requirements.txt`。也可以执行 `python -m pip install .` 安装 `xeH` 命令，安装版建议用 `xeH --config "个人配置的路径" --show-config` 确认选中了预期配置。

```sh
python xeH.py --version
python xeH.py --help
python xeH.py --show-config
python xeH.py --config User/config.py --verify-mode parallel --verify-cores 4 --show-config
```

最后一条只显示临时覆盖后的配置，不下载。先核对 `paths.dir`、`paths.urls_file` 与 `paths.cookie_file`。显示内容可能包含私人路径。**内置默认值、公开模板和个人配置可能不同**，例如内置校验模式是串行，模板开启并行。详见[参数、合法取值和配置键对照表](docs/CLI.zh.md)。

- 指定配置的优先顺序为 `--config`、环境变量 `XEH_CONFIG_FILE`、`User/config.py`、旧根目录 `config.py`。省略的设置继承内置值，显式参数覆盖所选配置。配置文件会作为 Python 代码执行，只加载可信文件。
- 配置内相对路径以配置所在目录为基准，命令行 `-d` 相对当前工作目录。修改已有 `CONFIG` 中对应的字段即可。例如把 `paths` 组的 `dir` 设为 `r"D:\Comics"` 或 `r"\\server\share\Comics"`。使用 SMB 时先确认运行账户有权限读写和改名。
- 不用 BAT 时，可将 [config.example.py](examples/config.example.py) 复制到 `User/config.py`，按[用户目录说明](User/README.md)准备输入文件。不要覆盖已有个人文件。完整版脚本在每轮开始时读取设置，运行中修改留到下轮生效。

可在 `paths` 中指定 `finished_dir` 就地校验和升级已看完的画廊，指定 `pending_delete_dir` 按 ID 跳过待删除画廊。两个路径默认关闭，新画廊只写入 `dir`。详见[目录规则](User/README.md)。

## 下载、选页与画质

以下命令会访问网站。将 `GALLERY_URL` 换成自己的完整链接。命令行链接会和列表合并，**只想处理一个链接时加 `--no-urls-file`**。这个开关只忽略链接文件，仍使用已配置的 Cookie。

```sh
python xeH.py --no-urls-file "GALLERY_URL" --download-range "5-10,15" -a False
python xeH.py --urls-file User/urls.txt --cookie-file User/cookie.txt -d "./downloads"
python xeH.py --urls-file User/urls.txt --download-quality prefer-original --reencoded-image-policy accept-standard --existing-image-upgrade smart --quality-metadata-check True --image-format original
```

1. 首条选第 5 到 10 页和第 15 页，共 7 页。页码从 1 开始，包含首尾。未限制范围时处理全本。选定范围通过不能证明其余页完整。
2. 第二条批量运行。已有画廊会按清单和可靠的页码映射复用有效文件，缺页或损坏页才需要补取。正常模式仍可能查网页、补缺和执行已开启的升级。
3. 第三条优先原图，接受已识别的同尺寸转码版，并允许智能检查已有图片。来源不明时可能需要查询网页。已确认的原图不会为了节省空间自动换成较小版本。若要严格原图，请开启校验，使用 `--download-quality original-only`，并把两类图片策略都设为 `inherit` 或 `prefer-original`。上一条例子中的 `accept-standard` 与严格模式冲突。比较文件大小可用 `prefer-smaller` 或 `prefer-larger`，证据不足时无法可靠比较。

`--image-format original` 保留收到的编码，目录内可能同时有 JPEG、PNG 和 WebP。`--image-quality` 只影响实际转码生成的 JPEG，不改变原格式文件、PNG 或无损 WebP。希望按名称排序可用 `--image-name-mode id-index-original --image-index-width 6`，例如 `42_000002_photo.webp` 排在 `42_000010_cover.jpg` 前面。

`-a False` 只按文件夹查找，只有 ZIP 的作品可能重新下载。`-a True` 打包后可能移除源目录，启用校验时会先核对 ZIP 并保留含额外文件的目录。不要把 ZIP 开关当成保留双份备份的开关。

## 离线检查与整理

把 `./downloads` 换成自己的下载根目录。每次只选择一种离线操作。以下五条命令均无需访问网站。

```sh
python xeH.py -d "./downloads" --check-only --verify-level full
python xeH.py -d "./downloads" --preview-names --gallery-name "{title_enriched} {compact_meta}"
python xeH.py -d "./downloads" --preview-image-names --image-name-mode id-index-original --check-image-names True
python xeH.py -d "./downloads" --cleanup-existing --gallery-id 42 --dry-run
python xeH.py -d "./downloads" --compact-manifests --dry-run
```

- **完整性**　`full` 会读取和解码图片，可写检查报告与恢复进度。离线检查无法确认网站是否新增了页面。没有清单时只能检查找到的图片。若这些文件均有效，结果仍为 `unmapped`，无法确认是否缺页，退出码为 1。查看本轮 `check_report.html` 或 `check_report.json`，需要补图时重新运行原链接。
- **重命名**　两个预览都不改名。实际迁移图片时，将第三条的 `--preview-image-names` 换成 `--rename-existing --rename-existing-images True`。依据清单确定页序，不能把目录排序当作页码。目录名迁移走正常任务流程。
- **清理**　42 是示例画廊 ID。先检查预览，确认后去掉 `--dry-run` 才执行。省略 ID 会扩大到整个根目录。`complete` 可在整本通过并满足保护条件后删除受管历史暂存。若需保留旧文件，请先备份并核对[清理与备份策略](docs/configuration/UNIFIED_CONFIG.zh.md)。清理或精简预览没有匹配记录时，退出码为 1。
- **清单**　精简只处理元数据，正常启动默认也会自动精简。迁移图库时把 `.xeh-manifest.json.xz` 或旧清单、图片及未完成的恢复文件一并保留。

## 运行模式与代理

- `python xeH.py -i --no-urls-file` 逐步输入链接和下载选项。多个链接用英文逗号分隔。指定链接的普通任务会在队列结束后退出。没有输入链接时程序可继续等待任务，例如通过 RPC 添加。需要退出时按 Ctrl+C。
- `--daemon` 仅用于 POSIX 后台运行，会忽略交互输入。`-d` 指定目录。后台预检查是另一项功能，按[多链接说明](docs/features/BACKGROUND_PRECHECK.zh.md)设置。完整版默认一轮共用进程，`launcher.batch_reuse=False` 可切回逐链接进程。
- 临时代理可用 `-p http://127.0.0.1:8080` 或 `-p socks5h://127.0.0.1:1080`，需有对应服务。可重复指定，替换配置中的列表。`socks5h` 让代理解析域名，`socks5` 在本机解析。保留旧 Glype 兼容接口，使用前确认服务可信。
- 默认代理网页和图片。若只代理网页，在 `network` 组把 `proxy_image` 和 `proxy_image_only` 都设为 `False`。仅代理图片可用 `--proxy-image-only`，该模式优先。配置代理时不要公开包含凭据的地址。
- 启动自带管理页可执行 `python xeH.py --no-urls-file --rpc-interface 127.0.0.1 --rpc-port 8010`。访问 `http://127.0.0.1:8010/ui/`。建议先设置独立的 RPC 密钥，详见[调用示例](docs/features/RPC.md)。

## 中断、限额与排查

按一次 Ctrl+C，等待保存和退出，再用原来的链接、目录和设置重新启动。画质下载在强 ETag、文件身份和断点匹配时可以从已收字节继续。如果服务器不支持续传或来源变化，可能重新获取该页。不要手动清空 `.partials`、`.originals` 或改名事务记录。

| 现象 | 查看与处理 |
|---|---|
| 站点等待倒计时 | 前后台暂停网络请求，允许时本地校验继续。到期先验证恢复请求。登录或人机验证提示需自行处理。 |
| 配额不足、画质待确认 | 查看画质报告，区分账号配额与本轮升级数量、MiB、查询次数三种预算。`unlimited` 只取消相应的本地预算。 |
| 任务失败或未完成 | 查看 `runtime/runs/` 最新一轮的 `run.json`、`foreground.log` 和 `background_precheck.log`。失败链接见 `failed_urls.txt`，未完成或待核对链接见 `pending_urls.txt`。可用 `--urls-file` 指向选定列表重跑，先将需要长期保留的列表复制到个人目录。 |
| 网络故障反复出现 | 对照 `network_summary.json` 与 `diagnostic.log`。用 `python xeH.py --replay-log "日志路径"` 离线回放警告与错误。 |
| 程序没有自动更新 | 默认 `off`，`check` 仅提示。只有独立源码包支持自动加载校验通过的更新。Git 检出及安装版按[发布说明](docs/RELEASE.zh.md)更新。 |

下载任务的 CLI 退出码通常为 0 完成、1 任务失败、2 参数错误、3 全局暂停结束本轮、130 用户取消。完成也可能有画质警告。BAT 以本轮汇总和退出状态为准。默认保留最近 10 个已结束轮次，分享报告前先删除私人信息。

## 功能与维护

- [用户目录](User/README.md) · [使用指南](docs/features/SAFE_DOWNLOAD.zh.md) · [统一配置与画质](docs/configuration/UNIFIED_CONFIG.zh.md)
- [文件命名](docs/features/IMAGE_NAMING.zh.md) · [画廊清单](docs/features/MANIFEST_FORMAT.zh.md) · [后台预检查](docs/features/BACKGROUND_PRECHECK.zh.md)
- [动画校验](docs/features/ANIMATION_VERIFICATION.zh.md) · [性能与内存](docs/performance/PERFORMANCE_OPTIMIZATION.zh.md) · [本地管理页面和 RPC](docs/features/RPC.md)
- [隐私说明](docs/configuration/PRIVACY.zh.md) · [测试验收](docs/testing/TESTING_ACCEPTANCE.zh.md) · [发布与更新](docs/RELEASE.zh.md) · [改动记录](CHANGE_RECORD.zh.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
