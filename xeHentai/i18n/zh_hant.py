# coding:utf-8

from ..const import *
from ..version import PROJECT, RELEASES

err_msg = {
    ERR_GALLERY_UNAVAILABLE: '站點提示：該畫廊已被移除或目前無法使用',
    ERR_URL_NOT_RECOGNIZED: "網址不夠紳士",
    ERR_CANT_DOWNLOAD_EXH: "需要登錄後才能下載里站",
    ERR_ONLY_VISIBLE_EXH: "這個本子只有里站能看到",
    ERR_GALLERY_REMOVED: "該畫廊已被移除或無法使用",
    ERR_KEY_EXPIRED: "下載鏈接不太正常",
    ERR_NO_PAGEURL_FOUND: "沒有找到頁面鏈接，網站改版了嘛？",
    ERR_CONNECTION_ERROR: "連接有問題？",
    ERR_IP_BANNED: "IP被ban了, 恢復時間: %s",
    ERR_IMAGE_BROKEN: "下載的圖片有貓餅",
    ERR_SCAN_REGEX_FAILED: "網頁解析失敗",
    ERR_QUOTA_EXCEEDED: "配額超限",
    ERR_TASK_NOT_FOUND: "沒有該GUID對應的任務",
    ERR_TASK_LEVEL_UNDEF: "任務過濾等級不存在",
    ERR_DELETE_RUNNING_TASK: "無法刪除運行中的任務",
    ERR_TASK_CANNOT_PAUSE: "這個任務無法被暫停",
    ERR_TASK_CANNOT_RESUME: "這個任務無法被恢復",
    ERR_CANNOT_CREATE_DIR: "無法創建文件夾 %s",
    ERR_CANNOT_MAKE_ARCHIVE: "無法製作壓縮包 %s",
    ERR_NOT_RANGE_FORMAT: "'%s'不符合範圍的格式, 正確的格式為 1-3 或者 5",
    ERR_RPC_PARSE_ERROR: "Parse error.",
    ERR_RPC_INVALID_REQUEST: "Invalid request.",
    ERR_RPC_METHOD_NOT_FOUND: "Method not found.",
    ERR_RPC_INVALID_PARAMS: "Invalid method parameter(s).",
    ERR_RPC_UNAUTHORIZED: "Unauthorized",
    ERR_RPC_EXEC_ERROR: "",
    ERR_SAVE_SESSION_FAILED: "",
}

ERR_NOMSG = "未指定的錯誤，錯誤號 %d"

