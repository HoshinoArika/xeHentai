# coding:utf-8
"""用户配置：日常只修改此文件；不会被程序更新覆盖。

优先级：项目默认值 < 本文件 < 本次显式命令参数。
完整字段及默认值见 xeHentai/config.py；省略的字段继承默认值。
Cookie内容仍放在cookie.txt，不写进运行日志。
"""
# 仓库临时下载位置参考（未启用）：temp_downloads
CONFIG = {
    # 01 路径：相对路径以本配置文件所在目录为基准；UNC路径直接填写。
    'paths': {'dir': 'temp_downloads',
     'runtime_dir': 'runtime',
     'urls_file': 'urls.txt',
     'cookie_file': 'cookie.txt',
     'name_aliases_file': 'naming_aliases.json'},

    # 02 下载：下载线程与校验核心数是两套配置。
    'download': {'download_thread_cnt': 5, 'download_timeout': 30},

    # 03 网络与代理
    'network': {'proxy': []},

    # 04 画廊文件夹：原标题优先、字段补缺、紧凑后缀。
    'gallery_naming': {'jpn_title': True,
     'gallery_name': '{title_enriched} {compact_meta}',
     'gallery_name_conflict': 'error',
     'name_list_separator': '、',
     'name_max_values': 0},

    # 05 图片文件名：作品ID_补零页码_原文件名；检查与自动改名是两个开关。
    # check_image_names：只检查已有图片名称，与内容校验无关。
    # rename_existing_images：上项开启后才自动改已有名称，不控制新图片。
    'image_naming': {'rename_ori': False,
     'image_name_mode': 'id-index-original',
     'image_index_width': 6,
     'check_image_names': True,
     'rename_existing_images': True},

    # 06 名称限制：UTF-8字节与完整路径UTF-16长度。
    'name_limits': {'name_truncate': True,
     'name_truncate_mode': 'keep-id',
     'dir_name_max_utf8_bytes': 240,
     'smb_dir_name_max_utf8_bytes': 210,
     'directory_name_auto_retry': True,
     'file_name_max_utf8_bytes': 240,
     'path_max_utf16_units': 240},

    # 07 图片处理：original保存下载编码，不转换。
    # 下载质量。保持 images.image_format='original' 可避免二次编码。
    'request_control': {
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

    'images': {'image_format': 'original'},

    # 08 内容校验：full完整解码各帧+结构与hash检查，不因优化降低校验强度。
    # verify_mode=serial时verify_cores必须为1；parallel可指定可用逻辑核心数。
    # verify_prefetch_mib为RAM内压缩图片输入预算，按需使用，不预写本地硬盘；512MiB为示例预算。
    # 此预算不包含进程池、解码后像素与系统文件缓存；verify_io_threads独立控制读取并发。
    'verification': {'verify_mode': 'parallel',
     'verify_cores': None,
     'verify_level': 'full',
     'verify_originals': False,
     'verify_io_threads': 8,
     'verify_prefetch_mib': 512,
     'verify_pipeline': True},

    # 09 后台预检查：只读准备后续画廊，资源与前台共享。
    'background_precheck': {'background_precheck_enabled': True, 'background_precheck_lookahead': 3},

    # 10 日志：数量在下面 log_keep_recent_runs 修改；默认/当前=10轮，不是10个文件。
    # 一次完整 download.bat 的所有URL算1轮，旧逐URL模式也如此；成功/失败/取消都计入。
    # runtime/runs/ 每轮含前台、后台、脚本日志、报告与失败链接；正在运行的轮次额外保留。
    # console_details=False精简终端，完整诊断仍写文件；回放默认关闭以免旧时间混入末尾。
    # live_download_status=True 在交互终端原地刷新下载状态；False 恢复每约 5 秒打印一行。日志文件始终保留定时记录。
    'logging': {
        'console_show_traceback': False,      # 在终端输出内部异常的脱敏调用栈
        'diagnostic_log_enabled': True,       # 独立保存异常类型及脱敏调用栈
        'diagnostic_response_preview': True,  # 仅允许预定义的响应特征和摘要，不记录网页正文
        'diagnostic_preview_max_bytes': 1024, # 单次安全摘要的字节上限
        'network_statistics_enabled': True,   # 保存本轮请求分类、间隔、流量和等待次数
        'merge_repeated_errors': True,        # 合并同一轮连续同类异常提示
        'live_download_status': True, 'log_console_details': False, 'replay_diagnostics': False, 'log_keep_recent_runs': 10},

    # 11 清理：cleanup_temp_after_success=True，在页面通过full后清理确认归属的暂存/重复副本。
    # .partials是接收暂存，.originals是保留原图；失败/取消时需要恢复的内容不会按垃圾删除。
    # original_backup_policy：converted-only仅保留与成品不同的原图（转换后可用来还原）；
    # always始终保留原图备份；never明确丢弃原图（与转换后verify_originals=True不兼容）。
    # 不转换且同字节时Manifest的original指向成品本身；删掉重复备份后不再有独立修复副本。
    # keep_check_cache_after_success=False：成功的完整画廊删冗余校验缓存；中断检查点保留在画廊。
    # 未知文件、哈希不符、未结束改名事务只报告/保留，不递归清空私人文件夹。
    'cleanup': {'cleanup_temp_after_success': True,
     'original_backup_policy': 'converted-only',
     'keep_check_cache_after_success': False},

    # 12 归档。False 只识别普通画廊文件夹，不读取、恢复或删除已有 ZIP。
    'archive': {'make_archive': False},

    # 13 启动：batch_reuse=True复用进程；False保留原逐URL模式。
    'launcher': {'batch_reuse': True},

    # 14 高级：Manifest、标签、页码、来源名与hash长期留在各画廊，移动画廊仍可使用。
    # runtime_enabled控制直接xeH.py的近期记录布局；完整版BAT始终按完整批次保存，避免拆成多轮。
    # auto_update=off保留原自定义脚本行为，不在启动时自动更新源码。
    'advanced': {'sequential_galleries': True, 'runtime_enabled': True, 'auto_update': 'off'},

    # 15 Manifest：长期信息精简后使用XZ压缩；不包含运行统计/文件状态指纹。
    # compression_level：0～9，默认6；更高不保证更小，且压缩内存和耗时可能增加。
    # max_decoded_mib：单份元数据解压/读取上限，避免损坏文件无限膨胀；不是图片预读取预算。
    # 启动原下载流程时自动检查整个下载目录的已有清单；只处理元数据，不额外检查图片。
    # 已精简的跳过，未完成事务延期；完整版BAT逐URL模式一轮只做一次。False仅关闭启动检查。
    'manifest': {'manifest_auto_compact': True, 'manifest_compression_level': 6, 'manifest_max_decoded_mib': 64},

}
