# coding:utf-8

from ..const import *
from ..version import PROJECT, RELEASES

err_msg = {
    ERR_GALLERY_UNAVAILABLE: '站点提示：该画廊已被移除或当前不可用',
    ERR_URL_NOT_RECOGNIZED: "网址不够绅士",
    ERR_CANT_DOWNLOAD_EXH: "需要登录后才能下载里站",
    ERR_ONLY_VISIBLE_EXH: "这个本子只有里站能看到",
    ERR_GALLERY_REMOVED: "该画廊已被移除或不可用",
    ERR_KEY_EXPIRED: "下载链接不太正常",
    ERR_NO_PAGEURL_FOUND: "没有找到页面链接，网站改版了嘛？",
    ERR_CONNECTION_ERROR: "连接有问题？",
    ERR_IP_BANNED: "IP被ban了, 恢复时间: %s",
    ERR_IMAGE_BROKEN: "下载的图片有猫饼",
    ERR_SCAN_REGEX_FAILED: "网页解析失败",
    ERR_QUOTA_EXCEEDED: "配额超限",
    ERR_TASK_NOT_FOUND: "没有该GUID对应的任务",
    ERR_TASK_LEVEL_UNDEF: "任务过滤等级不存在",
    ERR_DELETE_RUNNING_TASK: "无法删除运行中的任务",
    ERR_TASK_CANNOT_PAUSE: "这个任务无法被暂停",
    ERR_TASK_CANNOT_RESUME: "这个任务无法被恢复",
    ERR_CANNOT_CREATE_DIR: "无法创建文件夹 %s",
    ERR_CANNOT_MAKE_ARCHIVE: "无法制作压缩包 %s",
    ERR_NOT_RANGE_FORMAT: "'%s'不符合范围的格式, 正确的格式为 1-3 或者 5",
    ERR_RPC_PARSE_ERROR: "Parse error.",
    ERR_RPC_INVALID_REQUEST: "Invalid request.",
    ERR_RPC_METHOD_NOT_FOUND: "Method not found.",
    ERR_RPC_INVALID_PARAMS: "Invalid method parameter(s).",
    ERR_RPC_UNAUTHORIZED: "Unauthorized",
    ERR_RPC_EXEC_ERROR: "",
    ERR_SAVE_SESSION_FAILED: "",
}

ERR_NOMSG = "未指定的错误，错误号 %d"

