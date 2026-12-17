# coding:utf-8

from ..const import *
from ..version import PROJECT, RELEASES

err_msg = {
    ERR_GALLERY_UNAVAILABLE: 'The gallery page reports that it has been removed or is currently unavailable',
    ERR_URL_NOT_RECOGNIZED: "url not recognized",
    ERR_CANT_DOWNLOAD_EXH: "can't download exhentai.org without login",
    ERR_ONLY_VISIBLE_EXH: "this gallery is only visible in exhentai.org",
    ERR_GALLERY_REMOVED: "this gallery has been removed or is unavailable",
    ERR_KEY_EXPIRED: "image url is expired",
    ERR_NO_PAGEURL_FOUND: "no page url found, change of site structure?",
    ERR_CONNECTION_ERROR: "a connection problem occurs",
    ERR_IP_BANNED: "IP has been banned, retry in %s",
    ERR_IMAGE_BROKEN: "downloaded image is broken",
    ERR_SCAN_REGEX_FAILED: "page parsing failed",
    ERR_QUOTA_EXCEEDED: "quota exceeded",
    ERR_TASK_NOT_FOUND: "no such task guid",
    ERR_TASK_LEVEL_UNDEF: "task filter level unknown",
    ERR_DELETE_RUNNING_TASK: "can't delete a running task",
    ERR_TASK_CANNOT_PAUSE: "this task can't be paused",
    ERR_TASK_CANNOT_RESUME: "this task can't be resumed",
    ERR_CANNOT_CREATE_DIR: "can't create directory %s",
    ERR_CANNOT_MAKE_ARCHIVE: "can't make archive %s",
    ERR_NOT_RANGE_FORMAT: "'%s' is not a range format, expecting '1-2' or '3'",
    ERR_RPC_PARSE_ERROR: "Parse error.",
    ERR_RPC_INVALID_REQUEST: "Invalid request.",
    ERR_RPC_METHOD_NOT_FOUND: "Method not found.",
    ERR_RPC_INVALID_PARAMS: "Invalid method parameter(s).",
    ERR_RPC_UNAUTHORIZED: "Unauthorized",
    ERR_RPC_EXEC_ERROR: "",
    ERR_SAVE_SESSION_FAILED: "",
}

ERR_NOMSG = "undefined error message with code %d"