XEH_OPT_DESC = "xeHentai"
XEH_OPT_EPILOG = "命令列參數優先於所選設定檔。 " + PROJECT + "/issues"
CLI_DEFAULT = '（內建值 {}）'
CLI_HELP = {
    '啟動與輸入': {
        'url': '畫廊連結，可給多個。與連結檔案合並。',
        '--help': '顯示分組說明並結束。',
        '--version': '顯示版本、構建及執行環境。',
        '--config': '指定受信任的 Python 設定檔案。',
        '--show-config': '顯示本次設定和來源，不發請求。輸出可能含私人路徑。',
        '--dir': '下載根目錄，也用於離線操作。',
        '--finished-dir': '已看完目錄，已有畫廊原位檢查和升級。',
        '--pending-delete-dir': '待刪除目錄，依畫廊 ID 略過，不刪除檔案。',
        '--urls-file': '讀取 UTF-8 連結清單，忽略空行和以 # 開頭的行。',
        '--no-urls-file': '忽略設定的連結檔案，保留命令列連結。',
        '--cookie-file': '從本機檔案讀取 Cookie，避免在命令列暴露憑據。',
        '--cookie': '直接傳入 Cookie，優先於檔案。注意命令歷史。',
        '--username': '使用者名稱。沒有有效登入時與 --key 一起使用。',
        '--key': '登入密碼。命令列可見，建議改用 --cookie-file。',
        '--interactive': '互動輸入連結及下載設定。背景模式會忽略它。',
        '--daemon': '僅 POSIX，派生背景程序。',
        '--download-range': '頁碼從 1 開始，包含兩端。例 5-10,15。',
        '--archive': '成功後生成 ZIP，符合清理條件時移除畫廊目錄。',
    },
    '圖片來源與升級': {
        '--download-quality': '選擇標準圖、優先原圖、僅原圖或按大小選擇。original-only 需啟用驗證，個別策略只能繼承或優先原圖。',
        '--download-ori': '兼容開關，相當於優先原圖。',
        '--resampled-image-policy': '為已識別的縮放圖選擇策略，inherit 沿用總策略。',
        '--reencoded-image-policy': '為同尺寸轉碼版選擇策略，accept-standard 接受站點轉碼。',
        '--existing-image-upgrade': '既有圖片升級策略。需啟用來源選擇和 --quality-metadata-check True。force 仍保留已確認的原圖。',
        '--quality-metadata-check': '允許為既有圖片查詢來源資訊，配合升級策略。',
        '--quality-metadata-threads': '並發查詢圖片來源的執行緒數。',
        '--quality-check-lookahead': '畫質檢查可提前準備的頁數。',
        '--quality-recheck-days': '畫質證據需要重新核對前的有效天數。',
        '--background-quality-check': '允許背景預檢查查詢圖片來源，可能增加網頁請求。',
        '--allow-preview-fallback': '條件允許時，缺頁可退回到展示圖，不降級既有圖片。',
        '--keep-previous-image': '升級成功後仍保留替換前的圖片。',
        '--max-upgrade-images-per-run': '每輪嘗試升級的既有頁數上限，失敗也計入。可填 unlimited。',
        '--max-upgrade-mib-per-run': '既有頁升級的內容預算，單位 MiB，不限制補缺。可填 unlimited。',
        '--max-quality-checks-per-run': '每輪既有圖片來源查詢上限，不含畫廊索引。可填 unlimited。',
        '--continue-quality-check-after-budget': '升級預算耗盡後繼續核對來源，仍受查詢預算限制。',
        '--original-quota-policy': '原圖配額耗盡後暫停升級或停止後續請求。',
        '--image-format': '本機保存格式。original 保留收到的檔案編碼。',
        '--image-quality': '僅在實際轉成 JPEG 時使用，1 到 100。original、PNG 和無損 WebP 不使用。',
    },
    '代理伺服器、重試與站點等待': {
        '--proxy': '指定代理伺服器，可重複。用本次清單替換設定的代理伺服器清單。',
        '--proxy-image': '讓網頁和圖片都使用代理伺服器。僅圖片模式優先。',
        '--proxy-image-only': '僅圖片網址走代理伺服器，網站頁面直接連線。',
        '--thread': '並行下載圖片的執行緒數，與驗證核心數分開。',
        '--timeout': '圖片請求超時秒數，不是整本的時間上限。',
        '--low-speed-threshold': '低速觀察閾值，單位 KiB/s。持續收到資料時可繼續。',
        '--force': '舊流程將配額錯誤加入 ignored_errors，不會增加網站配額。',
        '--request-rate-limit-enabled': '啟用請求間隔控制。站點強制等待另行處理。',
        '--share-request-rate-limit': '前景和背景共用請求間隔。關閉後分開計時，仍遵守網站暫停。',
        '--quality-request-interval': '共用請求起始間隔，單位為秒，可用小數。並行傳輸可重疊。',
        '--quality-adaptive-rate': '依異常和恢復調整間隔。啟用時起始間隔須介於上下限之間。',
        '--quality-request-min-interval': '自適應間隔下限，單位秒。',
        '--quality-request-max-interval': '自適應間隔上限，單位秒。',
        '--adaptive-recovery-mode': '驗證恢復後立即重置或逐步減小自適應間隔。',
        '--auto-resume-after-site-limit': '站點等待結束後自動嘗試恢復。',
        '--site-limit-extra-wait-seconds': '在站點提示的等待時間之外追加的秒數。',
        '--site-limit-default-wait-seconds': '適用的站點限制未給出時長時使用的秒數。',
        '--site-limit-max-resume-attempts': '站點限制後自動嘗試恢復的上限。',
    },
    '目錄、頁序與路徑長度': {
        '--jpn-title': '優先日文標題。關閉時優先英文或羅馬字標題。',
        '--gallery-name': '目錄模板，例如 {title} 或 {title_enriched} {compact_meta}。',
        '--gallery-name-conflict': '目錄重名時停止或追加畫廊 ID。',
        '--name-list-separator': '多個作者或標籤之間的分隔符。',
        '--name-max-values': '每個清單字段最多顯示幾項。0 表示不限制。',
        '--name-aliases-file': '名稱替換規則的 JSON 檔案。',
        '--name-truncate': '按長度預算縮短過長名稱。',
        '--name-truncate-mode': '保留前綴或優先保留畫廊 ID。',
        '--dir-name-max-utf8-bytes': '單級畫廊目錄名稱的 UTF-8 位元組上限。',
        '--smb-dir-name-max-utf8-bytes': 'SMB 目錄名稱單獨限制。None 沿用通用上限。',
        '--directory-name-auto-retry': '創建目錄遇到長度問題時縮短名稱再試。',
        '--file-name-max-utf8-bytes': '單個圖片檔案名的 UTF-8 位元組上限。',
        '--path-max-utf16-units': '完整路徑的 UTF-16 程式碼單元上限。',
        '--rename-ori': '舊開關，選擇原檔案名或頁碼。明確的命名模式優先。',
        '--image-name-mode': '頁碼、原檔名或 ID 加補零頁碼和原檔名。指定時優先於 -r，需啟用驗證。',
        '--image-index-width': '頁碼最小位數，1 到 18。例如 6 表示 000001。',
        '--check-image-names': '下載前核對既有檔案與畫廊頁碼的映射。',
        '--rename-existing-images': '允許在命名檢查開啟時遷移已驗證的舊檔案名。',
    },
    '本機驗證與資源': {
        '--verify-images': '指定圖片命名模式、檢查舊檔名和嚴格原圖均需啟用驗證。',
        '--verify-level': 'full 解碼並驗證，hash 比對摘要，quick 快速篩查。',
        '--verify-originals': '同時核驗保留的原始檔副本。',
        '--verify-mode': '串行或並行驗證。',
        '--verify-cores': '邏輯 CPU 數量，串行要求 1。',
        '--verify-cpu-list': '指定可用邏輯 CPU 編號，如 0,2。數量須匹配。',
        '--verify-io-threads': '平行讀圖執行緒數，1 到 64。',
        '--verify-prefetch-mib': '壓縮圖片預讀記憶體，1 到 4096 MiB，不含解碼記憶體。',
        '--verify-pipeline': '並行驗證時重疊檔案讀取和解碼。',
        '--verify-scheduler': 'adaptive 共享滾動調度，legacy 使用獨占批次。',
        '--verify-background-share-percent': '前背景都有工作時的背景目標比例，0 到 100。',
        '--verify-workload-aware': '交錯安排耗時較長和較短的驗證工作。',
        '--verify-memory-pressure-guard': '可用記憶體不足時收緊預讀和解碼並發。',
        '--show-verification-resources': '在驗證進度中展示資源使用情況。',
        '--show-animation-progress': '顯示動畫已解碼的幀數。',
    },
    '多連結與背景預檢查': {
        '--sequential-galleries': '按連結順序處理前臺畫廊。',
        '--background-precheck-enabled': '需 verify_images=True 且同一程序有多個畫廊。逐連結 BAT 模式不啟用。',
        '--background-precheck-lookahead': '預先檢查圖片的畫廊數，1 到 32。',
        '--background-directory-lookahead': '預先查詢目錄索引的連結數，1 到 128，不讀取圖片。',
        '--background-manifest-lookahead': '預先核對清單的連結數，1 到 64，受目錄預查範圍限制。',
        '--background-metadata-lookahead': '預先查詢畫廊網頁的連結數，1 到 32，受預檢查範圍限制。',
        '--background-independent-local-check': '網頁排隊時允許基於唯一清單做本機只讀檢查。',
        '--background-local-check-during-site-wait': '站點暫停時允許繼續本機只讀檢查。',
        '--background-local-workers': '並行準備的本機畫廊數，1 到 8。',
        '--background-metadata-workers': '背景讀取網頁的執行緒數，1 到 4。',
        '--foreground-precheck-priority': '前臺接管時優先安排當前畫廊。',
        '--background-precheck-log': '獨立背景記錄路徑，不得與前臺記錄或鏡像相同。',
        '--batch-progress': '單程序批次工作按連結列印進度。',
        '--batch-result-file': '將批次結果寫入指定 JSON 檔案，可能包含私人連結。',
    },
    '離線操作與清理': {
        '--check-only': '離線檢查並寫報告。沒有清單可檢查檔案損壞，但無法確認缺頁，檔案均有效時標為 unmapped。',
        '--preview-names': '從本機清單預覽目錄名稱，不讀取圖片。',
        '--preview-image-names': '從本機清單預覽圖片名稱，不改檔案。',
        '--rename-existing': '離線驗證和恢復需 --check-image-names True。新更名還需 --rename-existing-images True。只預覽用 --preview-image-names。',
        '--compact-manifests': '離線精簡畫廊清單，不驗證圖片內容。',
        '--cleanup-existing': '完整驗證後清理受管檔案，建議先加 --dry-run。',
        '--dry-run': '僅預覽清理或清單精簡，不能用來模擬下載。',
        '--gallery-id': '限定清理或精簡的畫廊 ID，可重複。',
        '--clean-temp-after-success': '成功後清理符合條件的暫時檔案。',
        '--cleanup-superseded-images': '允許清理已被有效新檔案取代的副本。',
        '--original-backup-policy': '來源檔案備份策略。轉換格式並驗證來源時不可選 never。',
        '--legacy-cleanup-policy': '歷史殘留策略。complete 在整本通過且滿足保護條件後清理。',
        '--legacy-cleanup-audit': '已核對的 CSV，需同時指定 --cleanup-existing 和 --gallery-id。',
        '--unavailable-gallery-local-policy': '確認失效後跳過、只檢查或只清理已驗證的相同副本。',
        '--cleanup-log-examples': '每類清理提示最多顯示的範例數，0 到 20。',
    },
    '記錄與執行記錄': {
        '--logpath': '指定前景記錄路徑。啟用執行記錄且未指定時使用本輪 foreground.log。',
        '--verbose': '每加一次提高一級記錄詳細程度。',
        '--log-mirror': '將實時記錄另寫一份到指定檔案。',
        '--console-details': '終端顯示更多細節。',
        '--live-download-status': '在互動終端原地刷新下載狀態。',
        '--replay-log': '離線回放歷史警告和錯誤，保留原時間。',
        '--runtime-enabled': '直接執行 CLI 時依輪次儲存記錄。完整版 BAT 一律依輪次儲存。',
        '--runtime-dir': '指定執行記錄根目錄。',
        '--keep-recent-runs': '保留最近已結束的輪數，至少 1。執行中的輪次另計。',
    },
    '本機管理和更新': {
        '--rpc-interface': 'RPC 監聽地址，建議使用 127.0.0.1。',
        '--rpc-port': '指定連接埠啟用 JSON-RPC 和本機管理頁。',
        '--rpc-secret': 'RPC 存取密鑰，建議寫在個人設定中。',
        '--rpc-open-browser': 'RPC 啟動後自動打開管理頁。',
        '--delete-task-files': '刪除工作時也刪除對應下載檔案，謹慎開啟。',
        '--auto-update': 'off 關閉，check 僅提示，download 僅獨立源碼包可自動加載。',
        '--update-beta-channel': '允許檢查預發布版本，仍受更新模式控制。',
    },
}
XEH_OPT_IGNORING_I = "後台模式已忽略 -i 參數"


