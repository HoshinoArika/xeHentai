# 增强版使用说明

## 按需求选择功能

原版 xeHentai 2.023 已支持多链接下载、指定页码、请求原图、使用代理、恢复任务、交互操作、RPC 和 ZIP。这个版本把下载后的检查与维护接回同一个流程。对比见[首页功能表](../../README.chs.md#相比原版-xehentai-2023-的提升)，实现与验证范围见[改动记录](../../CHANGE_RECORD.zh.md)。

| 如果你想…… | 从这里开始 | 需要注意 |
|---|---|---|
| 确定每一页能否打开 | 运行 `--check-only --verify-level full`，看本轮 `check_report.html` | 可发现空文件和解码异常，[动画会逐帧检查](ANIMATION_VERIFICATION.zh.md)。缺页判断需要清单，未映射目录即使图片有效也会报告 `unmapped`。无历史哈希时，能解码不代表和网站上的文件完全相同 |
| 少用流量补齐旧画廊 | 指向原下载根目录，重新运行同一批链接 | 先找可靠的页码映射和本地修复来源。只想补缺时保持 `existing_image_upgrade='off'`。网页查询仍可能产生流量 |
| 保留原图，或接受同尺寸转码版 | 分别设置[图片来源策略](../configuration/UNIFIED_CONFIG.zh.md#图片来源质量和已有图片升级)与本地保存格式 | 来源决定从网站选哪个文件，`image_format='original'` 决定收到文件后不再转码。离线完整性检查不会自动判定网站是否存在更好的版本 |
| 让不同设备按相同页序阅读 | 选 `id-index-original`，先用 `--preview-image-names` [预览已有文件名](IMAGE_NAMING.zh.md) | 依画廊页码补零，不依赖下载先后。阅读器应按名称升序排列。页序有歧义时先看报告 |
| 把已有收藏迁到 NAS | 连同每本的[画廊清单](MANIFEST_FORMAT.zh.md)一起复制，再将下载目录指向新位置 | 原清单中的作品身份与页码映射可以随书迁移。若只剩 ZIP，要启用打包模式才会检查压缩包 |
| 批量处理很多链接 | 保持批次共用进程，开启[后台预检查](BACKGROUND_PRECHECK.zh.md)，按机器设置[并行校验与 RAM 预读](../performance/PERFORMANCE_OPTIMIZATION.zh.md) | 后台可提前做只读检查，写入由前台完成。速度也受磁盘、SMB 带宽和图片解码开销影响 |
| 区分下载完成和画质待确认 | 看本轮的 `failed_urls.txt`、`pending_urls.txt` 和逐页报告 | 图片齐全时仍可能有画质待查。配额与站点等待会影响后续网络任务，先核对原因再重跑 |

[完整命令行参数](../CLI.zh.md) · [本地管理与 RPC](RPC.md) · [发布与更新](../RELEASE.zh.md)

## 首次启动

需要 Python 3.10+。Windows 在本仓库源码目录执行：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\User\download.bat
```

不使用 BAT 时，先按[手动安装说明](../../User/README.md)准备配置、别名表和输入文件。

填写 `User/config.py` 的下载位置、`urls_file` 和 `cookie_file`；`urls.txt` 每行一个自己的画廊 URL，空行和 `#` 注释忽略，`cookie.txt` 放自己的 Cookie 字符串。仓库不提供可用凭据或真实画廊清单。已有配置不要用模板覆盖。

运行完整版 `User/download.bat`。它优先项目 `.venv`，否则查找 `py`。命令行继续使用 `xeH.py` 或安装后的 `xeH`；简化脚本只是同入口的参考。下文 `py` 命令应使用已安装依赖的解释器；使用上述 venv 时可替换为 `.\.venv\Scripts\python.exe`。

## 配置在哪里改

日常改 `User/config.py`，不改完整版 BAT 的桥接变量。`xeHentai/config.py` 是项目默认值，`examples/config.example.py` 是公开模板，两者有意不同：

| 项目 | 项目默认 | 公开模板 |
|---|---|---|
| 下载目录 | 当前目录 | `temp_downloads` |
| 目录规则 | `{title}`，沿用原版 | `{title_enriched} {compact_meta}` |
| 长度截断 | 关闭 | 开启，保留 ID，通用限制 240，SMB 单级目录 210 字节 |
| 图片规则 | 未指定新模式，沿用旧 `-r` 行为 | `id-index-original`，最少 6 位页码 |
| 已有名称检查 / 允许迁移 | False / True | True / True |
| 编码 / ZIP | original / False | original / False |
| 校验模式 / 等级 | serial / full | parallel / full |
| 核心 / 读取线程 | 自动策略 | 核心自动，读取线程 8 |
| RAM 预读取预算 | 512 MiB | 512 MiB |
| 后台预检查 | 关闭 | 开启，窗口 3 |
| 成功后副本清理 | 开启，converted-only | 开启，converted-only |
| 近期轮次保留 | 10 | 10 |
| 自动更新 | off | off |

省略的配置继承项目默认；本次显式 CLI 参数覆盖用户配置。`--config` 指定文件优先于环境变量 `XEH_CONFIG_FILE`，否则优先读取 `User/config.py`，缺失时兼容旧根目录配置。相对路径以配置文件所在目录为基准。详细分组和别名见 [统一配置](../configuration/UNIFIED_CONFIG.zh.md)。

```powershell
py xeH.py --show-config
py xeH.py --config User/config.py --show-config
```

这两个命令显示有效设置与来源，并隐藏凭据，不下载、不读取 Cookie/URL 内容、不创建运行目录；输出仍可能包含自己的文件路径，不要直接公开整份输出。

## 正常下载如何避免重复图片

1. 读取必要画廊元数据，按 Manifest/GID 找到已有目录；旧标题或已改了一半的文件名不直接视为全新作品。
2. 优先恢复未完成事务，识别可靠页码映射，再按当前强度验证已有图片。
3. 有本地修复来源时先修复；已有名称符合则复用，不符合且开关允许则改名。
4. 普通补缺只下载已确认缺失或损坏且无法本地修复的选定页。若另行启用画质升级，符合升级条件的已有页也可能重新下载。无法确定的身份、页序或冲突会报告，不用整本重新下载来代替判断。

Manifest 长期保留在每个画廊目录。没有下载器运行历史时仍可识别；丢失 Manifest 时可靠页码前缀/旧数字编号可辅助重建，任意原名则可能需要额外 HTML 建立唯一映射。full 仍要读取本地图片，因此大图和慢 SMB 会耗时；完整文件不需要重新联网下载一遍来比较。

## 文件名、格式与长度

公开模板按 `作品ID_页码_原文件名` 命名，例如虚构的 `9000001_000010_source.webp`。同画廊页码宽度统一，名称排序按页序排列。

- `image_naming.image_name_mode`：新图及迁移目标规则；`image_index_width`：页码最少位数。
- `check_image_names=False`：不额外检查已有名称；True 且 `rename_existing_images=False`：只检查报告；两者 True：检查并迁移。
- 不符合名字不等同于图片损坏，不会仅因名称不同重下。未完成事务始终优先恢复。
- `images.image_format='original'` 保留收到的编码，所以 JPG/WEBP/PNG 混合正常；统一转换可选 jpg/png/webp。动画转换有独立保护，不能静默丢帧。
- `archive.make_archive=False` 不打包；它与图片来源选择、转换编码、文件名是独立设置。

自定义目录以原标题为主，缺少字段才补齐；分类/已知语言/ID/页数优先保留，多作者和 parody 受剩余空间约束，完整内容留在 Manifest。示例将 SMB 单级目录限制为 210 个 UTF-8 字节。介质和完整路径可能进一步限制名称。详见 [命名和恢复](IMAGE_NAMING.zh.md)。

## 校验资源与后台检查

在 `verification` 分组设置 `verify_mode`、`verify_cores`、`verify_cpu_list`、`verify_io_threads` 和 `verify_prefetch_mib`。RAM 预算为压缩图片输入，不包含总进程内存，不预写本地硬盘；例如需要更大预算可自行设为 2048 MiB。核心数须在当前进程可用范围内，更多核心不保证 SMB 更快。

```powershell
py xeH.py --check-only -d temp_downloads --verify-mode serial --verify-cores 1 --verify-level full
py xeH.py --check-only -d temp_downloads --verify-mode parallel --verify-cores 4 --verify-level full
```

后台开关为 `background_precheck.background_precheck_enabled`，窗口为 `background_precheck_lookahead`。当前画廊下载时准备后续元数据、本地图片校验及命名计划；找不到目录时跳过图片检查。收到明确失效结果后停止新后台检查，已经开始的本地检查可由前台接管。失效画廊可按 unavailable_gallery_local_policy 做本地核验及受限清理，线上状态仍标为失败。后台不执行改名、修复或下载，正式收尾由前台完成。资源共享、前台优先，细节见 [后台预检查](BACKGROUND_PRECHECK.zh.md)。

Ctrl+C 后重跑原命令恢复。已完成文件可复用，取消检查点不等于永久免检；正常 full 完成后下一次 full 仍重新检查。恢复边界见 [取消说明](../testing/CANCELLATION_REVIEW.zh.md)。

## SMB、日志与暂存文件

下载目录支持 UNC 或已连接映射盘，示意为 `\\server\share\downloads`，使用当前 Windows 身份权限。自己的实际地址只写本机配置。

长期信息在画廊 Manifest；短期日志/报告在程序 `runtime/runs/`。`logging.log_keep_recent_runs` 默认保留最近 10 个已结束轮次，活跃轮次额外保留；一次完整 BAT 的所有 URL 算一轮。前后台日志分开，终端保留作品标题、阶段与失败链接汇总；需要明细可设 `logging.log_console_details=True`。

`.partials` 是接收暂存，`.originals` 可能是转换原图备份，不能直接全部删除。默认启用 [complete 整本清理](../configuration/UNIFIED_CONFIG.zh.md#整本通过后自动清理历史文件)。当整本通过 full 且画质达标时，无引用的程序命名旧副本也会被移除，包括已无对应页面的文件。请勿在这两个专用目录中按程序命名规则存放私人文件。不要手删未完成的 `.xeh-name-migration.json` 或 `.xeh-original-commit.json`。

## 网络重试和恢复

普通网页和登录请求使用 network.request_retries，图片工作线程与画质传输使用 network.worker_request_retries，后台元数据使用 background_precheck.background_request_retries。默认分别为 10、3、1，数字包含首次尝试。地址刷新、整本结束补救和批次结束补救各有独立条件。终端记录的刷新次数不能直接当作传输次数。

- 主站请求走系统或所选代理解析。删除固定 IP 后不再维护静态地址表。主站适配器不再额外自动重试一次。短时断网时后台网页读取可能更早失败，画质流程此前已禁用该层重试。提高并发不会恢复失效的代理。
- 使用一个代理时，连续发生计入代理故障的错误可能使代理暂时停用。此时普通任务可能提前停止。确认代理恢复后重跑原链接。不要把代理不可用当成网站明确的封禁。
- 在运行记录中先区分失败发生在读取画廊、查询图片页还是接收图片。站点倒计时、配额、登录验证和连接错误各自处理。没有读到有效图片时，HTTP 200 本身不能算成功。
- 画质下载确认传输中断后会尽量保留可信断点。续传时校验强 ETag、范围、长度和已收文件摘要。若地址过期可按配置刷新地址，文件身份改变时不能将两个版本拼在一起。

## 验证与公开

回归使用隔离配置和合成图片，拦截外部 HTTP。真实 SMB、终端、安装包和不同系统分别验收。各轮测试环境、范围与未测边界见 [改动记录](../../CHANGE_RECORD.zh.md) 和 [验收要求](../testing/TESTING_ACCEPTANCE.zh.md)。

本机 `config.py`、Cookie、URL、私有别名、下载内容和运行资料均被忽略。不要公开运行目录或仓库外回滚备份。见 [隐私说明](../configuration/PRIVACY.zh.md)。


## 精简压缩的作品清单

新写入使用`.xeh-manifest.json.xz`，旧JSON兼容读取并在安全保存时迁移。永久记录只保留作品资料、图片映射和必要来源，不积累校验指纹、命名预算或清理统计。`py xeH.py --compact-manifests -d temp_downloads --dry-run`可预览纯元数据整理，去掉`--dry-run`才实施；它不读图片，不等同于full。字段、配置、恢复规则和独立建库读取见 [详细说明](MANIFEST_FORMAT.zh.md)。

正常启动时默认自动检查并精简已有Manifest，不需要额外步骤。`config.py` 的 `manifest.manifest_auto_compact=True` 控制该行为；已精简的不重写，未完成事务延期，检查只读元数据，不重复读取图片或访问网站。具体恢复约定见 [Manifest格式说明](MANIFEST_FORMAT.zh.md)。