XEH_OPT_DESC = "xeHentai"
XEH_OPT_EPILOG = "Command-line options override the selected profile. " + PROJECT + "/issues"
CLI_DEFAULT = ' (built-in: {})'
CLI_HELP = {
    'Startup and input': {
        'url': 'Gallery URLs, combined with any configured list.',
        '--help': 'Show this reference and exit.',
        '--version': 'Show version, build and runtime.',
        '--config': 'Select a trusted Python profile.',
        '--show-config': 'Print resolved settings and sources offline. Paths may be private.',
        '--dir': 'Download root, also used by offline operations.',
        '--finished-dir': 'Check and upgrade existing galleries in this finished library in place.',
        '--pending-delete-dir': 'Skip gallery IDs in this pending deletion folder. Never deletes files.',
        '--urls-file': 'Read one URL per UTF-8 line. Skip blanks and # comments.',
        '--no-urls-file': 'Ignore the URL file but keep positional URLs.',
        '--cookie-file': 'Read a Cookie from a file to keep it out of command history.',
        '--cookie': 'Inline Cookie overrides the file. Beware of shell history.',
        '--username': 'Username for login with --key if not already signed in.',
        '--key': 'Login password, visible in process arguments. Prefer --cookie-file.',
        '--interactive': 'Prompt for URLs and settings. Ignored in daemon mode.',
        '--daemon': 'Fork a background process on POSIX only.',
        '--download-range': 'One-based inclusive ranges, e.g. 5-10,15.',
        '--archive': 'Create ZIP on success and remove the gallery folder when safe.',
    },
    'Source selection and upgrades': {
        '--download-quality': 'Select display copies, originals or a size preference. original-only requires verification and only accepts inherit or prefer-original overrides.',
        '--download-ori': 'Legacy shorthand for preferring originals.',
        '--resampled-image-policy': 'Override the source policy for resized images. inherit uses the main policy.',
        '--reencoded-image-policy': "Policy for same-size re-encodes. accept-standard accepts the site's copy.",
        '--existing-image-upgrade': 'Upgrades need an active source policy and --quality-metadata-check True. Even force preserves confirmed originals.',
        '--quality-metadata-check': 'Allow source checks for existing images when upgrades are enabled.',
        '--quality-metadata-threads': 'Parallel image metadata queries.',
        '--quality-check-lookahead': 'How many pages to prepare ahead for source checks.',
        '--quality-recheck-days': 'Age in days before eligible source records are rechecked.',
        '--background-quality-check': 'Allow background metadata checks, which can add web requests.',
        '--allow-preview-fallback': 'Allow display copies for missing pages when permitted. Never downgrade existing files.',
        '--keep-previous-image': 'Keep the previous file after an upgrade.',
        '--max-upgrade-images-per-run': 'Limit existing pages attempted per run, including failed upgrades. Accepts unlimited.',
        '--max-upgrade-mib-per-run': 'Payload budget in MiB for upgrades, excluding missing pages. Accepts unlimited.',
        '--max-quality-checks-per-run': 'Limit source checks for existing images per run, excluding gallery indexes. Accepts unlimited.',
        '--continue-quality-check-after-budget': 'Keep checking after the upgrade budget is exhausted, within the check budget.',
        '--original-quota-policy': 'Pause upgrades or stop further requests when original quota runs out.',
        '--image-format': 'Local output format. original preserves the received encoding.',
        '--image-quality': 'Quality from 1 to 100 only when encoding JPEG. Unused for original, PNG and lossless WebP.',
    },
    'Proxies, retry and site waits': {
        '--proxy': 'Repeat for multiple proxies. Replaces the configured list.',
        '--proxy-image': 'Proxy pages and images. Image-only mode takes precedence.',
        '--proxy-image-only': 'Proxy image hosts only, leaving site pages direct.',
        '--thread': 'Image download threads, independent of verification workers.',
        '--timeout': 'Image request timeout in seconds, not a gallery deadline.',
        '--low-speed-threshold': 'Slow transfer threshold in KiB/s. Progressing downloads may continue.',
        '--force': 'Add the legacy quota error to ignored_errors. This grants no extra quota.',
        '--request-rate-limit-enabled': 'Pace requests. Explicit site waits are handled separately.',
        '--share-request-rate-limit': 'Share timing across foreground and background. Separate timers still respect site waits.',
        '--quality-request-interval': 'Base interval between paced request starts in seconds. Fractional values are allowed and transfers may overlap.',
        '--quality-adaptive-rate': 'Adjust pacing after errors and recovery. The initial interval must be within the configured bounds when enabled.',
        '--quality-request-min-interval': 'Minimum adaptive interval in seconds.',
        '--quality-request-max-interval': 'Maximum adaptive interval in seconds.',
        '--adaptive-recovery-mode': 'Reset adaptive spacing immediately or gradually after verified recovery.',
        '--auto-resume-after-site-limit': 'Try to resume after the site wait expires.',
        '--site-limit-extra-wait-seconds': 'Safety margin in seconds after a site wait.',
        '--site-limit-default-wait-seconds': 'Fallback duration in seconds for applicable limits without a duration.',
        '--site-limit-max-resume-attempts': 'Maximum automatic recovery attempts after a site limit.',
    },
    'Folders, page order and path lengths': {
        '--jpn-title': 'Prefer the Japanese title. Disable to prefer English or romanized text.',
        '--gallery-name': 'Folder template, e.g. {title} or {title_enriched} {compact_meta}.',
        '--gallery-name-conflict': 'Stop on a folder conflict or append the gallery ID.',
        '--name-list-separator': 'Separator for multiple authors or tags.',
        '--name-max-values': 'Maximum values per list field. Zero means no cap.',
        '--name-aliases-file': 'JSON file of naming aliases.',
        '--name-truncate': 'Shorten names to fit enabled limits.',
        '--name-truncate-mode': 'Keep the prefix or prioritize the gallery ID.',
        '--dir-name-max-utf8-bytes': 'UTF-8 byte limit for a gallery folder name.',
        '--smb-dir-name-max-utf8-bytes': 'SMB folder limit in UTF-8 bytes. None inherits the general cap.',
        '--directory-name-auto-retry': 'Retry with a shorter folder name on path length failures.',
        '--file-name-max-utf8-bytes': 'UTF-8 byte limit per image filename.',
        '--path-max-utf16-units': 'Full path limit in UTF-16 code units.',
        '--rename-ori': 'Legacy choice of original names or page numbers. Explicit naming mode wins.',
        '--image-name-mode': 'Page number, original name or ID plus padded index and original name. Overrides -r and requires verification.',
        '--image-index-width': 'Minimum index width from 1 to 18. A width of 6 gives 000001.',
        '--check-image-names': 'Check existing page-to-file mappings before downloading.',
        '--rename-existing-images': 'Allow verified renames when filename checks are enabled.',
    },
    'Local verification and resources': {
        '--verify-images': 'Required for explicit image naming, filename checks and original-only mode.',
        '--verify-level': 'full includes decoding, hash compares digests, quick screens files.',
        '--verify-originals': 'Also check retained source copies.',
        '--verify-mode': 'Select serial or parallel verification.',
        '--verify-cores': 'Logical CPU count. Serial mode requires 1.',
        '--verify-cpu-list': 'Distinct available CPU IDs such as 0,2. Match the core count.',
        '--verify-io-threads': 'Parallel image reader threads from 1 to 64.',
        '--verify-prefetch-mib': 'RAM for compressed inputs, 1 to 4096 MiB, excluding decoded frames.',
        '--verify-pipeline': 'Overlap file reads with decoding in parallel mode.',
        '--verify-scheduler': 'Use shared rolling scheduling or legacy exclusive batches.',
        '--verify-background-share-percent': 'Target background share when both queues have work, from 0 to 100.',
        '--verify-workload-aware': 'Interleave expensive and lightweight checks.',
        '--verify-memory-pressure-guard': 'Reduce read and decode concurrency under memory pressure.',
        '--show-verification-resources': 'Show worker activity during verification.',
        '--show-animation-progress': 'Report decoded animation frames.',
    },
    'Batch scheduling and background checks': {
        '--sequential-galleries': 'Process foreground galleries in input order.',
        '--background-precheck-enabled': 'Prepare upcoming galleries with verify_images=True and multiple tasks in one process. Disabled in per-URL BAT mode.',
        '--background-precheck-lookahead': 'Look ahead 1 to 32 galleries for image checks.',
        '--background-directory-lookahead': 'Check the folder index for 1 to 128 upcoming links without reading images.',
        '--background-manifest-lookahead': 'Check 1 to 64 upcoming manifest identities within the directory window.',
        '--background-metadata-lookahead': 'Query 1 to 32 upcoming galleries within the precheck window.',
        '--background-independent-local-check': 'Check files from a unique manifest while a page request waits.',
        '--background-local-check-during-site-wait': 'Allow local checks while site requests are paused.',
        '--background-local-workers': 'Local galleries prepared concurrently, from 1 to 8.',
        '--background-metadata-workers': 'Background metadata workers, from 1 to 4.',
        '--foreground-precheck-priority': 'Prioritize the current gallery during handoff.',
        '--background-precheck-log': 'Separate background log path. Keep it distinct from foreground and mirror logs.',
        '--batch-progress': 'Show per-URL progress in one batch process.',
        '--batch-result-file': 'Write a batch JSON summary that may contain private links.',
    },
    'Offline operations and cleanup': {
        '--check-only': 'Verify offline and write reports. Without a manifest, valid loose images yield unmapped. Missing pages cannot be inferred.',
        '--preview-names': 'Preview folder names from manifests without reading images.',
        '--preview-image-names': 'Preview image names from manifests without renaming files.',
        '--rename-existing': 'Offline checks and recovery need --check-image-names True. New renames need --rename-existing-images True. Preview with --preview-image-names.',
        '--compact-manifests': 'Compact manifests offline without inspecting image contents.',
        '--cleanup-existing': 'Clean managed files after full verification. Preview with --dry-run first.',
        '--dry-run': 'Preview cleanup or manifest compaction only. Does not simulate downloads.',
        '--gallery-id': 'Limit cleanup or compaction to a gallery ID. Repeat as needed.',
        '--clean-temp-after-success': 'Clean eligible temporary files after success.',
        '--cleanup-superseded-images': 'Allow cleanup of copies superseded by verified files.',
        '--original-backup-policy': 'Keep all, converted or no source backups. Conversion with source checks excludes never.',
        '--legacy-cleanup-policy': 'Historical file policy. complete requires a verified gallery and safety checks.',
        '--legacy-cleanup-audit': 'Reviewed CSV for --cleanup-existing with --gallery-id.',
        '--unavailable-gallery-local-policy': 'After confirmed removal, skip, check only or clean verified duplicates.',
        '--cleanup-log-examples': 'Examples per cleanup category, from 0 to 20.',
    },
    'Logs and run history': {
        '--logpath': 'Foreground log path. With run history enabled, defaults to foreground.log in the run folder.',
        '--verbose': 'Increase verbosity once per occurrence.',
        '--log-mirror': 'Mirror live records to an additional file.',
        '--console-details': 'Show additional console details.',
        '--live-download-status': 'Refresh one status line in an interactive terminal.',
        '--replay-log': 'Replay historical warnings and errors offline with original timestamps.',
        '--runtime-enabled': 'Group CLI records by run. The full BAT launcher always groups them.',
        '--runtime-dir': 'Set the run history root.',
        '--keep-recent-runs': 'Completed runs to keep, at least 1. Active runs are separate.',
    },
    'Local management and updates': {
        '--rpc-interface': 'RPC bind address. Prefer 127.0.0.1.',
        '--rpc-port': 'Set a port to enable JSON-RPC and the local panel.',
        '--rpc-secret': 'RPC secret. Prefer setting it in a private profile.',
        '--rpc-open-browser': 'Open the local panel when RPC starts.',
        '--delete-task-files': 'Delete downloaded files when removing a task. Use with care.',
        '--auto-update': 'Disable, check only, or stage updates for standalone source releases.',
        '--update-beta-channel': 'Include prereleases when updates are enabled.',
    },
}
XEH_OPT_IGNORING_I = "ignoring -i option in daemon mode"

