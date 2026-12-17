# xeHentai

[![離線回歸狀態](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml) · [本專案發布頁](https://github.com/HoshinoArika/xeHentai/releases)

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

**xeHentai 是用於 E-Hentai 和 ExHentai 的批次下載與本機圖庫管理工具。** 可下載整本或指定頁碼，也能檢查電腦或 NAS 上既有的畫廊，補齊缺頁、逐頁升級畫質、整理檔名，或製作 ZIP。

## 可以用它做什麼

- **批次下載畫廊**　把連結存入文字檔。下載目前的畫廊時，可在背景檢查後續畫廊的目錄、圖片和檔名。結束時分別列出失敗連結與待繼續的工作。
- **檢查與修復舊圖庫**　用 `--check-only --verify-level full` 離線檢查空檔案與解碼錯誤，並依清單找出缺頁。需要修復時重新執行原連結，程式會優先沿用有效的檔案。
- **依喜好整理收藏**　例如優先取得原圖，但接受尺寸相同的網站轉碼版本。可保留收到的圖片編碼，以畫廊 ID 和補零頁碼排序，讓閱讀器依檔名遞增排序時保留原頁序。

**例如，某本 300 頁的畫廊缺少第 18 頁，第 76 頁有檔案卻無法解碼。** 如果另外 298 頁都能確認頁序並通過驗證，一般修復只需處理這兩頁。若第 76 頁有可用的本機副本，就只需下載第 18 頁。此例假設沒有另外啟用畫質升級，正常執行時仍可能查詢網頁資訊。

## 相較於原版 xeHentai 2.023 的改進

| 使用情境 | 原版已有功能 | 本版的改進 |
|---|---|---|
| 確認整本是否完整 | 下載時檢查接收長度，重新執行時辨識完成標記、ZIP 與非空的編號檔案 | `full` 逐頁解碼，動畫檢查所有影格，有既存 SHA-256 時比對內容。報告區分整本與指定範圍 |
| 更換電腦或移動圖庫 | 依標題尋找目錄，可儲存工作階段 | 每個畫廊自帶壓縮清單，保留作品識別資訊、頁碼、檔名與來源。保留清單並指定新根目錄後，無需舊執行記錄也能辨識 |
| 選擇圖片版本 | 可要求下載原圖 | 可針對縮放圖和同尺寸轉碼版分別設定，沿用已確認的來源資訊，只升級符合條件的頁面，並限制升級數量與流量 |
| 整理檔名與重複頁面 | 可用頁碼或原檔名，支援複製重複頁 | 可同時保留 ID、頁碼和原檔名，依頁碼對應繼續未完成的更名。重複頁各自存成能開啟的檔案，可複製到其他裝置閱讀 |
| 使用 NAS 與長標題 | 依作品標題建立目錄 | 可組合標題、作者、分類等欄位，依 SMB 位元組上限優先保留標題。可平行驗證、限制預讀記憶體，並讓多個畫廊共用驗證資源 |
| 網路中斷或網站限流 | 重試請求、更新圖片網址、恢復工作 | 前景和背景協調等待，恢復後重試失敗頁面。畫質下載在伺服器支援且檔案識別資訊相符時可從已接收的位元組繼續 |
| 查找失敗原因 | 終端機與檔案記錄、下載速度 | 按畫廊與階段顯示進度，區分補缺、修復和升級。每輪保留報告、失敗及待處理清單，預設保留最近 10 輪 |

**哪些功能需要開啟？** 內建預設使用 `full` 驗證、保留接收格式、關閉既有圖片升級和 ZIP。[公開範本](examples/config.example.py)另啟用平行驗證、背景預檢查和既有檔案更名。既有個人設定會保留，請用 `python xeH.py --show-config` 確認實際設定。更多範例見[使用指南](docs/features/SAFE_DOWNLOAD.zh.md)。

## 怎樣選擇入口

| 目的 | 操作 |
|---|---|
| 日常批次下載 | 準備好下方的個人檔案後執行 [User/download.bat](User/download.bat) |
| 暫時換目錄、選頁、調整畫質 | 用 `python xeH.py` 加參數，查[全部命令列參數和內建值](docs/CLI.cht.md) |
| 驗證既有圖片、預覽重新命名或清理 | 先用下方離線命令，指定包含各畫廊的父目錄 |
| 在瀏覽器中管理工作 | 使用內建的[本機管理頁與 JSON-RPC](docs/features/RPC.md) |

[版本記錄](CHANGELOG.md) · [改動記錄與驗證範圍](CHANGE_RECORD.zh.md)

## Windows 快速入門

需要 Python 3.10 或更新版本。首次使用時，在專案根目錄開啟 PowerShell 並執行以下命令。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\User\download.bat
```

第一次執行會建立缺少的個人檔案。若出現缺少登入資訊或連結的提示，填妥資料後再雙擊 [User/download.bat](User/download.bat)。程式會保留現有設定。

| 檔案 | 用途 |
|---|---|
| `User/config.py` | 下載目錄、畫質、命名、驗證與清理策略。參閱[設定範例](examples/config.example.py) |
| `User/urls.txt` | 每行一個畫廊連結，略過空行及以 `#` 開頭的行 |
| `User/cookie.txt` | 單行 Cookie，請勿公開 |
| `User/naming_aliases.local.json` | 名稱替換表。手動安裝時將 [公開表](examples/naming_aliases.json) 複製到本列路徑，或將 `paths.name_aliases_file` 設為 `None` |

## 命令列與設定

在項目根目錄執行以下命令。Windows 用上面的虛擬環境時，把 `python` 換成 `.\.venv\Scripts\python.exe`。Linux 和 macOS 可用 `python3 -m venv .venv`，再執行 `. .venv/bin/activate` 和 `python -m pip install -r requirements.txt`。也可以執行 `python -m pip install .` 安裝 `xeH` 命令，安裝版建議用 `xeH --config "個人設定的路徑" --show-config` 確認選中了預期設定。

```sh
python xeH.py --version
python xeH.py --help
python xeH.py --show-config
python xeH.py --config User/config.py --verify-mode parallel --verify-cores 4 --show-config
```

最後一條只顯示暫時覆寫後的設定，不下載。先核對 `paths.dir`、`paths.urls_file` 與 `paths.cookie_file`。顯示內容可能包含私人路徑。**內建預設值、公開模板和個人設定可能不同**，例如內建驗證模式是串行，模板開啟並行。詳見[參數、合法取值和設定鍵對照表](docs/CLI.cht.md)。

- 指定設定的優先順序為 `--config`、環境變量 `XEH_CONFIG_FILE`、`User/config.py`、舊根目錄 `config.py`。省略的設定繼承內建值，顯式參數覆寫所選設定。設定檔案會作為 Python 程式碼執行，只加載可信檔案。
- 設定內相對路徑以設定所在目錄為基準，命令列 `-d` 相對當前工作目錄。修改既有 `CONFIG` 中對應的字段即可。例如把 `paths` 組的 `dir` 設為 `r"D:\Comics"` 或 `r"\\server\share\Comics"`。使用 SMB 時先確認執行賬戶有權限讀寫和重新命名。
- 不用 BAT 時，可將 [config.example.py](examples/config.example.py) 複製到 `User/config.py`，按[使用者目錄說明](User/README.md)準備輸入檔案。不要覆寫既有個人檔案。完整版腳本在每輪開始時讀取設定，執行中修改留到下輪生效。

可在 `paths` 中設定 `finished_dir` 就地檢查和升級已看完的畫廊，以 `pending_delete_dir` 依 ID 略過待刪除畫廊。兩者預設關閉。新畫廊只寫入 `dir`。移除待刪除畫廊後，請同步移除網址，避免重新下載。

## 下載、選頁與畫質

以下命令會存取網站。將 `GALLERY_URL` 換成自己的完整連結。命令列連結會和清單合並，**只想處理一個連結時加 `--no-urls-file`**。這個開關只忽略連結清單，仍使用已設定的 Cookie。

```sh
python xeH.py --no-urls-file "GALLERY_URL" --download-range "5-10,15" -a False
python xeH.py --urls-file User/urls.txt --cookie-file User/cookie.txt -d "./downloads"
python xeH.py --urls-file User/urls.txt --download-quality prefer-original --reencoded-image-policy accept-standard --existing-image-upgrade smart --quality-metadata-check True --image-format original
```

1. 首條選第 5 到 10 頁和第 15 頁，共 7 頁。頁碼從 1 開始，包含首尾。未限制範圍時處理全本。選定範圍通過不能證明其余頁完整。
2. 第二條批次執行。既有畫廊會按清單和可靠的頁碼映射重用有效檔案，缺頁或損壞頁才需要補取。正常模式仍可能查網頁、補缺和執行已開啟的升級。
3. 第三條優先原圖，接受已識別的同尺寸轉碼版，並允許智能檢查既有圖片。來源不明時可能需要查詢網頁。已確認的原圖不會為了節省空間自動換成較小版本。若要嚴格要求原圖，請啟用驗證，使用 `--download-quality original-only`，並將兩類圖片策略都設為 `inherit` 或 `prefer-original`。上一個範例中的 `accept-standard` 與嚴格模式衝突。比較檔案大小可用 `prefer-smaller` 或 `prefer-larger`，證據不足時無法可靠比較。

`--image-format original` 保留收到的編碼，目錄內可能同時有 JPEG、PNG 和 WebP。`--image-quality` 僅影響實際轉碼產生的 JPEG，不改變原格式檔案、PNG 或無損 WebP。希望按名稱排序可用 `--image-name-mode id-index-original --image-index-width 6`，例如 `42_000002_photo.webp` 排在 `42_000010_cover.jpg` 前面。

`-a False` 只按資料夾查找，只有 ZIP 的作品可能重新下載。`-a True` 打包後可能移除源目錄，啟用驗證時會先核對 ZIP 並保留含額外檔案的目錄。不要把 ZIP 開關當成保留雙份備份的開關。

## 離線檢查與整理

把 `./downloads` 換成自己的下載根目錄。每次只選擇一種離線操作。以下五條命令均無需存取網站。

```sh
python xeH.py -d "./downloads" --check-only --verify-level full
python xeH.py -d "./downloads" --preview-names --gallery-name "{title_enriched} {compact_meta}"
python xeH.py -d "./downloads" --preview-image-names --image-name-mode id-index-original --check-image-names True
python xeH.py -d "./downloads" --cleanup-existing --gallery-id 42 --dry-run
python xeH.py -d "./downloads" --compact-manifests --dry-run
```

- **完整性**　`full` 會讀取和解碼圖片，可寫檢查報告與恢復進度。離線檢查無法確認網站是否新增了頁面。沒有清單時只能檢查找到的圖片。若這些檔案均有效，結果仍為 `unmapped`，無法確認是否缺頁，結束代碼為 1。查看本輪 `check_report.html` 或 `check_report.json`，需要補圖時重新執行原連結。
- **重新命名**　兩個預覽都不重新命名。實際遷移圖片時，將第三條的 `--preview-image-names` 換成 `--rename-existing --rename-existing-images True`。依據清單確定頁序，不能把目錄排序當作頁碼。目錄名稱遷移走正常工作流程。
- **清理**　42 是範例畫廊 ID。先檢查預覽，確認後去掉 `--dry-run` 才執行。省略 ID 會擴大到整個根目錄。`complete` 可在整本通過並滿足保護條件後刪除受管歷史暫存。若需保留舊檔案，請先備份並核對[清理與備份策略](docs/configuration/UNIFIED_CONFIG.zh.md)。清理或精簡預覽沒有符合的記錄時，結束代碼為 1。
- **清單**　精簡只處理中繼資料，正常啟動預設也會自動精簡。遷移圖庫時把 `.xeh-manifest.json.xz` 或舊清單、圖片及未完成的恢復檔案一並保留。

## 執行模式與代理伺服器

- `python xeH.py -i --no-urls-file` 逐步輸入連結和下載選項。多個連結用英文逗號分隔。指定連結的普通工作會在佇列結束後結束。沒有輸入連結時程式可繼續等待工作，例如透過 RPC 新增。需要結束時按 Ctrl+C。
- `--daemon` 僅用於 POSIX 背景執行，會忽略互動輸入。`-d` 指定目錄。背景預檢查是另一項功能，按[多連結說明](docs/features/BACKGROUND_PRECHECK.zh.md)設定。完整版預設一輪共用程序，`launcher.batch_reuse=False` 可切回逐連結程序。
- 暫時代理伺服器可用 `-p http://127.0.0.1:8080` 或 `-p socks5h://127.0.0.1:1080`，需有對應服務。可重複指定，替換設定中的清單。`socks5h` 讓代理伺服器解析網域名稱，`socks5` 在本機解析。保留舊 Glype 相容介面，使用前確認服務可信。
- 預設讓網頁與圖片走代理伺服器。若只讓網頁走代理伺服器，在 `network` 組把 `proxy_image` 和 `proxy_image_only` 都設為 `False`。僅讓圖片走代理伺服器可用 `--proxy-image-only`，該模式優先。設定代理伺服器時不要公開包含憑據的地址。
- 啟動內建管理頁可執行 `python xeH.py --no-urls-file --rpc-interface 127.0.0.1 --rpc-port 8010`。存取 `http://127.0.0.1:8010/ui/`。建議先設定獨立的 RPC 密鑰，詳見[呼叫範例](docs/features/RPC.md)。

## 中斷、限額與排查

按一次 Ctrl+C，等待保存和結束，再用原來的連結、目錄和設定重新啟動。畫質下載在強 ETag、檔案身份和斷點匹配時可以從已收位元組繼續。如果伺服器不支持續傳或來源變化，可能重新獲取該頁。不要手動清空 `.partials`、`.originals` 或重新命名事務記錄。

| 現象 | 查看與處理 |
|---|---|
| 站點等待倒計時 | 前背景暫停網路請求，允許時本機驗證繼續。到期先驗證恢復請求。登入或人機驗證提示需自行處理。 |
| 配額不足、畫質待確認 | 查看畫質報告，區分賬號配額與本輪升級數量、MiB、查詢次數三種預算。`unlimited` 只取消相應的本機預算。 |
| 工作失敗或未完成 | 查看 `runtime/runs/` 最新一輪的 `run.json`、`foreground.log` 和 `background_precheck.log`。失敗連結見 `failed_urls.txt`，未完成或待核對連結見 `pending_urls.txt`。可用 `--urls-file` 指向選定清單重跑，先將需要長期保留的清單複製到個人目錄。 |
| 網路故障反復出現 | 對照 `network_summary.json` 與 `diagnostic.log`。用 `python xeH.py --replay-log "記錄路徑"` 離線回放警告與錯誤。 |
| 程式沒有自動更新 | 預設 `off`，`check` 僅提示。只有獨立源碼包支持自動加載驗證通過的更新。Git 檢出及安裝版按[發布說明](docs/RELEASE.zh.md)更新。 |

下載工作的 CLI 結束碼通常為 0 完成、1 工作失敗、2 參數錯誤、3 全局暫停結束本輪、130 使用者取消。完成也可能有畫質警告。BAT 以本輪彙總和結束狀態為準。預設保留最近 10 個已結束輪次，分享報告前先刪除私人資訊。

## 說明文件

[使用指南](docs/features/SAFE_DOWNLOAD.zh.md) · [設定與畫質](docs/configuration/UNIFIED_CONFIG.zh.md) · [檔案命名](docs/features/IMAGE_NAMING.zh.md) · [畫廊清單](docs/features/MANIFEST_FORMAT.zh.md) · [本機管理頁面與 RPC](docs/features/RPC.md) · [隱私](docs/configuration/PRIVACY.zh.md) · [版本與更新](docs/RELEASE.zh.md) · [改動記錄](CHANGE_RECORD.zh.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
