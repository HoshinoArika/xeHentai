# 统一配置、近期运行记录与画廊清理

日常仍运行完整版 `User/download.bat`。配置集中在 `User/config.py`，公开模板按功能分组并有中文注释；`examples/config.example.py` 是可提交、不含凭据的示例，`xeHentai/config.py` 是项目默认值的唯一来源。完整版的解释器/源码自检、Cookie字段检查、逐链接或批量模式、终端颜色、画廊分隔、失败汇总、诊断回放和暂停结束流程仍在。简版仅作调用同一配置的参考，不再维护另一套默认值。

## 用户目录

完整启动脚本在 `User/download.bat`。首次运行会在同一目录初始化个人配置、网址、Cookie 和别名；已有文件不会被覆盖。旧根目录有配置时优先沿用旧配置，直到建立 `User/config.py`。两份配置同时存在时会提示并使用新配置。显式参数仍优先。自定义输入路径由用户管理，不会在任意外部目录自动生成凭据。

普通相对路径和 `{config_dir}` 都以当前配置文件所在目录为基准。使用 `{program_dir}/runtime` 保留程序根目录的运行记录，使用 `{program_dir}/temp_downloads` 选择项目内的临时下载目录。SMB 绝对路径可直接沿用。手动跨目录迁移配置时先核对每个相对路径。

## 配置优先级和分类

优先级为：项目默认值 → 指定的用户配置 → 本次显式命令参数。`--config` 优先于 `XEH_CONFIG_FILE`，省略时优先查找 `User/config.py`，缺失时回退到旧根目录配置。一个完整 BAT 批次使用启动时的配置快照，旧逐 URL 子进程不会中途读到编辑后的另一套设置；下次启动生效。快照在本轮结束后删除，长期保留的有效配置记录已脱敏。

| 配置分组 | 主要内容 |
|---|---|
| paths | 下载目录、运行记录目录、URL/Cookie/标签别名文件；配置文件中的相对路径以它所在目录为基准，支持 Windows UNC |
| download / network | 下载与扫描线程、范围、超时、请求重试、代理 |
| gallery_naming / name_limits | 原版 `{title}` 默认命名；自定义模板、字段补缺、ID、长度限制 |
| image_naming | 图片命名模式、页码补零、检查已有文件名、允许自动迁移 |
| manifest | 精简XZ压缩等级、单份元数据解压上限；旧JSON兼容读取 |
| images / archive | 原编码或转换、质量、可选 ZIP |
| verification | full/hash/quick、串行/并行、逻辑核心、读取线程、RAM预算、进度/检查点间隔、自动资源上限 |
| background_precheck | 后台预检查开关、窗口、独立日志、元数据有效期与网络预算 |
| quality | 图片来源、智能升级、查询与流量限制 |
| logging | 终端详细度、历史回放、最近保留轮数 |
| cleanup | 成功后清理、原图保留策略、旧版副本核查、日志示例数、校验缓存 |
| launcher / advanced | 原逐 URL 后备模式、顺序处理、自动更新、原会话/RPC等兼容功能 |

原平铺配置键仍受支持，新分组也支持说明中的短别名；未知键和错误布尔/数值会报错，避免拼错后悄悄使用默认值。命令行 `--proxy` 替换配置中的代理列表；`--no-urls-file` 可在逐 URL 调用时排除配置的 URL 文件，防止重复提交整批链接。

```powershell
py .\xeH.py --show-config
py .\xeH.py --config .\User\config.py --show-config
py .\xeH.py --check-only --verify-mode parallel --verify-cores 8
```

`--show-config` 显示分组有效值及来源，隐藏 Cookie、账号/密钥及代理认证；不会读取 Cookie/URL 内容、访问网络或创建下载/运行目录。帮助、版本和历史回放不受损坏的下载配置阻塞，也不计入运行轮数。旧参数、原 API 和原 `-r` 命名兼容保留。

## 公开模板与项目默认

`examples/config.example.py` 供首次启动初始化；已有 `config.py` 不被模板覆盖。模板启用原标题补缺/紧凑后缀、通用单名 240 字节、SMB 目录 210 字节、完整路径 240 个 UTF-16 编码单元、ID保留、6位图片前缀、已有名称检查及迁移、full并行、后台窗口3和成功清理，保存原编码且不打包。它使用临时下载目录及虚构别名，核心数自动、读取线程8、预读取预算512 MiB，不包含使用者的机器或图库信息。

项目默认仍为原标题 `{title}`、已有名称检查关闭、串行full、后台预检查关闭，成功清理开启。两套设置区别详见 [使用说明](../features/SAFE_DOWNLOAD.zh.md)。需要更大 RAM 输入预算可自行设 `verification.verify_prefetch_mib=2048`，无需在BAT里补参数。

预算按需使用，约束压缩图片输入 RAM，不是磁盘缓存，也不包含解码后像素、进程池或系统缓存。转换/接收阶段原有暂存文件是另一用途。自己的 UNC、核心数和凭据只写本机配置。

## 图片来源质量和已有图片升级

保持使用原入口。 `User/config.py` 的 `quality` 分组控制网站源文件选择。`images.image_format='original'` 保留接收文件的实际编码。选择 JPG 等输出格式会按原有规则转换，不能提升原始画质。要保留多帧源文件请使用原编码。

