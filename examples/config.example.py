# coding:utf-8
"""公开配置示例。首次运行 User/download.bat 时自动生成 User/config.py，日常编辑该副本。

命令行显式参数优先于个人配置，其余字段继承 xeHentai/config.py 中的项目默认值。
相对路径以配置文件所在目录为基准。Cookie 内容请保存在单独的本地文件中。
"""
# 仓库临时下载位置参考（未启用）：temp_downloads
# 各项按功能分组。[继承]、[自动推导] 和 [运行时] 标记只作说明，不参与赋值。
# 在项目根目录运行 py -m unittest tests.test_config_coverage -v 可检查字段及中文说明是否齐全。
CONFIG = {
    # 01 路径与输入文件
    'paths': {
        # 下载根目录，支持本地目录或 UNC 共享路径。
        'dir': '{program_dir}/temp_downloads',
        # 已看完目录，填写已存在的本地或 UNC 路径。已有画廊在此原位校验、补页和升级，新画廊只放在 dir。None 关闭。
        'finished_dir': None,
        # 待删除目录，填写已存在的本地或 UNC 路径。按画廊 ID 优先跳过，不校验图片、不下载、不删除。移走后不再排除。None 关闭。
        'pending_delete_dir': None,
        # 运行日志、批次报告和临时工作目录的根路径。
        'runtime_dir': '{program_dir}/runtime',
        # 批量下载的网址清单文件，每行一个链接。
        'urls_file': 'urls.txt',
        # 登录凭据文件路径，请将凭据保存在本机。
        'cookie_file': 'cookie.txt',
        # 画廊命名使用的标签别名表。模板预览读公开表，个人配置使用同目录的私有表。
        'name_aliases_file': 'naming_aliases.json' if __file__.endswith('config.example.py') else 'naming_aliases.local.json',
    },

    # 02 图片下载
    'download': {
        # 同时下载图片的线程数，独立于校验核心数。
        'download_thread_cnt': 5,
        # 下载图片时的请求超时秒数。
        'download_timeout': 30,
        # [自动推导] download_ori 由 quality.download_quality 推导，standard 为 False，其他模式为 True。请只改画质策略。
        # 指定要下载的页码，例 '1-3,5,9-12'。None 表示整本。
        'download_range': None,
        # 解析图片页、获取下载地址的扫描线程数，独立于图片下载线程。
        'scan_thread_cnt': 1,
        # 图片下载低速判定阈值（KiB/s），用于识别持续过慢的传输。
        'low_speed_threshold': 10,
        # 允许忽略的任务错误码列表，填写整数。空列表表示不额外忽略错误。
        'ignored_errors': [],
    },

    # 03 网络与代理
    'network': {
        # 下载地址失效或持续传输失败时，允许通过网站提供的详情页刷新地址。不会绕过站点等待。
        'refresh_image_url_on_failure': True,
        # 每页每轮主动刷新地址的上限，0 禁用。刷新不会重新计算已用的传输次数。
        'max_image_url_refreshes': 1,
        # 接收图片时持续低于 low_speed_threshold 的观察秒数，不含排队和本地写入时间。
        'low_speed_grace_seconds': 30,
        # 图片仍在持续接收有效数据时允许低速传完。无数据时仍受读取超时约束。
        'keep_progressing_downloads': True,

        # 代理地址列表。空列表表示不使用配置中的代理。
        'proxy': [],
        # 已配置代理时，图片请求也使用代理。False 时图片直连。
        'proxy_image': True,
        # 仅对图片使用代理，网页直连。开启后优先于 proxy_image。
        'proxy_image_only': False,
        # 常规请求的重试设置，后台预检查及工作线程另有独立设置。
        'request_retries': 10,
        # 前台读取画廊元数据的单次请求超时秒数。
        'metadata_timeout_seconds': 20,
        # 前台工作线程请求失败时的重试设置，不控制站点暂停后的恢复次数。
        'worker_request_retries': 3,
    },

    # 04 画廊目录命名
    'gallery_naming': {
        # 优先采用日文标题，缺失时使用备用标题。
        'jpn_title': True,
        # 画廊目录模板，示例使用补充缺失信息的标题与紧凑后缀。
        'gallery_name': '{title_enriched} {compact_meta}',
        # 同名冲突处理，error 报错，suffix-id 追加画廊编号。
        'gallery_name_conflict': 'error',
        # 模板中多个作者或标签之间的分隔文字。
        'name_list_separator': '、',
        # 多值字段最多显示的条数，0 不单独限制条数。
        'name_max_values': 0,
    },

    # 05 图片文件名与已有名称迁移
    'image_naming': {
        # 原版按原文件名保存的兼容开关，新命名规则由 image_name_mode 指定。
        'rename_ori': False,
        # 新图片命名模式，page 按页码，original 用原名，id-index-original 组合编号、页码与原名。
        'image_name_mode': 'id-index-original',
        # 页码左侧补零的最小位数，保证按文件名排序时页序一致。
        'image_index_width': 6,
        # 检查已有图片名称是否符合命名规则，独立于图片内容校验。
        'check_image_names': True,
        # 启用名称检查后自动改名，仅处理能可靠确定页序的已有文件。
        'rename_existing_images': True,
    },

    # 06 名称与完整路径长度
    'name_limits': {
        # 允许按字节预算缩短过长名称。
        'name_truncate': True,
        # 截断策略，prefix 保留开头，keep-id 优先保留画廊编号。
        'name_truncate_mode': 'keep-id',
        # 普通画廊目录名的 UTF-8 字节上限。
        'dir_name_max_utf8_bytes': 240,
        # SMB 共享目录名的 UTF-8 字节上限。
        'smb_dir_name_max_utf8_bytes': 210,
        # 遇到目录名过长等可恢复的创建错误时，尝试更短的名称。
        'directory_name_auto_retry': True,
        # 单个图片文件名的 UTF-8 字节上限。
        'file_name_max_utf8_bytes': 240,
        # 完整路径的 UTF-16 代码单元预算。
        'path_max_utf16_units': 240,
    },

    # 07 网站请求间隔、异常保护与自动恢复
    'request_control': {
        # ── 未识别的异常响应（不缩短服务器指定的等待） ──
        # 连续收到无法识别的内容后首次暂停秒数，每次恢复失败加倍。
        'unknown_response_initial_wait_seconds': 30,
        # 未知响应保护等待上限，单位秒，不得低于首次等待。
        'unknown_response_max_wait_seconds': 300,
        # 同一次未知异常最多自动恢复次数，0 停止本轮并保留进度。
        'unknown_response_max_resume_attempts': 5,
        # 单独统计图片连接故障，避免个别图片超时拖慢网页。明确站点限制始终对全批生效。
        'separate_image_network_errors': True,
        # 普通网络故障的首次重试等待秒数，后续按失败次数递增，不影响站点要求的等待时间。
        'network_retry_wait_seconds': 5,
        # 普通网络故障退避的最长秒数，不得低于首次等待时间。不会缩短网站明确要求的等待。
        'network_retry_max_wait_seconds': 60,
        # 启用自适应限速时，允许在有效响应后撤销额外退避。
        'adaptive_rate_recovery_enabled': True,
        # immediate 首次有效恢复就回到基础间隔，gradual 保留逐步恢复。不会提前解除站点限制。
        'adaptive_recovery_mode': 'immediate',
        # 稳定观察秒数，用于 gradual 恢复及正常运行时向更低的最小间隔调节。
        'adaptive_recovery_window_seconds': 60,

        # 网站暂时限制时停止发新请求。统一调度画廊、画质及图片请求，传输仍可并发。
        'request_rate_limit_enabled': True,
        # 两次画质网页请求开始时间的最小间隔（秒），包含重试和后台查询。
        'quality_request_interval': 1.5,
        # 自适应限速，默认关闭以兼容原固定间隔。开启后以上间隔为起始值。
        'quality_adaptive_rate': False,
        # 稳定后允许的最短网页请求间隔，单位秒。仅在开启自适应时生效。
        'quality_request_min_interval': 1.1,
        # 常规退避的最长间隔，单位秒。网站要求的等待时间始终优先。
        'quality_request_max_interval': 10.0,
        # 前后台共用限速时间线。关闭后仍共享站点强制等待。
        'share_request_rate_limit': True,
        # 收到临时限制后等待再单次探测。关闭则本次停止，不绕过限制。
        'auto_resume_after_site_limit': True,
        # 在网站要求的等待时间上追加的秒数。
        'site_limit_extra_wait_seconds': 30,
        # 网站没有明确等待时间时的初始等待秒数。
        'site_limit_default_wait_seconds': 600,
        # 本轮最多自动恢复次数，0 表示不自动恢复。
        'site_limit_max_resume_attempts': 3,
        # 识别内容异常及重复短文本。关闭启发式判断不会关闭明确的站点等待和文件完整校验。
        'site_response_validation': True,
        # 统计连续异常，包括服务器故障和连接失败
        'site_anomaly_detection': True,
        # 未知异常达到阈值时暂停全批
        'site_pause_unknown_response': True,
        # 触发保护所需异常次数
        'site_anomaly_threshold': 3,
        # 累计异常的时间窗口（秒）
        'site_anomaly_window_seconds': 30,
        # 小型文本辅助判断阈值，不按大小拒绝图片
        'site_short_response_bytes': 1024,
        # 比对文本特征，不保存原始响应
        'site_response_fingerprint': True,
        # 画廊信息请求间隔（秒），None 继承统一间隔
        'metadata_request_interval': None,
        # 图片请求启动间隔（秒），None 继承，传输仍可并发
        'image_request_interval': None,
        # low 让前台优先取得许可，normal 按到达顺序
        'background_request_priority': 'low',
        # 在运行目录保留等待截止时间，跨启动继续等待
        'site_wait_persist': True,
        # 恢复前严格检查页面结构，异常响应不能解除暂停
        'site_resume_validation': True,
        # 终端等待倒计时刷新间隔
        'site_wait_progress_seconds': 5,
        # 等待心跳写入文件的间隔
        'site_wait_log_interval_seconds': 60,
    },

    # 08 下载画质与已有图片升级
    'quality': {
        # ── 下载中断和临时图片恢复 ──
        # 检查本画廊对应页的遗留临时文件。关闭时保留旧文件并报告冲突。
        'recover_existing_partials': True,
        # 仅复用身份、来源证据及完整性均已验证的完整临时图片。
        'reuse_verified_complete_partials': True,
        # 清理本任务确认失效的临时文件。关闭时保留冲突文件，不覆盖。
        'cleanup_invalid_owned_partials': True,
        # 至少间隔多少秒更新一次下载检查点，或达到下方增量时提前更新。
        'partial_checkpoint_seconds': 15,
        # 自上次检查点新增多少 MiB 时保存，避免每次写入都更新 SMB 记录。
        'partial_checkpoint_mib': 8,
        # ── 可恢复失败页的集中补救 ──
        # 完成画廊内其他任务后再尝试可恢复的失败页，不重复下载成功页。
        'retry_failed_pages_after_gallery': True,
        # 批量任务结束前补救仍未完成的页，受预算、取消和站点限制约束。
        'retry_failed_pages_after_batch': True,
        # 每个画廊末尾的补救轮数，0 关闭，每轮每页最多一次传输尝试。
        'gallery_retry_rounds': 1,
        # 本批末尾的补救轮数，0 关闭，不对删除、权限或额度异常重试。
        'batch_retry_rounds': 1,
        # 缩放版、同尺寸转码版分别选择。inherit 跟随全局，prefer-original 优先原件，
        # accept-standard 接受展示图，prefer-smaller / prefer-larger 按体积选小 / 大，
        # keep-existing 保留有效旧图，缺页遵循全局。严格原图不允许降低要求。
        'resampled_image_policy': 'inherit',
        # 同尺寸转码版的选择策略，选项与 resampled_image_policy 相同。inherit 跟随全局画质。
        'reencoded_image_policy': 'inherit',
        # 每轮历史页额外详情查询上限，None 不限，0 不探测。缺页不计入。
        'max_quality_checks_per_run': 300,
        # 升级预算耗尽后是否继续探测历史页。升级预算为 0 时保留只探测模式。
        'continue_quality_check_after_budget': False,
        # 后台预查和临近预算上限时的额外候选页数，0 禁止超额预查。
        'quality_check_lookahead': 16,
        # 全局 standard 普通图，prefer-original 优先原图，original-only 严格原图，prefer-smaller / prefer-larger 按体积选小 / 大。
        'download_quality': 'standard',
        # 已有有效页使用 off（只复用）、smart（有升级证据才请求）或 force（主动尝试未确认页）。
        'existing_image_upgrade': 'off',
        # 允许为已有图片读取必要的网页信息。关闭时仅使用已有证据，不为升级额外请求网页。
        'quality_metadata_check': False,
        # 画质页面的并发上限，前后台共享，实际并发不超过图片下载线程总数。
        'quality_metadata_threads': 1,
        # 未确认结果的复查间隔（天）。0 表示每轮都可复查。临时网络错误不缓存。
        'quality_recheck_days': 30,
        # 允许后台预检查已有画廊的画质信息。后台不下载或替换图片。
        'background_quality_check': False,
        # 仅优先模式可在缺页无法取得原图时回退普通图。已有有效页绝不降级。
        'allow_preview_fallback': True,
        # 配额耗尽后 pause-upgrade 停止升级，stop 停止本批后续画质请求。
        'original_quota_policy': 'pause-upgrade',
        # True 在 .previous 中保留被替换的旧文件。False 仅在新图提交成功后清理旧版本。
        'keep_previous_image': False,
        # 每轮最多尝试升级的已有页数。0 只探测，None 不限。缺损补图不计入。
        'max_upgrade_images_per_run': 100,
        # 每轮已有页升级的图片流量上限（MiB）。0 只探测，None 不限。未知长度不冒险下载。
        'max_upgrade_mib_per_run': 2048,
    },

    # 09 图片编码
    'images': {
        # original 保留原编码，jpg、png、webp 表示转换目标格式，与下载画质分开设置。
        'image_format': 'original',
        # 仅在转成 JPEG 时使用此编码质量（1～100），不影响网站图片版本的选择。
        # image_format='original' 时保留下载文件的原始字节，不进行二次编码。
        # 转成 WebP 时固定使用无损编码，不使用此参数。
        'image_quality': 95,
    },

    # 10 内容校验、CPU 与内存
    'verification': {
        # serial 串行校验，parallel 并行校验。
        'verify_mode': 'parallel',
        # 并行校验可用的逻辑核心数，None 自动选择。串行时请使用 1。
        'verify_cores': None,
        # full 检查文件结构、哈希及各帧解码，hash 和 quick 为较轻量的模式。
        'verify_level': 'full',
        # 是否同时检查保留的原始文件备份。
        'verify_originals': False,
        # 读取图片的并发线程数，None 自动选择。
        'verify_io_threads': 8,
        # 在内存中预读压缩图片的预算（MiB），不包括解码后像素、进程池或系统缓存。
        'verify_prefetch_mib': 512,
        # 流水线校验开关，让文件读取与图片解码重叠进行。
        'verify_pipeline': True,
        # 校验调度。adaptive 让并行校验跨画廊共享进程池，legacy 恢复原来的独占分批调度。串行模式仍逐张处理。
        'verify_scheduler': 'adaptive',
        # 前后台都有就绪任务时，后台可用的目标比例（0–100）。空闲资源允许借用，0 表示优先前台。
        'verify_background_share_percent': 15,
        # 根据清单中的帧数、像素和文件大小优先安排耗时图片，穿插小图。不会改变页序、文件名或校验强度。
        'verify_workload_aware': True,
        # 可用物理内存偏低时收紧并行预读和解码，恢复后自动放开。预读预算仅计算压缩输入，不是进程总内存。
        'verify_memory_pressure_guard': True,
        # 启用图片内容校验，具体强度由 verify_level 决定。文件名检查单独控制。
        'verify_images': True,
        # 指定逻辑 CPU 编号，如 '0,2,4,6'，数量应与核心数一致。None 表示不指定编号。
        'verify_cpu_list': None,
        # 并行模式下自动选择核心数的上限，仅在 verify_cores 为 None 时使用。
        'verify_auto_parallel_core_limit': 4,
        # 自动选择读取线程数的上限，仅在 verify_io_threads 为 None 时使用。
        'verify_auto_io_thread_limit': 8,
        # 校验进度的定时提示间隔（秒），不控制网络请求频率。
        'verify_progress_interval_seconds': 5.0,
        # 校验期间保存进度检查点的时间间隔（秒），用于中断后的恢复。
        'verify_checkpoint_interval_seconds': 5.0,
    },

    # 11 后续链接后台预检查
    'background_precheck': {
        # 下载当前画廊时是否在后台预查后续链接的已有文件。
        'background_precheck_enabled': True,
        # 最多提前预查多少个后续画廊。
        'background_precheck_lookahead': 3,
        # 网页排队时，凭唯一且匹配的本地 Manifest 提前只读校验。关闭后先等网页。
        'background_independent_local_check': True,
        # 提前查询目录索引的链接数（1～128），不打开图片。
        'background_directory_lookahead': 16,
        # 提前核对 Manifest 身份的链接数（1～64），受目录窗口限制。
        'background_manifest_lookahead': 8,
        # 提前请求网页信息的链接数（1～32），不超过图片预检查窗口。
        'background_metadata_lookahead': 3,
        # 本地并发准备的画廊数（1～8），共享原校验池和预读内存预算。
        'background_local_workers': 2,
        # 并发获取网页信息的线程数（1～4），仍遵守统一请求间隔和站点暂停。
        'background_metadata_workers': 1,
        # 站点暂停期间允许开始新的本地只读校验，网络请求仍等待恢复。
        'background_local_check_during_site_wait': True,
        # 接管时优先调度当前画廊排队中的网页与本地任务，不重复请求。
        'foreground_precheck_priority': True,
        # 后台预检查日志路径。None 让完整版脚本按轮次生成独立的 background_precheck.log。
        'background_precheck_log': None,
        # 后台取得的画廊元数据可复用的时长（秒），过期后前台重新核对。
        'background_metadata_ttl_seconds': 300.0,
        # 后台预检查请求失败时的重试设置，避免长期占用前台资源。
        'background_request_retries': 1,
        # 后台预检查单次网络请求的超时秒数。
        'background_timeout_seconds': 10,
    },

    # 12 终端、诊断与运行记录
    'logging': {
        # 在网络报告中按本轮匿名服务编号统计请求和故障，不记录主机名称、签名地址或登录信息。
        'network_host_statistics': True,
        # 记录脱敏的请求阶段、耗时及失败分类。关闭后仍保留原有错误诊断和简要统计。
        'network_stage_diagnostics': True,

        # 在终端输出内部异常的脱敏调用栈
        'console_show_traceback': False,
        # 独立保存异常类型及脱敏调用栈
        'diagnostic_log_enabled': True,
        # 仅允许预定义的响应特征和摘要，不记录网页正文
        'diagnostic_response_preview': True,
        # 记录短响应安全特征、阶段和重复次数，不记录请求地址或正文。
        'diagnostic_response_classification': True,
        # 配合 diagnostic_response_preview，仅输出白名单关键词组成的摘要，禁止原文。
        'diagnostic_sanitized_response_text': False,
        # 单次安全摘要的字节上限
        'diagnostic_preview_max_bytes': 1024,
        # 保存本轮请求分类、间隔、流量和等待次数
        'network_statistics_enabled': True,
        # 合并同一轮连续同类异常提示
        'merge_repeated_errors': True,
        # 在交互终端原地刷新下载状态。False 改为定时换行输出，日志文件仍有定时记录。
        'live_download_status': True,
        # 是否在终端展开详细诊断，精简终端显示仍会保留文件日志。
        'log_console_details': False,
        # 在校验和接管进度中附加全局前后台执行数、等待原因和内存压力信息，不混入其他作品详情。
        'show_verification_resources': True,
        # 在进度中显示本轮已完成图片的累计解码帧数。关闭只隐藏显示，full 仍逐帧解码。
        'show_animation_progress': True,
        # 是否在终端回放诊断日志，关闭可避免旧时间混入本轮末尾。
        'replay_diagnostics': False,
        # 保留最近多少轮运行记录，完整版脚本一次启动计一轮，进行中的批次另行保留。
        'log_keep_recent_runs': 10,
        # [继承] log_path 沿用程序默认值，按轮次生成 foreground.log。显式指定路径会固定日志位置，即使填 'eh.log' 也会改变行为。
        # 额外写入的镜像日志文件路径。None 表示不另存一份。
        'log_mirror': None,
        # 日志详细程度，0 警告，1 信息，2 调试，3 更详细。终端精简显示由 log_console_details 控制。
        'log_verbose': 2,
    },

    # 13 成功后的临时文件与副本清理
    'cleanup': {
        # 成功校验后清理确认归属的暂存及重复副本，保留中断恢复所需文件。
        'cleanup_temp_after_success': True,
        # converted-only 仅保留转换前的不同原件，always 总是保留，never 不留原件备份。
        'original_backup_policy': 'converted-only',
        # 清理升级前遗留的副本。只有新版已通过 full 校验、旧版归属明确且策略允许，才会删除。
        # 保留上一版本或要求始终保留原文件时，旧副本也会保留。
        'cleanup_superseded_images': True,
        # 历史副本处理策略。complete 在整本 full 校验通过、画质满足要求且无活动断点时，
        # 自动删除 .partials 和 .originals 内程序命名的旧文件，包括无对应页、单份或哈希不同的副本。
        # 无需手动指定核查表或画廊 ID。请勿在这两个目录内按程序命名规则存放私人文件。
        # 保留活动断点、仍有引用的独立原件及未知格式文件。指定下载范围时不执行整本清理。
        # report 只报告历史残留。duplicates 和 verified 需显式指定历史核查表和画廊 ID，
        # 前者只清除重复暂存，后者清除核实的两份旧副本。--cleanup-existing --dry-run 可只读预览。
        'legacy_cleanup_policy': 'complete',
        # 在线确认画廊失效后如何处理本地清单。off 跳过，check 仅 full 核验，verified-duplicates 仅清理逐字节哈希相同的受管副本。
        # 必须整本本地校验通过并满足备份、续传和清理开关；不会套用 complete 扫尾，线上结果仍报告失败。
        'unavailable_gallery_local_policy': 'verified-duplicates',
        # 每类清理警告在终端最多展示的文件示例数（0～20），0 只展示统计。完整明细仍写入报告。
        'cleanup_log_examples': 3,
        # 是否在画廊成功完成后继续保留冗余校验缓存，未完成的检查点仍保留。
        'keep_check_cache_after_success': False,
    },

    # 14 ZIP 归档
    'archive': {
        # 完成后打包 ZIP。关闭时只识别普通画廊目录，不读取、恢复或删除已有 ZIP。
        'make_archive': False,
    },

    # 15 完整版启动方式
    'launcher': {
        # 完整版脚本复用单个进程，False 使用原逐链接启动方式。
        'batch_reuse': True,
    },

    # 16 顺序、运行记录、远程控制与更新
    'advanced': {
        # 按链接顺序执行前台画廊任务，后台预检查单独控制。
        'sequential_galleries': True,
        # 直接运行 xeH.py 时启用按轮次记录，完整版脚本始终按整批保存。
        'runtime_enabled': True,
        # 程序更新默认 off。check 仅提示本分支发布，download 仅在独立源码包中下载并校验，Git 和安装版只提示。
        'auto_update': 'off',

        # 后台服务模式开关。日常使用完整版下载脚本时保持 False。
        'daemon': False,

        # 远程控制服务监听地址。localhost 只在本机监听，启用端口后生效。
        'rpc_interface': 'localhost',
        # 远程控制服务监听端口。None 表示不启动 RPC 服务。
        'rpc_port': None,
        # 远程控制服务的访问密钥，None 表示未设置。请勿把真实密钥写入公开示例。
        'rpc_secret': None,
        # 启动 RPC 服务后是否自动打开浏览器界面，未启用服务时无效。
        'rpc_open_browser': True,

        # 跨轮次保存和恢复原版任务会话。关闭后仍可通过画廊清单和校验检查点恢复进度。
        'save_tasks': False,
        # 删除任务时是否同时删除对应文件。False 保留已下载文件。
        'delete_task_files': False,

        # 允许自动更新检查测试版。auto_update 为 off 时不执行自动更新。
        'update_beta_channel': False,

        # [运行时] run_directory 本轮运行目录，由程序创建或由启动脚本传入，每轮不同。
        # [运行时] launcher_joined 标记当前进程是否加入启动脚本创建的运行批次，由程序设置。
        # [运行时] config_file 实际加载的配置文件路径，由配置加载器记录。切换文件使用 --config。
        # [运行时] session_path 本轮或跨轮次的任务会话文件路径，由运行目录与 save_tasks 决定。
    },

    # 17 画廊清单（Manifest）
    'manifest': {
        # 启动下载时自动精简旧版清单，跳过已精简及事务未完成的画廊，不额外下载图片。
        'manifest_auto_compact': True,
        # 清单的 XZ 压缩级别（0～9）。较高的级别可能增加耗时和内存占用。
        'manifest_compression_level': 6,
        # 单份清单读取或解压后的大小上限（MiB），与图片预读取预算相互独立。
        'manifest_max_decoded_mib': 64,
    },

}
