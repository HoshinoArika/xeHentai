# coding:utf-8
"""项目默认配置：业务默认值的唯一来源。日常请编辑程序根目录 config.py。

CONFIG 按功能分类；底部的平铺属性仅为兼容原 API 自动生成，没有第二套值。
"""
CONFIG = {
    # 01 路径
    'paths': {'dir': '.',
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
    'network': {'proxy': [],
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
    'quality': {
        'download_quality': 'standard',
        'existing_image_upgrade': 'off',
        'quality_metadata_check': False,
        'quality_metadata_threads': 2,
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
     'verify_auto_parallel_core_limit': 4,
     'verify_auto_io_thread_limit': 8,
     'verify_progress_interval_seconds': 5.0,
     'verify_checkpoint_interval_seconds': 5.0},

    # 09 后台预检查
    'background_precheck': {'background_precheck_enabled': False,
     'background_precheck_lookahead': 3,
     'background_precheck_log': None,
     'background_metadata_ttl_seconds': 300.0,
     'background_request_retries': 1,
     'background_timeout_seconds': 10},

    # 10 日志与近期报告
    'logging': {'log_path': 'eh.log',
     'log_mirror': None,
     'log_console_details': False,
     'live_download_status': True,
     'log_verbose': 2,
     'log_keep_recent_runs': 10,
     'replay_diagnostics': False},

    # 11 临时文件清理
    'cleanup': {'cleanup_temp_after_success': False,
     'original_backup_policy': 'converted-only',
     'keep_check_cache_after_success': False},

    # 12 ZIP归档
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
     'auto_update': 'download',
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