XEH_OPT_DESC = "xeHentai"
XEH_OPT_EPILOG = "命令行参数优先于所选配置文件。 " + PROJECT + "/issues"
CLI_DEFAULT = '（内置值 {}）'
CLI_HELP = {
    '启动与输入': {
        'url': '画廊链接，可给多个。与链接文件合并。',
        '--help': '显示分组帮助并退出。',
        '--version': '显示版本、构建及运行环境。',
        '--config': '指定受信任的 Python 配置文件。',
        '--show-config': '显示本次配置和来源，不发请求。输出可能含私人路径。',
        '--dir': '下载根目录，也用于离线操作。',
        '--finished-dir': '已看完目录，已有画廊原位检查和升级。',
        '--pending-delete-dir': '待删除目录，按画廊 ID 跳过，不删除文件。',
        '--urls-file': '读取 UTF-8 链接列表，忽略空行和以 # 开头的行。',
        '--no-urls-file': '忽略配置的链接文件，保留命令行链接。',
        '--cookie-file': '从本地文件读取 Cookie，避免在命令行暴露凭据。',
        '--cookie': '直接传入 Cookie，优先于文件。注意命令历史。',
        '--username': '用户名。没有有效登录时与 --key 一起使用。',
        '--key': '登录密码。命令行可见，建议改用 --cookie-file。',
        '--interactive': '交互输入链接及下载设置。后台模式会忽略它。',
        '--daemon': '仅 POSIX，派生后台进程。',
        '--download-range': '页码从 1 开始，包含两端。例 5-10,15。',
        '--archive': '成功后生成 ZIP，符合清理条件时移除画廊目录。',
    },
    '图片来源与升级': {
        '--download-quality': '选择标准图、优先原图、仅原图或按大小选择。original-only 需启用校验，分项策略只能继承或优先原图。',
        '--download-ori': '兼容开关，相当于优先原图。',
        '--resampled-image-policy': '为已识别的缩放图选择策略，inherit 沿用总策略。',
        '--reencoded-image-policy': '为同尺寸转码版选择策略，accept-standard 接受站点转码。',
        '--existing-image-upgrade': '已有图片升级策略。需启用来源选择与 --quality-metadata-check True。force 仍保留已确认的原图。',
        '--quality-metadata-check': '允许为已有图片查询来源信息，配合升级策略。',
        '--quality-metadata-threads': '并发查询图片来源的线程数。',
        '--quality-check-lookahead': '画质检查可提前准备的页数。',
        '--quality-recheck-days': '画质证据需要重新核对前的有效天数。',
        '--background-quality-check': '允许后台预检查查询图片来源，可能增加网页请求。',
        '--allow-preview-fallback': '条件允许时，缺页可回退到展示图，不降级已有图片。',
        '--keep-previous-image': '升级成功后仍保留替换前的图片。',
        '--max-upgrade-images-per-run': '每轮尝试升级的已有页数上限，失败也占名额。可填 unlimited。',
        '--max-upgrade-mib-per-run': '已有页升级的正文预算，单位 MiB，不限制补缺。可填 unlimited。',
        '--max-quality-checks-per-run': '每轮已有图片来源查询上限，不含画廊索引。可填 unlimited。',
        '--continue-quality-check-after-budget': '升级预算耗尽后继续核对来源，仍受查询预算限制。',
        '--original-quota-policy': '原图配额耗尽后暂停升级或停止后续请求。',
        '--image-format': '本地保存格式。original 保留收到的文件编码。',
        '--image-quality': '仅在实际转码为 JPEG 时使用，1 到 100。original、PNG 和无损 WebP 不使用。',
    },
    '代理、重试与站点等待': {
        '--proxy': '指定代理，可重复。用本次列表替换配置的代理列表。',
        '--proxy-image': '让网页和图片都使用代理。仅图片模式优先。',
        '--proxy-image-only': '只代理图片地址，不代理站点网页。',
        '--thread': '并行下载图片的线程数，与校验核心数分开。',
        '--timeout': '图片请求超时秒数，不是整本的时间上限。',
        '--low-speed-threshold': '低速观察阈值，单位 KiB/s。持续收到数据时可继续。',
        '--force': '旧流程将配额错误加入 ignored_errors，不会增加站点配额。',
        '--request-rate-limit-enabled': '启用请求间隔控制。站点强制等待另行处理。',
        '--share-request-rate-limit': '前后台共用请求间隔。关闭后分开计时，仍遵守站点暂停。',
        '--quality-request-interval': '统一请求起始间隔，单位秒，可用小数。并发传输可以重叠。',
        '--quality-adaptive-rate': '按异常和恢复调整间隔。开启时起始间隔须在最小值与最大值之间。',
        '--quality-request-min-interval': '自适应间隔下限，单位秒。',
        '--quality-request-max-interval': '自适应间隔上限，单位秒。',
        '--adaptive-recovery-mode': '验证恢复后立即重置或逐步减小自适应间隔。',
        '--auto-resume-after-site-limit': '站点等待结束后自动尝试恢复。',
        '--site-limit-extra-wait-seconds': '在站点提示的等待时间之外追加的秒数。',
        '--site-limit-default-wait-seconds': '适用的站点限制未给出时长时使用的秒数。',
        '--site-limit-max-resume-attempts': '站点限制后自动尝试恢复的上限。',
    },
    '目录、页序与路径长度': {
        '--jpn-title': '优先日文标题。关闭时优先英文或罗马字标题。',
        '--gallery-name': '目录模板，例如 {title} 或 {title_enriched} {compact_meta}。',
        '--gallery-name-conflict': '目录重名时停止或追加画廊 ID。',
        '--name-list-separator': '多个作者或标签之间的分隔符。',
        '--name-max-values': '每个列表字段最多显示几项。0 表示不限制。',
        '--name-aliases-file': '名称替换规则的 JSON 文件。',
        '--name-truncate': '按长度预算缩短过长名称。',
        '--name-truncate-mode': '保留前缀或优先保留画廊 ID。',
        '--dir-name-max-utf8-bytes': '单级画廊目录名的 UTF-8 字节上限。',
        '--smb-dir-name-max-utf8-bytes': 'SMB 目录名单独限制。None 沿用通用上限。',
        '--directory-name-auto-retry': '创建目录遇到长度问题时缩短名称再试。',
        '--file-name-max-utf8-bytes': '单个图片文件名的 UTF-8 字节上限。',
        '--path-max-utf16-units': '完整路径的 UTF-16 代码单元上限。',
        '--rename-ori': '旧开关，选择原文件名或页码。明确的命名模式优先。',
        '--image-name-mode': '页码、原名或 ID 加补零页码和原名。已指定时优先于 -r，需启用校验。',
        '--image-index-width': '页码最小位数，1 到 18。例如 6 表示 000001。',
        '--check-image-names': '下载前核对已有文件与画廊页码的映射。',
        '--rename-existing-images': '允许在命名检查开启时迁移已验证的旧文件名。',
    },
    '本地校验与资源': {
        '--verify-images': '明确指定图片命名模式、检查旧文件名和严格原图均需要开启校验。',
        '--verify-level': 'full 解码并校验，hash 比对摘要，quick 快速筛查。',
        '--verify-originals': '同时核验保留的源文件副本。',
        '--verify-mode': '串行或并行校验。',
        '--verify-cores': '逻辑 CPU 数量，串行要求 1。',
        '--verify-cpu-list': '指定可用逻辑 CPU 编号，如 0,2。数量须匹配。',
        '--verify-io-threads': '并行读图线程数，1 到 64。',
        '--verify-prefetch-mib': '压缩图片预读内存，1 到 4096 MiB，不含解码内存。',
        '--verify-pipeline': '并行校验时重叠文件读取和解码。',
        '--verify-scheduler': 'adaptive 共享滚动调度，legacy 使用独占批次。',
        '--verify-background-share-percent': '前后台都有工作时的后台目标比例，0 到 100。',
        '--verify-workload-aware': '交错安排耗时较长和较短的校验任务。',
        '--verify-memory-pressure-guard': '可用内存不足时收紧预读和解码并发。',
        '--show-verification-resources': '在校验进度中展示资源使用情况。',
        '--show-animation-progress': '显示动画已解码的帧数。',
    },
    '多链接与后台预检查': {
        '--sequential-galleries': '按链接顺序处理前台画廊。',
        '--background-precheck-enabled': '需 verify_images=True 且同一进程有多个画廊。逐链接 BAT 模式不启用。',
        '--background-precheck-lookahead': '提前检查图片的画廊窗口，1 到 32。',
        '--background-directory-lookahead': '提前查询目录索引的链接数，1 到 128，不读图片。',
        '--background-manifest-lookahead': '提前核对清单的链接数，1 到 64，受目录窗口限制。',
        '--background-metadata-lookahead': '提前查询画廊网页的链接数，1 到 32，受预检查窗口限制。',
        '--background-independent-local-check': '网页排队时允许基于唯一清单做本地只读检查。',
        '--background-local-check-during-site-wait': '站点暂停时允许继续本地只读检查。',
        '--background-local-workers': '并行准备的本地画廊数，1 到 8。',
        '--background-metadata-workers': '后台读取网页的线程数，1 到 4。',
        '--foreground-precheck-priority': '前台接管时优先安排当前画廊。',
        '--background-precheck-log': '独立后台日志路径，不得与前台日志或镜像相同。',
        '--batch-progress': '单进程批量任务按链接打印进度。',
        '--batch-result-file': '将批次结果写入指定 JSON 文件，可能包含私人链接。',
    },
    '离线操作与清理': {
        '--check-only': '离线检查并写报告。无清单的目录可查文件损坏，但不能确认缺页，文件均有效时标记 unmapped。',
        '--preview-names': '从本地清单预览目录名，不读取图片。',
        '--preview-image-names': '从本地清单预览图片名，不改文件。',
        '--rename-existing': '离线校验和恢复需 --check-image-names True。新改名还需 --rename-existing-images True。只预览用 --preview-image-names。',
        '--compact-manifests': '离线精简画廊清单，不验证图片内容。',
        '--cleanup-existing': '完整校验后清理受管文件，建议先加 --dry-run。',
        '--dry-run': '仅预览清理或清单精简，不能用来模拟下载。',
        '--gallery-id': '限定清理或精简的画廊 ID，可重复。',
        '--clean-temp-after-success': '成功后清理符合条件的临时文件。',
        '--cleanup-superseded-images': '允许清理已被有效新文件取代的副本。',
        '--original-backup-policy': '源文件备份策略。转换格式并核验源文件时不能选 never。',
        '--legacy-cleanup-policy': '历史残留策略。complete 在整本通过且满足保护条件后清理。',
        '--legacy-cleanup-audit': '已核对的 CSV，需同时指定 --cleanup-existing 和 --gallery-id。',
        '--unavailable-gallery-local-policy': '确认失效后跳过、只检查或只清理已验证的相同副本。',
        '--cleanup-log-examples': '每类清理提示最多显示的示例数，0 到 20。',
    },
    '日志与运行记录': {
        '--logpath': '指定前台日志路径。启用运行记录且未指定时使用本轮 foreground.log。',
        '--verbose': '每加一次提高一级日志详细程度。',
        '--log-mirror': '将实时日志另写一份到指定文件。',
        '--console-details': '终端显示更多细节。',
        '--live-download-status': '在交互终端原地刷新下载状态。',
        '--replay-log': '离线回放历史警告和错误，保留原时间。',
        '--runtime-enabled': '直接运行 CLI 时按轮保存记录。完整版 BAT 始终按轮保存。',
        '--runtime-dir': '指定运行记录根目录。',
        '--keep-recent-runs': '保留最近已结束的轮数，至少 1。活跃轮次另计。',
    },
    '本地管理和更新': {
        '--rpc-interface': 'RPC 监听地址，建议使用 127.0.0.1。',
        '--rpc-port': '指定端口启用 JSON-RPC 和本地管理页。',
        '--rpc-secret': 'RPC 访问密钥，建议写在个人配置中。',
        '--rpc-open-browser': 'RPC 启动后自动打开管理页。',
        '--delete-task-files': '删除任务时也删除对应下载文件，谨慎开启。',
        '--auto-update': 'off 关闭，check 仅提示，download 仅独立源码包可自动加载。',
        '--update-beta-channel': '允许检查预发布版本，仍受更新模式控制。',
    },
}
XEH_OPT_IGNORING_I = "后台模式已忽略 -i 参数"