| 配置项 | 项目默认 | 作用 |
|---|---|---|
| download_quality | standard | 普通浏览图。prefer-original 优先原图，original-only 要求确认原图来源，prefer-smaller / prefer-larger 按体积偏好选择 |
| existing_image_upgrade | off | 已有有效页只复用。smart 按证据升级，force 主动尝试未确认的原图 |
| quality_metadata_check | False | 允许为已有图片查询图片页 HTML |
| quality_metadata_threads | 1 | 前后台画质网页请求的共享并发上限，同时受图片下载并发限制 |
| quality_recheck_days | 30 | 暂未确认的静态判断复查周期，0 表示每轮允许复查 |
| background_quality_check | False | 在后台预检查已开启时，提前取得后续已有画廊的图片页信息 |
| allow_preview_fallback | True | 允许非严格模式的缺失或损坏页回退普通版本 |
| original_quota_policy | pause-upgrade | 配额不足时暂停已有页升级。stop 还会停止后续画质请求 |
| keep_previous_image | False | 成功后清理被替换版本。True 将旧文件留在画廊的 .previous 下 |
| max_upgrade_images_per_run | 100 | 每轮网络升级尝试页数上限，失败尝试也占用名额 |
| max_upgrade_mib_per_run | 2048 | 每轮升级请求的图片正文预算，单位 MiB |
| max_quality_checks_per_run | 300 | 每轮已有页详情查询上限，不含画廊索引 |
| continue_quality_check_after_budget | False | 耗尽升级预算后是否继续查询 |
| quality_check_lookahead | 16 | 后台提前探测和临近预算边界的额外候选页数 |

已下载画廊推荐先设置 `download_quality='prefer-original'`、`existing_image_upgrade='smart'`、`quality_metadata_check=True`。若只想先检查已有页，将升级页数设为 0。预算仅约束已有有效图片的网络升级，缺页与损坏页仍按下载要求处理。两项上限以先到者为准。配置中可填 None 表示不限。预算按响应声明长度预留，失败重试也可能占用，未知长度不升级。网页、重定向、协议开销和站点自身配额另计。批处理和旧逐链接模式在一轮内共用计数。

直接运行 `xeH.py` 可用 `--download-quality prefer-original --existing-image-upgrade smart --quality-metadata-check true`。预算、版本偏好和限速参数使用对应的连字符选项。离线证据路径在配置文件中指定。旧的 `-o`、`--download-ori` 和 `download.download_ori=True` 兼容映射到优先模式，同一层级矛盾的设置会报错。请保留 `verify_images=True` 和 `verify_level='full'`，严格模式要求启用校验。关闭校验会走旧版兼容下载逻辑，不能执行智能升级。

### 按网站实际提供的版本选择

`quality.resampled_image_policy` 控制缩放版，`quality.reencoded_image_policy` 控制同尺寸转码版。两项默认 `inherit`，跟随 `download_quality`。不设长边、宽度或像素目标。程序只比较页面实际列出的版本，不为比较大小下载两份图片。

| 选项 | 已有有效图片 | 缺页 |
|---|---|---|
| inherit | 按全局偏好决定是否升级 | 使用全局偏好 |
| prefer-original | 有可靠差异时申请原图 | 优先原图 |
| accept-standard | 允许保留展示版 | 取展示版 |
| prefer-smaller / prefer-larger | 原图符合体积偏好时才考虑升级 | 按可比较的大小选择 |
| keep-existing | 保留已有文件 | 使用全局偏好 |

例如，接受同尺寸压缩、只升级被缩放的页，可设置全局 `prefer-original` 并把 `reencoded_image_policy` 设为 `accept-standard`。CLI 对应 `--reencoded-image-policy accept-standard`。若对两类都希望原始文件，两项保持 `inherit` 就够了。严格原图只接受继承或优先原图。

更大的文件未必更清晰，原图也可能更小。大小不可区分时保留有效文件，缺页按允许的回退策略处理。已有可靠原图不会因改用较小版本而降级。尺寸只用于识别版本、验证响应与防降级。新旧原图地址需匹配站点、画廊和页码。只有同尺寸、扩展名或近似大小不能证明确需替换，还要核对本地与网页展示图的内容身份。

### 查询、复用及网站等待

- 三项预算分别控制升级尝试页数、升级响应体积和历史页详情探测次数。每一项都可写 Python 的 `None`，命令行可传 `none` 或 `unlimited`。只想探测时将任意升级上限设为 0，查询上限用正数或 None。查询上限为 0 时不为已有页额外获取详情。缺页和损坏修复不计入升级预算。
- 画质信息直接保存在每个画廊的压缩 Manifest 中。移动画廊时需一起保留它。已有信息足以判断版本偏好时，可直接在本地判断，文件仍按所选级别校验。实际升级需要查询有效的临时下载地址。没有可靠来源信息的页保持未确认，不能仅凭文件名推断画质。
- 已确认的原图证据继续使用。过时解析器留下的未知结果不沿用复查期限。更改图片偏好后可按本地证据重新判断。临时地址过期会按页刷新一次，不重复扣升级页数。
- `request_control` 默认开启 `request_rate_limit_enabled` 和 `share_request_rate_limit`。前后台受控请求的基础启动间隔 `quality_request_interval` 默认 1.5 秒。图片接收仍可并行。元数据和图片各自的间隔只会延长相应请求之后的等待。关闭主动间隔也会遵守网站明确的等待要求。
- 临时限制由 `auto_resume_after_site_limit` 控制。默认遵守 Retry-After 或网页等待时长，另加 `site_limit_extra_wait_seconds=30` 秒。没有时长时从 `site_limit_default_wait_seconds=600` 秒开始退避。默认 `site_limit_max_resume_attempts=3`，0 表示停止自动探测。等待时可取消。启用运行目录时在 `site-wait.json` 记录下一次可尝试时间。到期先允许一个请求探测。网站配额、登录和人工验证需另行处理。

### 怎样判断画质

