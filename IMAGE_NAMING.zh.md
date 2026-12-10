# 图片命名与已有文件迁移（2026-12-10）

## 配置与默认值

所有功能继续使用原 xeH.py / xeH 和完整版 download.bat。

2026-12-10 配置名称说明：本轮仅优化 BAT 中实际编辑的变量名称并增加中文注释；命令行参数和 Python 配置键继续兼容原名称，功能与默认值不变。原图片格式、full 校验、归档开关、范围下载、原逐 URL 模式及日志布局保留。

| 设置 | 项目默认 | 示例配置的完整版 download.bat |
|---|---|---|
| image_name_mode / IMAGE_FILENAME_MODE | None，沿用原 -r/rename_ori | id-index-original |
| image_index_width / IMAGE_PAGE_NUMBER_DIGITS | 6 | 6 |
| check_image_names / CHECK_EXISTING_IMAGE_FILENAMES | False，关闭已有文件名检查 | True |
| rename_existing_images / AUTO_RENAME_EXISTING_IMAGES | True，检查开启后允许迁移 | True |

```bat
set "IMAGE_FILENAME_MODE=id-index-original"
set "IMAGE_PAGE_NUMBER_DIGITS=6"
set "CHECK_EXISTING_IMAGE_FILENAMES=True"
set "AUTO_RENAME_EXISTING_IMAGES=True"
```

已有图片的内容校验不受 CHECK_EXISTING_IMAGE_FILENAMES 影响，仍由 verify_images/verify_level 控制。False 只关闭额外的文件名检查及自动迁移，不会因名称不同重新下载；True + AUTO_RENAME_EXISTING_IMAGES=False 只检查并报告待迁移数。新下载图片始终使用当前命名规则。简版保留 page/检查关闭供参考。

显式 --image-name-mode 优先于旧 -r；不指定时保持旧行为。page 为补零页码，original 为源文件名，id-index-original 为作品 ID_页码_源文件名。新显式命名/迁移依赖 verify_images=True 和清单，以保证恢复安全；旧的 verify_images=False + -r 路径仍保留，检测到未完成迁移时拒绝继续旧路径写入并要求先恢复。

## 脚本变量名称对照与开关组合

| 旧 BAT 变量 | 当前 BAT 变量 | 含义 |
|---|---|---|
| `IMAGE_NAME_MODE` | `IMAGE_FILENAME_MODE` | 新图片命名方式，以及已有图片的目标规则 |
| `IMAGE_INDEX_WIDTH` | `IMAGE_PAGE_NUMBER_DIGITS` | 画廊页码最少位数，不是作品 ID 位数 |
| `CHECK_IMAGE_NAMES` | `CHECK_EXISTING_IMAGE_FILENAMES` | 是否检查已有图片的文件名，不是内容校验开关 |
| `RENAME_EXISTING_IMAGES` | `AUTO_RENAME_EXISTING_IMAGES` | 检查后是否实际改名，不控制新图片 |

检查 False：保留已有名称；检查 True + 自动改名 False：只检查并报告；两者 True：检查并迁移。新图片始终按命名方式处理，已有有效图片不因名称不同而重下。未完成迁移恢复仍按原安全规则执行。

这些名称只用于 BAT 配置区及变量引用。底层继续使用 --image-name-mode、--image-index-width、--check-image-names、--rename-existing-images；Python 的 image_name_mode、image_index_width、check_image_names、rename_existing_images 不变，旧命令和旧 Python 配置仍可用。不要在脚本中另加旧 BAT 变量来覆盖新项，应直接编辑新的四项。

## 名称与页序

```text
9000050_000001_cover.webp
9000050_000002_010.jpg
9000050_000010_1.png
```

index 使用画廊真实页码，不使用下载完成顺序或本批计数。宽度为 max(配置宽度, 总页数位数)，每画廊统一；配置允许 1～18，默认建议 6。只下载第 10 页仍使用 000010。固定 ASCII 数字前缀保证同一画廊在常见名称字典序及自然排序下维持页序；跨画廊先按作品 ID 文本分组，不承诺未配置 ID 补零时的跨 ID 数值排序。

源文件名沿用原下载器记录的名称，可能来自最终图片地址，而非网页标题。已有清单含 source_name 时使用它；没有时保留现有文件名尾部并标记 local-fallback，不能冒充网站原名。有明确作品 ID/页码的新前缀且缺少历史原名时，只剥离自身匹配的前缀一次，避免重复叠加。

240 UTF-8 字节及全路径 UTF-16 限制继续生效；截断开启时只截原文件名部分，保护作品 ID、页码和扩展名，完整原名留在清单。非法跨平台字符清理，不转换图片内容。增加前缀超出预算且截断关闭时明确报错。

## 下载前已有文件处理

按作品 ID/清单定位已有目录，复用本次正常内容校验结果后生成命名计划；有效图片符合规则则复用，不符合且开关允许则迁移。缺失/损坏继续原修复和补下载流程；命名失败不直接触发整画廊重下。

有清单按页码映射操作；无清单时仅在正常下载已有可信画廊元数据的情况下，采用唯一且有效范围内的旧纯数字页码文件。任意原文件名无映射时明确拒绝猜测及整批重下；额外无映射图片告警并保持原状。离线操作没有画廊元数据时，对无清单目录报告 unmapped，不猜作品 ID、总页数或顺序。