PS_LOGIN = "當前沒有登陸，要登陸嗎 (y/n)? > "
PS_USERNAME = "輸入用戶名 > "
PS_PASSWD = "輸入密碼   > "
PS_URL = "輸入地址（使用,分割下載多個）> "
PS_PROXY = "輸入代理地址 (可選) > "
PS_DOWNLOAD_ORI = "是否下載原圖（默認%s） (y/n)? > "
PS_RENAME_ORI  = "是否自動重命名（默認%s） (y/n)? > "
PS_MAKE_ARCHIVE = "是否製作zip壓縮包（默認%s） (y/n)? > "
PS_JPN_TITLE = "是否使用日語標題（默認%s） (y/n)? > "
PS_DOWNLOAD_RANGE = "下載範圍, 使用逗號分割多個範圍, 回車下載全部 > "
PS_DOWNLOAD_DIR = "下載目錄 (當前: %s)\n回車確認或輸入新路徑 > "

PROXY_CANDIDATE_CNT = "代理池中有%d個代理"

TASK_PUT_INTO_WAIT = "任務 #%s 已存在, 加入等待隊列"
TASK_ERROR = "任務 #%s 發生錯誤: %s"
TASK_MIGRATE_EXH = "任務 #%s 使用里站地址重新下載"
TASK_TITLE = "任務 #%s 標題 %s"
TASK_WILL_DOWNLOAD_CNT = "任務 #%s 將下載%d個文件，共%d個 "
TASK_START = "任務 #%s 開始"
TASK_FINISHED = "任務 #%s 下載完成"
TASK_START_MAKE_ARCHIVE = "任務 #%s 開始打包"
TASK_MAKE_ARCHIVE_FINISHED = "任務 #%s 打包完成，保存在: %s, 用時%.1f秒"
TASK_STOP_QUOTA_EXCEEDED = "任務 #%s 配額超限"
TASK_STUCK = "任務 #%s 卡住了, 可能是腳本有bug, 或者網絡連接太慢了"
TASK_SLOW = "任務 #%s 有點慢, 可能是圖片太大了，或者網絡連接太慢了; 可以考慮使用代理"
TASK_UNFINISHED = "任務 #%s 剩餘以下圖片未下載: %s"

