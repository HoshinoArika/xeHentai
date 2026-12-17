# xeHentai

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

批量下载画廊，校验本地图片并在中断后继续。支持本地磁盘和 SMB 目录，可按页选择图片来源、补全缺页、整理文件名和生成 ZIP。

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
| `User/naming_aliases.local.json` | 可选的名称替换表 |

## 命令行

在装有依赖的 Python 环境中执行。Windows 使用上面的虚拟环境时，可把 `python` 换成 `.\.venv\Scripts\python.exe`。

```sh
python -m pip install -r requirements.txt
python xeH.py --help
python xeH.py --version
python xeH.py --show-config
```

- `python xeH.py --urls-file User/urls.txt` 读取链接列表。显式传入的链接会和列表合并，只处理命令行链接时加 `--no-urls-file`。
- `--download-range 5-10,15` 选择第 5 至 10 页和第 15 页。省略则处理全部页面。
- `--check-only --verify-level full` 在配置的下载目录进行离线完整性校验。`--preview-names` 和 `--preview-image-names` 分别预览画廊和图片名称。每次选择一种操作。
- `-i` 进入交互模式。代理可在配置的 network 组设置，或用 `-p` 重复指定。用 `python -m pip install .` 安装后也可通过 `xeH` 启动。

## 继续任务与排查问题

正常启动会识别本地清单，按配置复用已验证页面。中断后保留画廊目录和恢复记录，重新运行同一批链接。遇到网站等待提示，前后台暂停请求，倒计时结束后先验证一次请求。若出现登录或验证提示，请先处理账号状态。

每轮日志保存在配置的运行目录，默认保留最近 10 轮。先看 `run.json` 和 `foreground.log`。明确失败的链接在 `failed_urls.txt`，尚待继续或确认画质的链接在 `pending_urls.txt`。提交问题前请移除 Cookie、画廊链接、代理和私人路径。

## 功能与维护

- [用户目录](User/README.md) · [使用指南](docs/features/SAFE_DOWNLOAD.zh.md) · [统一配置与画质](docs/configuration/UNIFIED_CONFIG.zh.md)
- [文件命名](docs/features/IMAGE_NAMING.zh.md) · [画廊清单](docs/features/MANIFEST_FORMAT.zh.md) · [后台预检查](docs/features/BACKGROUND_PRECHECK.zh.md)
- [动画校验](docs/features/ANIMATION_VERIFICATION.zh.md) · [性能与内存](docs/performance/PERFORMANCE_OPTIMIZATION.zh.md) · [本地管理页面和 RPC](docs/features/RPC.md)
- [隐私说明](docs/configuration/PRIVACY.zh.md) · [测试验收](docs/testing/TESTING_ACCEPTANCE.zh.md) · [发布与更新](docs/RELEASE.zh.md) · [改动记录](CHANGE_RECORD.zh.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