PS_LOGIN = "当前没有登陆，要登陆吗 (y/n)? > "
PS_USERNAME = "输入用户名 > "
PS_PASSWD = "输入密码   > "
PS_URL = "输入地址（使用,分割下载多个）> "
PS_PROXY = "输入代理地址 (可选) > "
PS_DOWNLOAD_ORI = "是否下载原图（默认%s） (y/n)? > "
PS_RENAME_ORI  = "是否自动重命名（默认%s） (y/n)? > "
PS_MAKE_ARCHIVE = "是否制作zip压缩包（默认%s） (y/n)? > "
PS_JPN_TITLE = "是否使用日语标题（默认%s） (y/n)? > "
PS_DOWNLOAD_RANGE = "下载范围, 使用逗号分割多个范围, 回车下载全部 > "
PS_DOWNLOAD_DIR = "下载目录 (当前: %s)\n回车确认或输入新路径 > "

PROXY_CANDIDATE_CNT = "代理池中有%d个代理"

TASK_PUT_INTO_WAIT = "任务 #%s 已存在, 加入等待队列"
TASK_ERROR = "任务 #%s 发生错误: %s"
TASK_MIGRATE_EXH = "任务 #%s 使用里站地址重新下载"
TASK_TITLE = "任务 #%s 标题 %s"
TASK_WILL_DOWNLOAD_CNT = "任务 #%s 将下载%d个文件，共%d个 "
TASK_START = "任务 #%s 开始"
TASK_FINISHED = "任务 #%s 下载完成"
TASK_START_MAKE_ARCHIVE = "任务 #%s 开始打包"
TASK_MAKE_ARCHIVE_FINISHED = "任务 #%s 打包完成，保存在: %s, 用时%.1f秒"
TASK_STOP_QUOTA_EXCEEDED = "任务 #%s 配额超限"
TASK_STUCK = "任务 #%s 卡住了, 可能是脚本有bug, 或者网络连接太慢了"
TASK_SLOW = "任务 #%s 有点慢, 可能是图片太大了，或者网络连接太慢了; 可以考虑使用代理"
TASK_UNFINISHED = "任务 #%s 剩余以下图片未下载: %s"

