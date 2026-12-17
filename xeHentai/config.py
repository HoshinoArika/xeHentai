# coding:utf-8
"""项目默认配置：业务默认值的唯一来源。日常请编辑 User/config.py。

CONFIG 按功能分类；底部的平铺属性仅为兼容原 API 自动生成，没有第二套值。
"""
CONFIG = {
    # 01 路径
    'paths': {'dir': '.',
     'finished_dir': None,
     'pending_delete_dir': None,
     'name_aliases_file': None,
     'runtime_dir': '{program_dir}/runtime',
     'urls_file': None,
     'cookie_file': None},

    # 02 下载
    'download': {'download_ori': False,
     'download_range': None,
     'scan_thread_cnt': 1,
     'download_thread_cnt': 5,
     'download_timeout': 10,
     'low_speed_threshold': 10,
     'ignored_errors': []},

    # 03 网络
    'network': {
        # 下载地址失效或持续传输失败时，允许通过网站提供的详情页刷新地址。不会绕过站点等待。
        'refresh_image_url_on_failure': True,
        # 每页每轮主动刷新地址的上限，0 禁用。刷新不会重新计算已用的传输次数。
        'max_image_url_refreshes': 1,
        # 接收图片时持续低于 low_speed_threshold 的观察秒数，不含排队和本地写入时间。
        'low_speed_grace_seconds': 30,
        # 图片仍在持续接收有效数据时允许低速传完。无数据时仍受读取超时约束。
        'keep_progressing_downloads': True,
        'proxy': [],
     'proxy_image': True,
     'proxy_image_only': False,
     'request_retries': 10,
     'metadata_timeout_seconds': 20,
     'worker_request_retries': 3},

    # 04 画廊目录命名
    'gallery_naming': {'jpn_title': True,
     'gallery_name': '{title}',
     'gallery_name_conflict': 'error',
     'name_list_separator': '、',
     'name_max_values': 0},

    # 05 图片文件命名
    'image_naming': {'rename_ori': False,
     'image_name_mode': None,
     'image_index_width': 6,
     'check_image_names': False,
     'rename_existing_images': True},

    # 06 名称长度
    'name_limits': {'name_truncate': False,
     'name_truncate_mode': 'prefix',
     'dir_name_max_utf8_bytes': 240,
     'smb_dir_name_max_utf8_bytes': None,
     'directory_name_auto_retry': True,
     'file_name_max_utf8_bytes': 240,
     'path_max_utf16_units': 240},

    # 07 图片处理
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
        'site_anomaly_detection': True,       # 统计连续异常，包括服务器故障和连接失败
        'site_pause_unknown_response': True,  # 未知异常达到阈值时暂停全批
        'site_anomaly_threshold': 3,          # 触发保护所需异常次数
        'site_anomaly_window_seconds': 30,    # 累计异常的时间窗口（秒）
        'site_short_response_bytes': 1024,    # 小型文本辅助判断阈值，不按大小拒绝图片
        'site_response_fingerprint': True,    # 比对文本特征，不保存原始响应
        'metadata_request_interval': None,    # 画廊信息请求间隔（秒），None 继承统一间隔
        'image_request_interval': None,       # 图片请求启动间隔（秒），None 继承，传输仍可并发
        'background_request_priority': 'low', # low 让前台优先取得许可，normal 按到达顺序
        'site_wait_persist': True,            # 在运行目录保留等待截止时间，跨启动继续等待
        'site_resume_validation': True,       # 恢复前严格检查页面结构，异常响应不能解除暂停
        'site_wait_progress_seconds': 5,      # 终端等待倒计时刷新间隔
        'site_wait_log_interval_seconds': 60, # 等待心跳写入文件的间隔
    },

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
        'reencoded_image_policy': 'inherit',
        # 每轮历史页额外详情查询上限，None 不限，0 不探测。缺页不计入。
        'max_quality_checks_per_run': 300,
        # 升级预算耗尽后是否继续探测历史页。升级预算为 0 时保留只探测模式。
        'continue_quality_check_after_budget': False,
        # 后台预查和临近预算上限时的额外候选页数，0 禁止超额预查。
        'quality_check_lookahead': 16,
        'download_quality': 'standard',
        'existing_image_upgrade': 'off',
        'quality_metadata_check': False,
        'quality_metadata_threads': 1,
        'quality_recheck_days': 30,
        'background_quality_check': False,
        'allow_preview_fallback': True,
        'original_quota_policy': 'pause-upgrade',
        'keep_previous_image': False,
        'max_upgrade_images_per_run': 100,
        'max_upgrade_mib_per_run': 2048,
    },

    'images': {'image_format': 'original', 'image_quality': 95},

    # 08 内容校验与资源
    'verification': {'verify_images': True,
     'verify_mode': 'serial',
     'verify_cores': None,
     'verify_cpu_list': None,
     'verify_level': 'full',
     'verify_originals': False,
     'verify_io_threads': None,
     'verify_prefetch_mib': 512,
     'verify_pipeline': True,
     # 校验调度。adaptive 让并行校验跨画廊共享进程池，legacy 恢复原来的独占分批调度。串行模式仍逐张处理。
     'verify_scheduler': 'adaptive',
     # 前后台都有就绪任务时，后台可用的目标比例（0–100）。空闲资源允许借用，0 表示优先前台。
     'verify_background_share_percent': 15,
     # 根据清单中的帧数、像素和文件大小优先安排耗时图片，穿插小图。不会改变页序、文件名或校验强度。
     'verify_workload_aware': True,
     # 可用物理内存偏低时收紧并行预读和解码，恢复后自动放开。预读预算仅计算压缩输入，不是进程总内存。
     'verify_memory_pressure_guard': True,
     'verify_auto_parallel_core_limit': 4,
     'verify_auto_io_thread_limit': 8,
     'verify_progress_interval_seconds': 5.0,
     'verify_checkpoint_interval_seconds': 5.0},

    # 09 后台预检查
    'background_precheck': {'background_precheck_enabled': False,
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
     'background_precheck_log': None,
     'background_metadata_ttl_seconds': 300.0,
     'background_request_retries': 1,
     'background_timeout_seconds': 10},

    # 10 日志与近期报告
    'logging': {
        # 在网络报告中按本轮匿名服务编号统计请求和故障，不记录主机名称、签名地址或登录信息。
        'network_host_statistics': True,
        # 记录脱敏的请求阶段、耗时及失败分类。关闭后仍保留原有错误诊断和简要统计。
        'network_stage_diagnostics': True,

        'console_show_traceback': False,      # 在终端输出内部异常的脱敏调用栈
        'diagnostic_log_enabled': True,       # 独立保存异常类型及脱敏调用栈
        'diagnostic_response_preview': True,  # 仅允许预定义的响应特征和摘要，不记录网页正文
        # 记录短响应安全特征、阶段和重复次数，不记录请求地址或正文。
        'diagnostic_response_classification': True,
        # 配合 diagnostic_response_preview，仅输出白名单关键词组成的摘要，禁止原文。
        'diagnostic_sanitized_response_text': False,
        'diagnostic_preview_max_bytes': 1024, # 单次安全摘要的字节上限
        'network_statistics_enabled': True,   # 保存本轮请求分类、间隔、流量和等待次数
        'merge_repeated_errors': True,        # 合并同一轮连续同类异常提示
        'log_path': 'eh.log',
     'log_mirror': None,
     'log_console_details': False,
     # 在校验和接管进度中附加全局前后台执行数、等待原因和内存压力信息，不混入其他作品详情。
     'show_verification_resources': True,
     # 在进度中显示本轮已完成图片的累计解码帧数。关闭只隐藏显示，full 仍逐帧解码。
     'show_animation_progress': True,
     'live_download_status': True,
     'log_verbose': 2,
     'log_keep_recent_runs': 10,
     'replay_diagnostics': False},

    # 11 临时文件清理
    'cleanup': {'cleanup_temp_after_success': True,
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
     'keep_check_cache_after_success': False},

    # 12 ZIP归档。False 只识别普通画廊文件夹，不读取、恢复或删除已有 ZIP。
    'archive': {'make_archive': False},

    # 13 启动方式
    'launcher': {'batch_reuse': True},

    # Manifest: compressed library metadata, excluding runtime diagnostics.
    'manifest': {'manifest_auto_compact': True, 'manifest_compression_level': 6, 'manifest_max_decoded_mib': 64},

    # 14 高级兼容
    'advanced': {'daemon': False,
     'rpc_interface': 'localhost',
     'rpc_port': None,
     'rpc_secret': None,
     'rpc_open_browser': True,
     'save_tasks': False,
     'delete_task_files': False,
     'auto_update': 'off',
     'update_beta_channel': False,
     'sequential_galleries': False,
     'runtime_enabled': True,
     'run_directory': None,
     'launcher_joined': False,
     'config_file': None,
     'session_path': None},

}

# 兼容原 config.verify_prefetch_mib 等访问方式。
for _section in CONFIG.values():
    globals().update(_section)