- 基于绑定画廊和页码的站点原图端点、实际响应和可用的尺寸、长度及内容标识，或者标明原始版本且完整哈希匹配的文件确认来源。这里的原图指站点提供的源文件。不能据此断言作者上传前从未压缩。
- 历史 `download_ori` 只说明请求意图。旧记录没有充分证据时为未确认。文件后缀、1280 像素宽、近似 MB 大小、尺寸相同、没有原图按钮均不能单独证明原图。smart 保留证据不足的旧文件，force 也拒绝降低已有尺寸或帧数。
- 页面探测只取必要网页，不通过下载整张原图来比对。确认过的原图仍执行本地完整性检查。缺页优先处理，分批探测和接收。只有完整原图哈希可支持跨页复用，重复页仍是独立可读文件。
- 同一画廊在 .partials 暂存，验证并记录替换事务后移动文件，写入压缩 Manifest 后清理。取消后继续运行原入口即可恢复。不要手动删除未完成事务、原图备份或暂存文件。
- 质量记录沿用精简 Manifest，使用短字段保留必要证据。每次尝试和失败细节只进入近期报告。可读性和画质分别统计，普通图回退或升级未解决显示为警告，严格模式未满足或缺页会产生失败。具体页码和原因见本轮 check_report.json、outcome_summary.json 及日志。
- 整轮升级预算会在下一次启动批次时重置。首次启用可能产生较多网页请求。若不希望主动探测已有页面，关闭 quality_metadata_check 或使用 off。

## 实时下载状态和速度

在 `config.py` 已有的 `logging` 分组内设置 `'live_download_status': True,`（默认开启）。设为 `False` 可恢复逐行输出。直接运行 xeH.py 时，可用 `--live-download-status false` 临时关闭。完整版 User/download.bat 直接读取同一配置。

在允许 INFO 输出、宽度至少 40 列的交互终端中，下载状态约每 0.5 秒原地刷新。普通日志、警告和错误会先让状态行腾出位置。非交互输出与日志文件仍约每 5 秒记录一次快照。校验、预检查和改名沿用各自的进度提示。

- 近 5 秒接收速度汇总当前画廊各下载线程收到的图片数据块。启动不足 5 秒时使用实际时长。平均速度从本画廊下载监控启动时开始计算，包含扫描、等待和重试时间。
- 计入重试时实际收到的图片数据，不含本地校验、缓存复用、协议开销或其他程序流量。连续 5 秒没有收到数据块时，近期速度归零。未收数据的时长不能单独证明任务卡死。
- 进度沿用任务已处理页数，可能包含本地复用和范围外跳过的页。待取数量只统计队列里的项目，已经被线程取走的请求仍可能在处理。最终完整性请看校验报告。

## 最近10轮存在哪里

数量改 `config.py` 的 `logging.log_keep_recent_runs`；路径改 `paths.runtime_dir`，当前为程序目录下的 `runtime`。

```text
runtime/runs/run-时间-随机ID/
  run.json                    本轮类型、状态、开始/结束与退出码
  configuration.json          已脱敏的有效配置及来源
  launcher.log                完整BAT日志
  foreground.log              前台完整原生日志
  background_precheck.log      后台细节，保持独立
  batch_result.json            批量模式汇总
  check_report.json/html      本轮检查结果
  check_timing.json           离线检查计时（按操作生成）
  failed_urls.txt              失败链接
  pending_urls.txt             待继续和需要复核的链接
  network_summary.json         本轮网络统计
  diagnostic.log               异常诊断（按需生成）
  legacy/                     已知旧运行日志/根目录报告的迁移副本
  work/                       运行中的短期快照与接收暂存；结束后清理
```

文件按操作生成，不保证每轮都有全部文件。一次完整 BAT 中的全部链接算一轮，旧逐 URL 模式的所有子进程也归在同一轮。成功、失败、取消的已结束轮次按结束时间保留最近10轮，仍活跃的轮次额外保留；不是10个文件，也不是10个链接。进程锁与进程创建时间共同保护活跃记录，意外退出的轮次后续识别为 aborted。只清理有本程序标记的轮次，拒绝跟随软链接/联接；权限或占用失败保留并记录警告、后续重试。

已知旧 `download_script.log`、`current_run.log`、`eh.log` 等与下载根目录的检查报告，会移动到当前轮的 `legacy`，参与相同保留规则；不会扫描删除所有 `.log`/`.json`，不会动 Cookie、配置、URL、别名或自定义审计文档。旧根目录校验缓存中的未完成检查点先迁到相应画廊，再将旧缓存归入近期历史。旧 `h.json` 可能含账户/会话状态，不猜测删除。新运行的普通会话文件跟随本轮保留；显式开启旧 `save_tasks` 功能时保留兼容的运行会话，不能把它当画廊元数据索引。

显式配置的外部日志路径仍受尊重，不强制搬迁；若希望全部自动轮换，保留默认日志路径。`runtime_enabled=False` 为直接 CLI 的旧布局兼容选项；完整版 BAT 始终按批次组织记录。

## 什么保留在画廊，什么可以清理

每个画廊的 `.xeh-manifest.json.xz` 长期保留作品ID、URL、标题/标签/分类、页码映射、完整源名、成品/原图哈希、必要转换/来源信息；运行校验摘要不长期混入。单独移动画廊后可从其自身恢复，程序没有建立必须长期保留的作品数据库。

