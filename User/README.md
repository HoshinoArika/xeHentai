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

## 已看完与待删除

在 `config.py` 的 `CONFIG['paths']` 中修改原有键，保留同组的其他设置。以下示例把两个辅助目录放在主目录内。也可填写其他已有的本地或 UNC 目录。

```python
'dir': '{program_dir}/temp_downloads',
'finished_dir': '{program_dir}/temp_downloads/_Finished',
'pending_delete_dir': '{program_dir}/temp_downloads/_PendingDelete',
```

两个辅助路径默认均为 `None`。先建好要启用的目录，再把画廊连同隐藏的 Manifest 整个移入相应目录。请在批次结束后移动。程序不会替你搬运或删除待删除画廊。

| 识别结果 | 处理方式 |
|---|---|
| 待删除目录匹配 GID | 优先跳过同一 ID 的所有副本。只读取识别所需的名称或元数据，跳过网页、图片检查、升级、改名和清理 |
| 主目录与已看完目录都有该 GID | 仅处理主目录，保留已看完副本，不合并 |
| 仅已看完目录有该 GID | 在该根目录内执行原有校验、修复、升级及配置允许的命名和打包操作 |
| 两边均无匹配 | 先按原有规则查找旧标题目录。仍无匹配时只在主目录新建 |

- 优先保留随画廊保存的清单。没有清单时可识别页文件名中的 ID、恢复记录或明确的 `[GID]` 数字框。单独的年份、纯标题不作为待删除依据。关闭打包时主目录和已看完目录忽略 ZIP，待删除目录内带明确 ID 的 ZIP 仍可通过名称排除。
- 辅助目录不能相同、互相嵌套或包含主目录。不要使用符号链接或目录联接。路径失联、身份冲突时请检查提示，恢复原路径后重新运行。两个写入根目录均使用运行锁。
- 跳过数单独列出，不计入通过、失败或待恢复。没有永久排除记录。彻底删除画廊前请从 `urls.txt` 移除链接，或在行首加 `#`，否则以后可能重新下载。
- 原命令行也可使用 `--finished-dir` 和 `--pending-delete-dir`。离线校验、命名预览、清理和清单维护同样避开待删除目录及已识别的同 ID 副本。

## 路径与迁移

- `{config_dir}` 代表个人配置所在目录，`{program_dir}` 代表上一级项目根目录。运行记录默认写入 `{program_dir}/runtime/runs`。
- 在仓库根目录执行 `py -B xeH.py --show-config` 可核对配置与来源。输出可能含本机路径，分享前请检查。
- 旧根目录已有 `config.py` 且这里尚无配置时，启动脚本沿用旧配置及其相对路径。两处同时存在时优先使用本目录并提示。手动迁移请一起移动个人输入文件，检查相对路径。勿用公开模板覆盖个人设置。
- 此目录中仅启动脚本和本说明纳入版本控制。请自行妥善保管个人文件，避免随目录打包公开。备份或迁移到其他电脑时还要单独保存图库。

[命令行参数](../docs/CLI.zh.md) · [配置详解](../docs/configuration/UNIFIED_CONFIG.zh.md) · [公开模板](../examples/config.example.py) · [问题排查](../docs/testing/LOGGING_REVIEW.zh.md)