XEH_STARTED = "xeHentai %s 已啟動"
XEH_LOOP_FINISHED = "程序循環已完成"
XEH_LOGIN_EXHENTAI = "登錄紳士"
XEH_LOGIN_OK = "已成為紳士"
XEH_LOGIN_FAILED = "登入失敗，請核對帳號資訊或更新 User/cookie.txt。"
XEH_LOAD_TASKS_CNT = "從存檔中讀取了%d個任務"
XEH_LOAD_OLD_COOKIE = "從1.x版cookie文件從讀取了登錄信息"
XEH_DAEMON_START = "後台進程已啟動，PID為%d"
XEH_PLATFORM_NO_DAEMON = "後台模式不支持您的系統: %s"
XEH_CLEANUP = "擦乾淨..."
XEH_DOWNLOAD_ORI_NEED_LOGIN = "下載原圖需要登錄"
XEH_FILE_DOWNLOADED = "紳士-{} 已下載圖片 #{} {}"
XEH_RENAME_HAS_ERRORS = "部分圖片重命名失敗:\n%s"
XEH_DOWNLOAD_HAS_ERROR = "紳士-%s 下載圖片 #%s 時出錯: %s, 將在稍後重試"
XEH_SCAN_FAILED = "%s 掃描頁面 %s 失敗: %s"