- `.partials`：下载接收暂存。成品通过 full、页码明确、暂存哈希符合来源记录后清理。活动断点与未完成的事务保留。整本通过时还按下文的 `complete` 规则处理遗留文件。
- `.originals`：原图备份，可能有恢复转换的价值，不能一律当垃圾。`converted-only` 仅保留与成品不同的原图；原编码保存且字节完全相同的副本可删除，Manifest 的原图引用先原子改为有效成品。`always` 保留原图副本；`never` 明确放弃原图，和转换后校验原图的要求冲突时会拒绝配置。
- 删除相同字节的原图备份后，仍可验证成品，但没有第二份独立文件用于修复介质损坏；这符合去除重复副本的目标。
- `.convert-*`：转换暂存。正常上下文自动退出清理；崩溃残留仅在具有本程序库存标记、对应页通过 full、没有未知/链接条目时清理。旧版无归属标记的目录只报告/保留。
- `.xeh-check-cache.json`：可再生校验数据。取消后的已验证文件检查点留在各画廊；完成且设置不保留时删除。全目录离线校验仍共用原有一个进程池，检查点按画廊保存，不在下载根目录积累大缓存。正常 full 完成后下一次 full 会重新解码，不能因清缓存优化变成 hash/quick。
- `.xeh-name-migration.json`：尚未结束的改名事务，恢复完成前不清理。`.xeh.lock` 为1字节互斥锁文件，不是图片副本。

项目与公开示例默认 `cleanup_temp_after_success=True`、`legacy_cleanup_policy='complete'`、`original_backup_policy='converted-only'`。显式配置优先。普通清理在非 full 模式下延后，离线清理始终使用 full。需要独立修复副本时，将 `original_backup_policy` 设为 `always`。修改配置无法补回此前已移除的副本。

### 整本通过后自动清理历史文件

直接运行原下载入口即可，即使本轮没有下载新图片，前台最终校验后也会检查当前画廊。无需核查表或指定 ID。需要预览时可运行 `py .\xeH.py --cleanup-existing --dry-run`。

- 只有整本页数与映射齐全、文件通过 full 且哈希一致、画质证据符合当前偏好、没有活动断点和未完成事务时才清理无引用的历史文件。限定下载范围、画质未知、待升级或有错误时暂缓整本清理。原先按页校验的已知重复副本清理仍可独立执行。
- 在 `.partials` 与 `.originals` 下按程序的数字页码命名识别旧 `.part`、`.source`、带完整 SHA-256 的升级回退图片和可确认失效的续传记录。允许单份残留、旧哈希不同或页码已经没有对应项。只比对文件身份和成品校验结果，不重新读取这些无引用旧图。遇到取消，下次会重新校验并扫描剩余项。
- 同一原件可能由多页共用。清理前会统一比对 Windows 与 POSIX 路径分隔符，检查每个引用页是否允许丢弃原件。原件仍需保留时，即使其哈希与某一页成品相同也不会删除。ZIP 收尾发现未归档的暂存文件或链接时会保留源目录。
- 恢复时检查旧计划的页码、路径、当前引用和文件身份。新传输出现或成品发生变化会阻止相应删除。关闭 `cleanup_invalid_owned_partials` 会保留画质续传记录及暂存文件。正在处理画廊时不要从其他程序并发替换文件，尤其是共享目录。
- 程序保留仍有引用的转换原件、有效断点、未知命名和链接。**不要在这两个专用目录内按程序命名方式存放私人文件**，例如 `000001.source`。清理无法通过内容区分同名私人文件。选择 `report` 可关闭这项整本历史清理。
- `image_format='original'` 避免本地转码，`make_archive=False` 避免生成 ZIP。显式指定固定日志路径会绕过近期运行目录的轮换。预读取预算使用内存，不会创建同等大小的磁盘缓存。

必要的恢复计划先持久化到画廊恢复状态文件，再删除有明确归属的副本；作品长期Manifest不积累清理统计。取消后根据当前通过验证的成品和记录继续；多页共用原图时必须全部有效才可删除并同步所有引用。删除前重新核对文件状态，发生变化则保留。清理警告不会把有效成品误计成需要重新下载，也不降低 full 的结构/所有帧解码/哈希要求。

## 离线检查旧目录和清理

仍使用原 `xeH.py`，没有第二套下载入口。仅使用已有 Manifest 和本地文件，下面操作不读取 Cookie/URL 文件，不请求画廊或图片：

```powershell
# 先预览：full验证现有成品，列出可清理的文件数/字节；不写画廊、缓存或运行记录
py .\xeH.py --cleanup-existing --gallery-id 9000053 --dry-run
# 实施：保留独立近期记录，Manifest/恢复信息留画廊；可指定多个 --gallery-id
py .\xeH.py --cleanup-existing --gallery-id 9000053
# 覆盖本次下载根目录时可继续用 -d；UNC尾部避免原生argv转义歧义，使用\.
py .\xeH.py --cleanup-existing -d "\\server\share\downloads\GalleryDownload\." --gallery-id 9000053
```

清理专用参数单独使用会提前拒绝，避免误入下载批次。预览不新建下载目录或锁文件；目录缺失时报错。离线清理强制 full，不会因其他设置为 hash 而降低删除前的验证；未完成改名先明确报告 deferred。范围下载只清理通过验证且选中的页；未知文件不会递归清空。预览也需要读文件，SMB 读取会消耗局域网流量，但不会重新下载网站图片。

### 画质升级后的旧副本

同一页升级后，旧暂存和旧备份可能仍然相同，且都与新成品的哈希不同。这个差异本身不能说明图片损坏，也不能证明文件可以删除。升级时程序在替换前记下旧文件身份和旧哈希，将必要证据随画质事务交给清理流程。新成品通过 full 后，程序再核对旧文件、页码、当前引用和活动断点。转换前的独立原件受原图保留策略保护。