XEH_STARTED = "xeHentai %s 已启动"
XEH_LOOP_FINISHED = "程序循环已完成"
XEH_LOGIN_EXHENTAI = "登录绅士"
XEH_LOGIN_OK = "已成为绅士"
XEH_LOGIN_FAILED = "登录失败，请核对账号信息或更新 User/cookie.txt。"
XEH_LOAD_TASKS_CNT = "从存档中读取了%d个任务"
XEH_LOAD_OLD_COOKIE = "从1.x版cookie文件从读取了登录信息"
XEH_DAEMON_START = "后台进程已启动，PID为%d"
XEH_PLATFORM_NO_DAEMON = "后台模式不支持您的系统: %s"
XEH_CLEANUP = "擦干净..."
XEH_DOWNLOAD_ORI_NEED_LOGIN = "下载原图需要登录"
XEH_FILE_DOWNLOADED = "绅士-{} 已下载图片 #{} {}"
XEH_RENAME_HAS_ERRORS = "部分图片重命名失败:\n%s"
XEH_DOWNLOAD_HAS_ERROR = "绅士-%s 下载图片 #%s 时出错: %s, 将在稍后重试"
XEH_SCAN_FAILED = "%s 扫描页面 %s 失败: %s"

RPC_STARTED = "RPC服务器监听在 %s:%d"
RPC_TOO_OPEN = "RPC服务器监听在公网IP (%s)，为了安全起见应该设置rpc_secret"
RPC_CANNOT_BIND = "RPC服务器无法启动：%s"
RPC_WEBUI_PATH = "本地管理页面 %s"

SESSION_LOAD_EXCEPTION = "读取存档时遇到错误: %s"
SESSION_WRITE_EXCEPTION = "写入存档时遇到错误: %s"

THREAD = "绅士"
THREAD_MAY_BECOME_ZOMBIE = "绅士-%s 可能变成了丧尸"
THREAD_SWEEP_OUT = "绅士-%s 挂了, 不再理它"
THREAD_SPEED_TOO_LOW = "绅士-%s 下载速度只有 %s/s, 低于 %s/s, 将在稍后重试"

QUEUE = "队列"


UPDATE_CHANNEL = "更新渠道为: %s"
UPDATE_DEV_CHANNEL = "测试版"
UPDATE_RELEASE_CHANNEL = "正式版"
UPDATE_FAILED = "更新时遇到错误: %s"
UPDATE_COMPLETE = "更新完成，请重新启动程序应用更新"
UPDATE_NO_UPDATE = "没有可用更新"
UPDATE_AVAILABLE = "发现可用的更新: 发布于 %s \"%s\" (%s)"
UPDATE_DOWNLOAD_MANUALLY = "可以从 " + RELEASES + " 下载更新"

EXH_GALLERY_UNAVAILABLE = '里站返回 HTTP 404：该画廊已被移除或不可用'
