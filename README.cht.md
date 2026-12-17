# xeHentai

[English](README.md) · [简体中文](README.chs.md) · [繁體中文](README.cht.md)

批次下載畫廊，驗證本機圖片並在中斷後繼續。支援本機磁碟與 SMB 目錄，可選擇圖片來源、補齊缺頁、統一檔名順序及製作 ZIP。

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
| `User/naming_aliases.local.json` | 選用的名稱替換表 |

## 命令列

在已安裝相依套件的 Python 環境中執行。Windows 可將 `python` 換成 `.\.venv\Scripts\python.exe`。

```sh
python -m pip install -r requirements.txt
python xeH.py --help
python xeH.py --version
python xeH.py --show-config
```

- `--urls-file User/urls.txt` 讀取清單。若只想處理命令列上的連結，請加上 `--no-urls-file`。
- `--download-range 5-10,15` 選擇第 5 至 10 頁和第 15 頁。省略時處理全部頁面。
- `--check-only --verify-level full` 離線驗證圖片。`--preview-names` 與 `--preview-image-names` 分別預覽畫廊與圖片名稱。每次選擇一項操作。
- 使用 `-i` 進入互動模式，或使用 `-p` 指定代理伺服器。以 `python -m pip install .` 安裝後也能使用 `xeH`。

## 中斷與恢復

保留畫廊目錄及恢復記錄，再次執行相同連結。網站要求等待時，程式會暫停請求，倒數結束後再嘗試。若需要重新登入，請先處理帳號狀態。

執行目錄預設保留最近 10 輪記錄。查看 `run.json` 與 `foreground.log`，並分別檢查 `failed_urls.txt` 和 `pending_urls.txt` 中的失敗與待處理連結。分享記錄前請移除私人資訊。

## 說明文件

[使用指南](docs/features/SAFE_DOWNLOAD.zh.md) · [設定與畫質](docs/configuration/UNIFIED_CONFIG.zh.md) · [檔案命名](docs/features/IMAGE_NAMING.zh.md) · [畫廊清單](docs/features/MANIFEST_FORMAT.zh.md) · [本機管理頁面與 RPC](docs/features/RPC.md) · [隱私](docs/configuration/PRIVACY.zh.md) · [版本與更新](docs/RELEASE.zh.md) · [改動記錄](CHANGE_RECORD.zh.md)

## Credits

xeHentai 2.023 — fffonion and contributors. Thanks to @9chu for the task serialization fix.

[GNU GPL v3](LICENSE.txt)