| cleanup 配置项 | 公开示例 | 用途 |
|---|---|---|
| `cleanup_superseded_images` | `True` | 处理归属明确的升级旧副本。还需开启 `cleanup_temp_after_success`，关闭 `keep_previous_image`，且 `original_backup_policy` 不能为 `always`。 |
| `legacy_cleanup_policy` | `complete` | `complete` 自动清理整本历史副本，`report` 只报告。使用核查表与画廊 ID 时，`duplicates` 只移除重复暂存，`verified` 清理核实过的两份旧副本。 |
| `cleanup_log_examples` | `3` | 每类原因在终端显示的文件示例数，范围 0～20。设为 0 仍有统计和报告明细。 |

三个命令行覆盖项分别为 `--cleanup-superseded-images`、`--legacy-cleanup-policy` 和 `--cleanup-log-examples`。日常运行不搜索核查表。显式提供核查表时，清理范围仅限表内选定项，不会额外执行整本清理。

历史核查仅用于已有可信逐页记录的旧版缩放图。用 UTF-8 CSV，允许 BOM。必须包含以下五列，哈希使用 64 位小写十六进制。每个画廊的每个页码只允许一行。不要从待清理文件临时生成核查表来代替来源核查。

```csv
画廊ID,页码,旧暂存SHA256,旧备份SHA256,正式SHA256
```

只读预览示例，可重复传入 `--gallery-id` 选择多个画廊。

```powershell
py .\xeH.py --cleanup-existing --dry-run -d .\library --gallery-id 123 --legacy-cleanup-audit .\review.csv --legacy-cleanup-policy verified --clean-temp-after-success true
```

- 程序依据页码构造 `.partials/000001.part` 与 `.originals/000001.source`，忽略表内路径。只有正式文件具有原图来源证据、通过本轮 full 且哈希匹配，两份旧文件均与旧哈希匹配、为单帧 WebP、宽高均小于成品且修改时间不晚于成品，才进入候选。此条件仅用于这类历史清理，不改变下载画质选择。
- 该模式只处理选中画廊内的核查记录。预览不写盘。实际执行先保存恢复记录，重新检查文件身份后逐项操作。取消后重新使用同一核查表和画廊 ID，先预览剩余项。无恢复证据的孤立文件保留，已经不存在的文件不计入本次删除。选择 `duplicates` 时保留来源摘要，供将来明确变更策略时复核。
- 终端分别显示「清理预览」「已删除」「已保留，未删除」「删除失败或结果待核」「等待恢复」。大小按文件字节数统计，存储压缩、快照等可能影响实际可用空间。重定向离线输出可查看 JSON 逐项结果，实跑的 JSON 和 HTML 检查报告提供文件、页码、原因和动作。下载过程中无效断点的处置单独统计。

## 完整版BAT实际保留的参数（配置覆盖复查）

日常业务配置只改 `User/config.py`。完整版BAT不再转发 Cookie/URL 文件、`-l/--logpath`、`--log-mirror`、后台开关等业务选项，也不在每个子进程重复传 `--config`。简版参考里的固定 `--auto-update off` 同步移除，公开配置模板本身为off。

| BAT实际参数 | 用途 |
|---|---|
| `--config` + `--prepare-launcher` | 启动时只读取一次指定配置，准备本轮快照与记录 |
| `--run-directory` | 下载子进程读取本轮配置快照；旧逐URL分支另传当前URL位置参数 |
| `--version` | 源码自检 |
| `--replay-log` | 用户配置开启时回放诊断 |
| `--finish-launcher` + `--run-exit-code` | 收尾、记录退出状态和轮换 |

BAT里的变量来自配置桥接，供自检、显示与流程控制使用，不是第二套业务配置。Python从同一快照决定批量进度、结果文件和旧逐URL所需的隔离行为。旧逐URL仍按原约定排除整批URL列表、禁用不支持的后台预检查，并在来源记录中标注该模式约束。

用户配置的前台/镜像/后台日志路径现均实际生效。另保留本轮内部 `foreground.log` 捕获，供BAT按单任务检查退出与错误；它不会替换或删除自定义日志。脚本完整日志在两种模式下实时接收相同记录，路径去重，旧逐URL不再结束后type同一份日志造成重复。旧自定义日志中的历史ERROR不会误判本次成功任务。

原入口直接运行时，显式命令行参数仍可覆盖业务配置；完整版BAT自身不再添加第二套业务覆盖。配置选址、运行上下文、自检和收尾参数属于启动流程，保留这些不会改变下载/命名/校验等用户设定。



## 文件夹与归档的识别范围

在 `archive` 分组中设置 `make_archive`，也可以用 `--archive false` 或 `--archive true` 临时覆盖。两种模式都使用原来的启动入口。

| 配置 | 下载前检查及恢复 | 下载完成 |
|---|---|---|
| `False`（默认） | 只识别普通目录及目录内图片。目录不存在时按新画廊处理，即使旁边有完整、损坏或旧版 ZIP。已有文件夹缺页时，按文件夹实际情况补齐。 | 保留普通文件夹，已有 ZIP 不动 |
| `True` | 启用归档索引、同名冲突保护和已有归档恢复。缺少可靠页码信息的旧 ZIP 仍需要人工确认。 | 校验完成后按原归档流程处理 |

普通模式下离线检查、后台准备、目录名降级和删除普通任务均忽略旧 ZIP。普通文件夹中的 Manifest、GID、图片命名和历史标题仍用于确认归属。目录无法访问、映射不明确或存在未完成事务时会报错或恢复，不会仅根据相似标题覆盖图片。

## 画质查询和下载

`request_control` 的配置适用于画质详情页和索引页。个人配置放在 `User/config.py` 中，完整版脚本沿用同一份设置。

| 配置项 | 项目默认值 | 作用 |
|---|---:|---|
| `quality_adaptive_rate` | `False` | 自适应间隔开关，需开启网页限速 |
| `quality_request_interval` | 1.5 | 固定模式的间隔，或自适应的起始间隔（秒） |
| `quality_request_min_interval` | 1.1 | 自适应模式的最短间隔（秒） |
| `quality_request_max_interval` | 10.0 | 常规退避上限（秒），不缩短网站指定的等待 |