RPC_STARTED = "RPC伺服器監聽在 %s:%d"
RPC_TOO_OPEN = "RPC伺服器監聽在公網IP (%s)，為了安全起見應該設置rpc_secret"
RPC_CANNOT_BIND = "RPC伺服器無法啟動：%s"
RPC_WEBUI_PATH = "本機管理頁面 %s"

SESSION_LOAD_EXCEPTION = "讀取存檔時遇到錯誤: %s"
SESSION_WRITE_EXCEPTION = "寫入存檔時遇到錯誤: %s"

THREAD = "紳士"
THREAD_MAY_BECOME_ZOMBIE = "紳士-%s 可能變成了喪屍"
THREAD_SWEEP_OUT = "紳士-%s 掛了, 不再理它"
THREAD_SPEED_TOO_LOW = "紳士-%s 下載速度只有 %s/s, 低於 %s/s, 將在稍後重試"

QUEUE = "隊列"


UPDATE_CHANNEL = "更新渠道為: %s"
UPDATE_DEV_CHANNEL = "測試版"
UPDATE_RELEASE_CHANNEL = "正式版"
UPDATE_FAILED = "更新時遇到錯誤: %s"
UPDATE_COMPLETE = "更新完成，請重新啟動程序應用更新"
UPDATE_NO_UPDATE = "沒有可用更新"
UPDATE_AVAILABLE = "發現可用的更新: 發布於 %s \"%s\" (%s)"
UPDATE_DOWNLOAD_MANUALLY = "可以從 " + RELEASES + " 下載更新"

EXH_GALLERY_UNAVAILABLE = '里站返回 HTTP 404：該畫廊已被移除或無法使用'
