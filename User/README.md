# 日常使用

在 Windows 上双击 [download.bat](download.bat)。首次使用前请按 [安装说明](../docs/features/SAFE_DOWNLOAD.zh.md) 安装 Python 和依赖。

首次运行会补齐缺少的个人文件。填好链接、Cookie 和下载位置后，再次双击同一个脚本即可。已经有配置时无需重新填写。配置变更从下一轮开始生效。

| 文件 | 何时使用 |
|---|---|
| `download.bat` | 启动完整版批处理，取消后再次启动也使用它 |
| `config.py` | 修改下载目录、命名、画质、校验、清理与日志设置 |
| `urls.txt` | 每行一条画廊链接，空行和以 `#` 开头的行会跳过 |
| `cookie.txt` | 更新登录凭据，使用单行文本，勿分享 |
| `naming_aliases.local.json` | 设置个人标签别名，用于画廊命名去重 |

手动安装时，只补齐缺少的文件。将 [配置模板](../examples/config.example.py) 复制为 `config.py`，将 [公开别名表](../examples/naming_aliases.json) 复制为 `naming_aliases.local.json`，再创建上表中的链接和 Cookie 文件。不用别名表时可将 `paths.name_aliases_file` 设为 `None`。模板指定的别名表缺失时，连配置预览也会报错。

## 路径与迁移

- `{config_dir}` 代表个人配置所在目录，`{program_dir}` 代表上一级项目根目录。运行记录默认写入 `{program_dir}/runtime/runs`。
- 在仓库根目录执行 `py -B xeH.py --show-config` 可核对配置与来源。输出可能含本机路径，分享前请检查。
- 旧根目录已有 `config.py` 且这里尚无配置时，启动脚本沿用旧配置及其相对路径。两处同时存在时优先使用本目录并提示。手动迁移请一起移动个人输入文件，检查相对路径。勿用公开模板覆盖个人设置。
- 此目录中仅启动脚本和本说明纳入版本控制。请自行妥善保管个人文件，避免随目录打包公开。备份或迁移到其他电脑时还要单独保存图库。

[命令行参数](../docs/CLI.zh.md) · [配置详解](../docs/configuration/UNIFIED_CONFIG.zh.md) · [公开模板](../examples/config.example.py) · [问题排查](../docs/testing/LOGGING_REVIEW.zh.md)