以上四项支持同名长参数，将下划线换成连字符，例如 `--quality-adaptive-rate true --quality-request-interval 1.2`。自适应模式要求最小值 ≤ 基础值 ≤ 最大值。普通图片连接失败默认不提高网页间隔。

默认的 `immediate` 模式在退避后的首次有效响应或恢复探测成功时，直接恢复配置的基础间隔，并重新计算下一次允许发出请求的时间。图片只有响应头、传输中断、异常网页、登录提示、重定向和退避前发出的旧请求均不能解除限制。明确的站点等待到期后只放行一个恢复请求。恢复成功会清空连续失败记录，保留累计次数和本轮重试上限。关闭程序的时间不会算入新一轮暂停时长。

要保留旧策略，可选 `--adaptive-recovery-mode gradual`。稳定窗口内至少有三个成功响应，且从首个成功响应起已达到窗口时长，才将高于基础值的间隔乘以 0.65，最低回到基础值。两种模式在正常运行时均可按稳定窗口缩短 0.05 秒，直到最小间隔。将最小间隔和基础间隔设为相同值即可避免继续加速。分类型最小间隔、服务退避、网站要求的等待和额外安全等待仍有效。没有固定间隔能保证网站不会限流。

画质网页和图片传输可同时进行。后台准备优先查未知来源，已知需要升级的页面由前台临近传输时取有效地址。前台优先获得空闲网页查询名额，下载任务总排队量上限为下载线程数加上 `min(quality_check_lookahead, 32)`。按页完整校验和提交由前台串行完成。重复页仍生成独立文件。

按一次 Ctrl+C 后等待程序退出。已有确认证据与已完成的替换保存在各自画廊的 Manifest。后台检查产生的可靠证据在正常接管或关闭时合并，要求认证、清单摘要和文件状态仍匹配。没有可写清单、临时地址过期、强制结束、共享断开或检查未结束时，部分页面可能重新查询。需要升级的页面仍需有效地址。未完成文件按页重试，不保证字节级续传。

终端将画质检查进度与下载处理计数分开显示，详细日志约每 5 秒记录一次状态。下载处理计数包含已返回的失败任务，成功数以已升级、已新增统计和报告为准。批量顺序模式下至少完成 3 个画廊后，按最近至多 8 个画廊的前台耗时估计全批剩余时间。画廊规模、站点等待和网络速度变化都会影响估算。

### 单页重试和地址刷新

下载器只使用当前详情页中的一个有效地址，同时识别新旧原图入口。地址过期或连续传输失败时，可用页面提供的重新加载参数重新获取该页。刷新后继续检查来源、画廊编号、页码、版本与文件身份。临时地址不写入画廊清单。

画质传输的 `worker_request_retries` 默认允许尝试 3 次。正常重定向不消耗重试次数。首次超时后等待 5 秒再试，第二次失败后默认等待 9 秒，符合条件时在第三次传输前刷新一次地址。明确失效的原图入口未传输图片，消耗刷新额度，不返还之前用过的传输次数。刷新仍遵守请求间隔和查询预算。同一页升级只占一个升级页数名额。原图配额、登录要求与站点等待优先处理。

已有文件升级失败时保留原件。只有缺页或损坏修复、且策略允许时才可额外回退到展示图。取消或中断后，程序核对页面身份、强 ETag、已接收字节及摘要。只有匹配的 206 响应才可拼接。收到完整 200 时从头接收该页，无法确认身份时不拼接。所有提交继续使用所选校验级别。

| 分组 | 配置项 | 默认值 | 用途 |
|---|---|---|---|
| network | `refresh_image_url_on_failure` | True | 允许按页刷新失效或持续传输失败的地址 |
| network | `max_image_url_refreshes` | 1 | 每页每轮上限，0 禁用，最大 10 |
| network | `low_speed_grace_seconds` | 30 | 判断持续低速的观察秒数 |
| network | `keep_progressing_downloads` | True | 有数据时允许慢速传完，关闭后才应用持续低速中止规则。读取超时始终生效 |
| request_control | `separate_image_network_errors` | True | 将普通图片连接失败与网页速度调整分开，保留全局保护 |
| request_control | `network_retry_wait_seconds` | 5 | 普通故障的初始等待秒数 |
| request_control | `network_retry_max_wait_seconds` | 60 | 局部退避最大秒数，不能缩短站点要求的等待 |
| request_control | `adaptive_rate_recovery_enabled` | True | 自适应限速开启时允许恢复 |
| request_control | `adaptive_recovery_mode` | `immediate` | 首次有效恢复直接回到基础值，`gradual` 保留渐进恢复 |
| request_control | `adaptive_recovery_window_seconds` | 60 | 稳定观察时间，需有有效成功响应 |
| logging | `network_host_statistics` | True | 按本轮匿名服务标识统计请求，隐藏主机名 |
| logging | `network_stage_diagnostics` | True | 记录阶段耗时和错误类别，不保存敏感地址 |

### 后台预检查与前台接管

在 `background_precheck` 组中设置。项目默认关闭 `background_precheck_enabled`，公开示例已启用。只有同一进程处理多条链接时，才能提前准备后续任务。支持命令行覆盖的项目见[命令参考](../CLI.zh.md)。例如 background_request_retries、background_timeout_seconds 和 background_metadata_ttl_seconds 只在配置中设置。无需修改完整版 `User/download.bat`。