PS_LOGIN = "login to exhentai (y/n)? > "
PS_USERNAME = "Username > "
PS_PASSWD = "Password > "
PS_URL = "URL (seperate with ,)> "
PS_PROXY = "Proxy (optional) > "
PS_DOWNLOAD_ORI = "Download original (y/n, default:%s)? > "
PS_RENAME_ORI = "Rename to original name (y/n, default:%s)? > "
PS_MAKE_ARCHIVE = "Make archive (y/n, default:%s)? > "
PS_JPN_TITLE = "Use Japanese title (y/n, default:%s)? > "
PS_DOWNLOAD_RANGE = "Download range, press enter to download all > "
PS_DOWNLOAD_DIR = "Download to (default: %s)\npress enter or enter new > "

PROXY_CANDIDATE_CNT = "proxy pool has %d candidates"

TASK_PUT_INTO_WAIT = "task #%s already exists, put into waiting state"
TASK_ERROR = "task #%s error: %s"
TASK_MIGRATE_EXH = "task #%s migrate to exhentai.org"
TASK_TITLE = "task #%s title %s"
TASK_WILL_DOWNLOAD_CNT = "task #%s will download %d/%d files"
TASK_START = "task #%s start"
TASK_FINISHED = "task #%s download finished"
TASK_START_MAKE_ARCHIVE = "task #%s start making archive"
TASK_MAKE_ARCHIVE_FINISHED = "task #%s archive saved at: %s, use %.1fs"
TASK_STOP_QUOTA_EXCEEDED = "task #%s quota exceeded"
TASK_STUCK = "task #%s is stuck, there may be some bugs in xeHentai, or the connection is too slow"
TASK_SLOW = "task #%s is slow, maybe image is too large or connection is too slow, consider use a proxy"
TASK_UNFINISHED = "task #%s remaining these files undownloaded: %s"