先检查全部目标的冲突与路径安全，再把待迁移文件移入私有临时目录，最后移到目标名；依赖原输出目录锁。任何不明目标或重复目标导致明确失败，禁止覆盖；不会修改附件、其他画廊或已有 ZIP。图片字节不变，无新增图片缓存副本。旧 .originals、正常下载/转换缓存仍依原功能保留。

.xeh-name-migration.json 保存迁移页码、原/目标/临时路径和哈希基线。每个移动可恢复；提交清单、known_files 和校验路径后清理记录。即使下次关闭文件名检查/迁移，也先恢复未完成事务，避免把已移名图片误判为缺失。遇到外部改动、缺失或冲突会停止并保留记录供排查，不删除不明文件。切勿手工删除未完成事务的临时目录/记录。

日志保留当前画廊阶段与颜色，显示已符合/待迁移/无映射数量、迁移结果；逐文件路径写完整日志，CONSOLE_DETAILS=True 可显示明细。重复执行不叠加前缀；full 结果复用于改名和收尾，避免为命名再次解码。hash/quick 的历史强度标记不能仅因改名升级为 full。

## 同一入口的离线操作

预览只读清单，不校验图片，也不修改文件。先预览，再按需执行；实际下载仍运行原 download.bat，不需要换入口。

```powershell
py xeH.py --preview-image-names -d "下载根目录" --image-name-mode id-index-original --image-index-width 6 --name-truncate True
py xeH.py --rename-existing --check-image-names True --rename-existing-images True -d "下载根目录" --image-name-mode id-index-original --image-index-width 6 --name-truncate True --verify-level full
```

--rename-existing 是显式本地模式，不读 Cookie/URL 文件、不创建下载器、不发 HTTP、不重建 ZIP。它按现有清单核验并迁移有效页，对缺失/损坏报告失败，不联网补图。取消退出 130，重跑同一命令恢复；预览不能替代校验结果。默认 --check-only 保持原内容只读检查用途，不隐式改图片名。若实际路径很长，应继续使用用户现有 240 字节/240 UTF-16 预算，而非通过提高限制掩盖目标介质限制。

## 本轮实测证据与范围

- 211 项完整回归通过，60.107 秒，真实 SMB 已启用，无跳过；新增 23 项涵盖页序、格式、范围、重名、截断、旧编号、无映射、开关、宽度变化、冲突、转换/本地修复、预览/离线原入口和取消恢复。
- 真实原入口进程在实际移名后注入 KeyboardInterrupt，退出 130；新进程关闭文件名检查后仍恢复事务，最终全部哈希及映射正确。HTTP 拦截只允许合成元数据，两次运行共两次元数据请求、零图片请求。其他本地及实际 SMB 注入覆盖暂存、提交、最后一次移动和清单提交/清理之间的取消。
- 完整 BAT 的批量紧凑、旧逐 URL 详细/历史回放、下载中取消再启及真实 SMB 均使用用户新配置实测；旧页码文件迁移后仍仅补合成缺页，逐页不同内容及哈希正确。保留原 188 项覆盖，没有放松原退出码、重试/失败清单、日志、范围、ZIP及 full 检查断言。
- 在最终 IMAGENAMES 版本真实 Windows PTY 另跑两个完整 BAT 模式：WARN 黄色、ERROR 红色、历史回放颜色正常；isatty=True，原生颜色 API 全部成功。
- wheel 构建及安装后的原入口双进程 full 校验、本地迁移、部分缺页失败报告与哈希/排序检查通过，运行时 HTTP 禁止。构建使用临时隔离构建依赖，不修改全局 Python。
- 只读预览用户真实 SMB 的 61 个画廊/8305 页清单：全部能生成规则，待迁移 8305，最长 75 UTF-8 字节，零命名错误；未解码/重新校验这些实际图片，未执行实际批量迁移，也未联网核对内容。
- 工作区 image_names_regression.log、image_names_focused.log、image_names_package.log、image_name_acceptance/ 和 IMAGE_NAMES_ACCEPTANCE.json 保存运行证据。用户图片、URL、Cookie、运行清单及预览不提交。

## 多链接的后台预检查已实现

用户要求本轮完成后提醒：当前画廊下载时，后台预先识别其他待处理链接的本地画廊、文件存在性及命名规则，让下载与本地检查重叠。目录未找到时立即跳过图片枚举/检查。下一轮还需设计作品 ID 索引与否定结果缓存、受限预检查队列、下载/改名互斥和结果失效、SMB/CPU/内存资源分配、取消恢复以及保持按画廊可读的日志。

后续批次已实现，当前完整版 BACKGROUND_PRECHECK_ENABLED=True、BACKGROUND_PRECHECK_LOOKAHEAD=3，SEQUENTIAL_GALLERIES=True 保留。检查图片及计算命名计划在后台只读完成，修复、迁移与成功确认仍由前台接管。配置、独立日志及现有本地/SMB实测见 [后台预检查说明](BACKGROUND_PRECHECK.zh.md)。