| 字段 | 项目默认 | 作用 |
|---|---|---|
| `background_independent_local_check` | True | 本地目录和清单能确认归属时，允许在等待网页期间提前校验 |
| `background_directory_lookahead` | 16 | 从共享目录索引中预查的后续链接数，1～128 |
| `background_manifest_lookahead` | 8 | 提前核对清单的链接数，1～64，受目录窗口约束 |
| `background_precheck_lookahead` | 3 | 本地图片任务窗口，1～32 |
| `background_metadata_lookahead` | 3 | 网页任务窗口，1～32，最多等于本地图片任务窗口 |
| `background_local_workers` | 2 | 本地协调线程数，1～8，共用现有 CPU 校验池与 RAM 预算 |
| `background_metadata_workers` | 1 | 网页准备线程数，1～4，仍经过请求调度器 |
| `background_local_check_during_site_wait` | True | 站点等待时允许提前开始本地校验，不发额外请求 |
| `foreground_precheck_priority` | True | 接管时优先处理当前画廊排队中的网页和本地任务 |

首次建立共享索引可能需要读取整个下载根目录的清单。提前检查只采用唯一目录和身份匹配的清单，遇到冲突、未完成的迁移或缺少清单就保留原流程。确认失效的链接跳过尚未开始的图片检查。若失效响应在本地工作开始后才到达，已开始的工作可能完成，但不会据此下载或重命名。后台允许写入可恢复的校验检查点，正式提交和命名仍由前台处理。接管时核对网页、清单、文件状态及配置变化，变动文件重新走原校验。

`接管计时` 中的网页与本地准备可以重叠。前台等待是用户实际等待接管的时间。网页总计包含限速、排队、网络退避、站点等待、HTTP 请求和处理开销。接管期间按 `verify_progress_interval_seconds` 刷新当前画廊状态，默认 5 秒。详细后台日志仍写入独立文件。

### 等待状态和网络报告

- **局部重试**针对单页。画质下载的延迟重试在队列中等待，其他页面可以继续。相同服务的集中故障可产生临时等待。
- **网络等待**用于跨服务、跨请求类型的连接故障或重复代理故障。该等待与持久化的网站冷却分开。
- **全局暂停**用于明确限流或持续异常的网页响应保护。登录、人工验证和配额另行处理。有效等待期间禁止通过刷新地址发起新请求，恢复检查只放行一个请求。
- `waiting_seconds` 统计本次运行内的站点暂停时间。`request_rate_wait_seconds`、`request_queue_wait_seconds`、`request_network_wait_seconds` 和 `request_site_wait_seconds` 分别累计每个请求等待间隔、排队、网络退避与站点放行的时间。多个请求可能同时等待，不能相加估算运行总时长。
- `network_summary.json` 汇总实际 HTTP 请求、正常跳转、重试、刷新、连接故障、续传和等待。原图及展示图计数包含各自的重定向请求。文件总页数和已升级页数以画廊报告为准。终端的近 5 秒速度与任务平均速度可能受等待影响，分析网络读取时可对照 `stream_read_seconds` 和 `downloaded_bytes`。并发读取时间为各流耗时之和。

### 临时文件恢复、额外补救及异常诊断

以下配置写在 `User/config.py`，按分组放入 `CONFIG`。继续运行原来的 `User/download.bat` 即可。修改后在下一轮启动时生效，程序不会重置已保存的网站等待截止时间。

| 分组 | 配置项 | 默认值 | 说明 |
|---|---|---:|---|
| quality | `recover_existing_partials` | True | 在下载对应页前识别画质任务的临时文件。关闭后保留冲突文件 |
| quality | `reuse_verified_complete_partials` | True | 使用来源哈希或已完成传输证明验证完整临时图片，提交前仍校验图片 |
| quality | `cleanup_invalid_owned_partials` | True | 允许清理确认属于该页且无法续传的临时数据，关闭时仅报告冲突 |
| quality | `partial_checkpoint_seconds` | 15 | 有有效续传标识时按秒保存进度 |
| quality | `partial_checkpoint_mib` | 8 | 新增这些 MiB 后提前保存。时间和增量任一满足即可 |
| quality | `retry_failed_pages_after_gallery` | True | 本画廊正常任务完成后补救可恢复的失败页面 |
| quality | `gallery_retry_rounds` | 1 | 画廊补救轮数，0 关闭 |
| quality | `retry_failed_pages_after_batch` | True | 将仍有可恢复错误的任务排到本批队尾 |
| quality | `batch_retry_rounds` | 1 | 批次补救轮数，0 关闭 |
| request_control | `unknown_response_initial_wait_seconds` | 30 | 未识别响应达到保护阈值时首次等待的秒数 |
| request_control | `unknown_response_max_wait_seconds` | 300 | 未知响应退避上限，不能低于首次等待 |
| request_control | `unknown_response_max_resume_attempts` | 5 | 未知异常连续恢复次数上限，0 停止自动恢复 |
| logging | `diagnostic_response_classification` | True | 记录安全分类、短响应特征、重复次数及可用的页码 |
| logging | `diagnostic_sanitized_response_text` | False | 结合 `diagnostic_response_preview` 输出预定义关键词，原文不写入诊断 |

**重新运行**。不要手动清空 `.partials`。程序核对画廊、页码、版本、哈希和替换事务。强制退出时最后一次检查点之后可能还有未确认的尾部数据。只有服务器接受对应的强 ETag 和精确范围，程序才从已验证的位置继续写入。无法证明续传身份时可能需要重取该页。遇到归属不明、其他任务的记录、损坏的标记或链接文件，保留现场并报告。普通图片仍保留在原处，直到替换图片通过校验。