XEH_STARTED = "xeHentai %s started."
XEH_LOOP_FINISHED = "application task loop finished"
XEH_LOGIN_EXHENTAI = "login exhentai"
XEH_LOGIN_OK = "login exhentai successfully"
XEH_LOGIN_FAILED = "Login failed. Check your credentials or update User/cookie.txt."
XEH_LOAD_TASKS_CNT = "load %d tasks from saved session"
XEH_LOAD_OLD_COOKIE = "load cookie from legacy cookie file"
XEH_DAEMON_START = "daemon start at PID %d"
XEH_PLATFORM_NO_DAEMON = "daemon mode is not supported on platform: %s"
XEH_CLEANUP = "cleaning up..."
XEH_DOWNLOAD_ORI_NEED_LOGIN = "haven't login, so I won't download original images"
XEH_FILE_DOWNLOADED = "file downloaded by thread-{} #{} {}"
XEH_RENAME_HAS_ERRORS = "some files are not renamed:\n%s"
XEH_DOWNLOAD_HAS_ERROR = "thread-%s retry #%s because of error: %s"
XEH_SCAN_FAILED = "%s scan page %s failed: %s"

RPC_STARTED = "RPC server listening on %s:%d"
RPC_TOO_OPEN = "RPC server is listening on public interface (%s) but no rpc_secret defined, which is not safe"
RPC_CANNOT_BIND = "RPC server can't listen on requested address: %s"
RPC_WEBUI_PATH = "Local Web UI: %s"

SESSION_LOAD_EXCEPTION = "exception occurs when loading saved session: %s"
SESSION_WRITE_EXCEPTION = "exception occurs when writing saved session: %s"

THREAD = "thread"
THREAD_MAY_BECOME_ZOMBIE = "thread-%s may became zombie"
THREAD_SWEEP_OUT = "thread-%s is dead, deref it"
THREAD_SPEED_TOO_LOW = "thread-%s retry because of low download speed: %s/s less than threshold %s/s"

QUEUE = "queue"


UPDATE_CHANNEL = "Update channel is: %s"
UPDATE_DEV_CHANNEL = "dev"
UPDATE_RELEASE_CHANNEL = "release"
UPDATE_FAILED = "Failure when updating program: %s"
UPDATE_COMPLETE = "Update is complete, it will take effect on next run"
UPDATE_NO_UPDATE = "Program is up-to-date"
UPDATE_AVAILABLE = "Update available: %s \"%s\" (%s)"
UPDATE_DOWNLOAD_MANUALLY = "You can download update from " + RELEASES


EXH_GALLERY_UNAVAILABLE = 'ExHentai returned HTTP 404: this gallery has been removed or is unavailable'