**重试次数**。画质传输首次局部等待由 `network_retry_wait_seconds` 决定。设为 3 秒时后续等待 5、10 秒，受最大等待时间限制。常规尝试耗尽后，每次补救每页最多额外尝试一次图片传输，保留已用刷新次数和预算。只有仍可恢复的页面进入补救，配额、用户取消和站点暂停优先。批量模式在其他已排队任务完成后补救。旧逐链接模式下单个进程仅负责一个链接，补救范围也限于该进程。

**读懂倒计时**。网站明确指定时长时按有效提示处理，同时有响应头和网页时长则取较长值，另加 `site_limit_extra_wait_seconds`。明确限制未给出有效时长时保留 `site_limit_default_wait_seconds`。未知响应单独按 30、60、120、240、300 秒退避，短时间复发仍保留保护。独立故障不会继承之前已恢复的指数倍数。倒计时结束只放行一次恢复检查，收到有效内容后才放行其余请求。

**结果报告**。启用运行记录和图片校验时，`check_report.json` 和 HTML 先保留待处理及进行中任务。画廊失败后及时更新该条记录，进程异常结束时下一次运行记录整理将遗留的进行中状态改为中断。未检查页数不能当作缺图数量。已有图片完整但升级失败时查看 `quality.issues` 中的页码和原因。

## 精简压缩Manifest

配置新增manifest分组，compression_level/manifest_compression_level默认6，max_decoded_mib/manifest_max_decoded_mib默认64。公开模板和本机配置有中文注释；完整版BAT不新增覆盖值。字段清单、独立读取、旧格式原子迁移及原入口纯元数据维护见 [Manifest格式说明](../features/MANIFEST_FORMAT.zh.md)。

启动自动精简由 `manifest.manifest_auto_compact` 控制，项目默认与公开模板均为 `True`，短别名 `auto_compact` 也可用。直接运行原入口会检查下载目录的已有清单，旧格式迁移、已精简跳过、活动事务延期；只处理元数据。关闭该项不影响正常保存时使用压缩格式。完整版BAT整轮只执行一次，不追加覆盖参数。

## SMB 目录名称

在现有配置文件的 `name_limits` 组内设置。完整版启动脚本沿用同一配置。命令行显式传入的参数优先于配置文件。

| 配置项 | 项目默认 | 示例配置 | 原入口参数 |
|---|---|---|---|
| `smb_dir_name_max_utf8_bytes` | `None` | `210` | `--smb-dir-name-max-utf8-bytes 210` |
| `directory_name_auto_retry` | `True` | `True` | `--directory-name-auto-retry True` |

前者可设为至少 32 的整数或 `None`。UNC 路径和 Windows 映射网络驱动器适用。普通挂载路径未必可识别，可直接调整通用的 `dir_name_max_utf8_bytes`。传 `--smb-dir-name-max-utf8-bytes None` 可让本次运行继承普通目录限制。

名称还要满足普通目录上限、同名 ZIP 临时后缀的 8 字节预留和完整路径限制。图片文件名沿用 `file_name_max_utf8_bytes`。设置 `name_truncate=False` 时超长会报错，程序不擅自截短。开启截短并单独关闭自动重试，仍会执行首次长度控制。详见[命名和恢复](../features/IMAGE_NAMING.zh.md)。

## 跨画廊校验与失效链接

继续使用完整版 `User/download.bat`。命令行选项覆盖个人配置，个人配置覆盖程序默认值。调度只改变校验顺序，页号、磁盘文件名和前台写入顺序保持原规则。关闭后台预检查时，调度器只处理实际交给它的校验任务。

| 配置分组 | 字段 | 默认值 | 用途 |
|---|---|---|---|
| verification | `verify_scheduler` | `adaptive` | parallel 模式共用进程池和读取线程。legacy 恢复原独占分批调度。serial 始终单核 |
| verification | `verify_background_share_percent` | 15 | 0–100，双方有就绪任务时按并发槽位分配，单槽按比例轮流。空闲槽位可借用 |
| verification | `verify_workload_aware` | True | 按文件字节、像素和帧数估算工作量，穿插处理大图和小图 |
| verification | `verify_memory_pressure_guard` | True | Windows 和支持 /proc/meminfo 的系统可用物理内存紧张时减少后续提交，恢复后重新放开 |
| logging | `show_verification_resources` | True | 进度附带全局前后台执行数及当前等待原因 |
| logging | `show_animation_progress` | True | 显示已完成文件的累计解码帧数，正在解码的图片完成后计入 |
| cleanup | `unavailable_gallery_local_policy` | `verified-duplicates` | off 跳过，check 只校验，verified-duplicates 仅允许核实相同的受管副本 |

`verify_prefetch_mib` 默认 512 MiB，取值 1–4096。并行 full 且开启 `verify_pipeline` 时，所有画廊共享压缩输入预算。读取前预留，等待分派和工作进程使用期间保留，完成或取消后归还。超出预算的单图走直接读取，限制同时绕过预算的数量。解码后的像素、进程间复制和系统缓存会额外占用内存。日志中的 RAM 高水位是并发时段共享值，各画廊不能相加。平均使用的逻辑核数按工作进程 CPU 时间除以检查墙钟时间计算。

线上最终返回 404 或明确的失效提示，才按 GID 找唯一的本地清单。缺少清单、映射冲突、文件变动、迁移事务、活动断点、限定页码、归档模式和保留策略都会阻止相应的删除。无法确认的副本、不同内容、未知文件和独立原件保留。即使普通历史清理策略是 `complete`，此处也不做整本扫尾。在线仍计入失败列表，报告的 `local_gallery` 只说明清单对应的本地状态，无法判定网站当前页数或画质。

单次覆盖可使用 `--verify-scheduler legacy` 或 `--unavailable-gallery-local-policy check`。其他新选项同样将字段中的下划线替换为连字符，并在开头添加两个短横线。
