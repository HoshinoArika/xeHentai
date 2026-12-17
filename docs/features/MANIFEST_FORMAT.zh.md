# 精简压缩 Manifest 与旧格式迁移

## 保存位置与用途

每个画廊长期保存 `.xeh-manifest.json.xz`。它是带 CRC64 校验的 XZ 压缩 UTF-8 JSON，无缩进，不为可读性重复字段；不需要额外压缩库。保留作品身份/完整资料、页码映射、原名、图片事实与哈希、必要来源和独立原图引用。画廊移动后仍能自我识别，不依赖下载器运行历史。

旧 `.xeh-manifest.json` 继续可读，目录索引、正常下载、后台检查、离线操作与 ZIP 都通过同一读取层识别。新保存采用压缩格式，旧软件版本不支持该格式；回退旧程序之前需要专门导出兼容数据，不能简单改扩展名。

## 字段审查结论

| 原字段 | 新长期记录 |
|---|---|
| gid / metadata.gid；url / metadata.url；total / metadata.total | 各保留一份；URL保留访问令牌，total不取已保存页数代替 |
| title、title_selected、title_main、title_jpn | 原标题与独立自定义标题保留；相同字符串只存一次，选择用引用表示 |
| category、posted、uploader、tags | 保留作品资料；标签按命名空间保留全部值，包含未知命名空间 |
| tags_raw | 不保留重复列表，读取时由标签生成 |
| pages 的页码、file、sha256、bytes、size、format、frames | 保留；size为宽高而bytes为文件大小；统一值提取为公共默认 |
| source_name、source_name_origin | 保留不可逆的原名及必要来源，等于现文件名时不重复；缺失不伪造为网站原名 |
| identity_origin | 认领过程信息不长期保留，可靠页码映射与哈希继续保留 |
| download_ori | 记录原图请求模式，区别于保存original编码；共同值整本一条，未知不冒充已确认 |
| conversion.target / quality | 保存原格式时无此记录；源/成品哈希相同证明未改变图片时也省略；否则保留处理目标，仅JPEG保留后续质量策略需要的值 |
| original / original_sha256 / original_retention | 原图就是成品时使用同文件引用；独立副本保留相对路径、哈希及必要保留/丢弃状态 |
| original_info及递归original_info | 删除整套重复对象；先提取独立来源的必要哈希；原图格式/尺寸等需要时通过原图实际校验获取 |
| validation.full / level / signature / checked_at及原图中的副本 | 不进入长期Manifest；运行证明留内存/必要检查点，诊断进入近期报告 |
| known_files | 读取时从页码映射重建；无法推导且仍涉及归属的历史差异作为例外保留 |
| complete / selected_complete | 不保存旧运行结论；结构信息可计算，但不代表图片当前有效 |
| download_range | 全量省略；主动只保存部分页时保留范围，区分选页与意外缺页 |
| errors / source_errors | 错误文本进入近期报告，不能连带丢掉页码或预期哈希 |
| naming.template / full_relative / relative / actual_path / truncated / reused / policy / proposal_error / unresolved_credit_tags | 全部退出长期记录；原标题、标签和当前位置已提供必要资料，按当前配置重新计算命名 |
| naming.field_budget的policy/字节数/UTF16数/预算/displayed/complete | 计算过程与重复展示值不保存；完整作品信息仍在元数据 |
| image_naming的matched/pending/renamed/source_name_fallbacks/strategy/unmapped | 运行结果写近期报告；不把额外未知图片删掉或冒充已映射 |
| last_verification及status/checked_at/total/valid/errors/source_errors/level/check_level/check_scope | 整个历史摘要不在长期Manifest保存 |
| cleanup的status/policy/removed_files/freed_bytes/warnings/reason | 诊断与统计进入近期报告 |
| cleanup.pending的path/sha256/signature/page/owners、旧pending_original_commits | 未完成时必须随画廊保留恢复证据，完成后移除，不长期混入作品资料 |

存盘采用明确字段映射，不再将运行字典直接序列化。缓存只返回图片事实和本轮证明的独立副本，阻止整页记录经 `original_info` 再次递归混入。

原始文件没有 `source_name` 时，加载不能把当前带ID前缀的文件名伪造为已确认原名；原图分辨率未知、原图已丢弃和副本仍保留也不能合并成同一个默认值。旧 `quality` 是当时传入的设置，不一定表示实际编码质量。

## 格式约定与独立建库

不安装下载器也可以通过 Python 标准库 `lzma` + `json` 读取压缩载荷；需要兼容展开视图时可调用 `xeHentai.manifest.load(path_or_folder)`。纯读取不会改写文件。

压缩载荷当前版本为 `v=1`，与原无版本号JSON区分。顶层键：

| 键 | 含义 |
|---|---|
| v / g / n / u | 格式版本、作品ID、期望总页数、来源URL |
| m | 一份元数据：title_main/title_jpn/tags/category/posted/uploader，空值省略 |
| t | 0选择title_main、1选择title_jpn；其他字符串表示独立标题 |
| j | 两种原标题完全相同时为true，日文标题由主标题还原 |
| p | 页码字符串→图片记录，缺页仍是缺页，不自动补造 |
| d | 所有当前页面共同的字段，先合并d再以页面字段覆盖 |
| r | 可选的主动下载范围，省略代表全量意图，不代表已完整 |
| w | 无法由当前页码映射还原的历史文件归属例外 |

图片键：f=相对文件名、h=完整SHA-256、b=字节数、s=宽高、e=实际格式、a=帧数、n=来源文件名、k=来源标记、q=原图请求模式、c=必要转换记录、o=来源文件引用。c内t为目标、q为JPEG质量；o内f为独立来源路径、h为其哈希、r为来源保留状态，r为same时引用成品本身。来源名n省略表示与文件名相同，null则表示旧记录没有来源名，不等价于网站已确认。

d仅作用于当前版本中实际记录的页面；新页面必须按实际信息编码，不从旧默认值伪造来源。相同数据再次保存应稳定，不增加前缀或复制嵌套信息。只含身份的旧记录允许总页数0以保留索引，但不能被完整校验认定为完整画廊。

## 配置与原入口维护

在 `User/config.py` 修改，完整版BAT无需添加参数：

```python
# 合并进现有CONFIG，其他分组保持不变。
'manifest': {
    'manifest_auto_compact': True,
    'manifest_compression_level': 6,
    'manifest_max_decoded_mib': 64,
},
```

压缩等级0～9，默认6；更高可能更慢、使用更多内存，也不保证更小。64 MiB是单份元数据读取/解压上限，范围1～1024 MiB，不是图片RAM预读取预算。索引、后台、任务、离线操作使用同一设置；未指定继承项目默认。

正常运行原 `User/download.bat` / `xeH.py` 即可：启动默认检查整个下载目录中的已有清单，包括本轮URL列表没有列出的画廊。旧JSON自动原子精简，已是当前精简格式的不重写；存在未完成事务的延期交给原流程恢复。损坏或未知字段只警告并保留，不在这个步骤触发补下载。无需单独运行维护命令。

该步骤持有原下载根目录锁，只枚举目录和读取元数据，不读图片、不访问网站、不降低后续full强度；排除运行历史、隐藏目录与暂存目录。日志单独分段，并沿用状态输出间隔（默认5秒）。完整版BAT整轮只做一次，包括旧逐URL模式；本轮标记只记录目录和计数，放在近期运行的临时work中，收尾清除，取消后可重新检查。迁移中断继续用画廊自己的原子恢复记录。

`manifest.manifest_auto_compact=False` 可关闭启动检查；正常流程保存时仍使用精简格式。也可按需通过同一个 `xeH.py` 仅整理元数据：

```powershell
py xeH.py --compact-manifests -d temp_downloads --dry-run
py xeH.py --compact-manifests -d temp_downloads
py xeH.py --compact-manifests -d temp_downloads --gallery-id 9000001
```

样例ID虚构。预览不修改画廊；实施与原下载/校验/改名共享下载根目录锁。只处理JSON/XZ，不读图片、Cookie或URL列表，不发HTTP，不把操作称为图片校验。遇到正在运行的进程锁时停止，不并发写入。

## 原子迁移与恢复文件

迁移先检查已知字段、身份、引用和压缩载荷。未知旧字段、损坏文件或冲突会报告并保留，不静默删除或当成新画廊补下载。正常流程在覆盖旧元数据或改名之前也执行这一检查。

旧JSON与新XZ同时存在，仅在 `.xeh-manifest-migration.json` 的旧/新摘要与当前快照相符时自动恢复；没有依据的双份文件拒绝猜测。新文件写入同目录临时文件、刷新并原子替换后，才移除匹配的旧JSON，最后删除迁移标记。发布前后取消后，至少有可验证快照；外部修改不覆盖。

`.xeh-manifest-state.json.xz` 只在清理/旧接收恢复仍有未完成内容时存在，保存必要计划并绑定作品ID，完成后删除。原 `.xeh-name-migration.json`、`.xeh-original-commit.json` 和中断检查点继续保留原恢复协议。单独元数据维护遇到这些活动事务会延期，先用原操作恢复，不手删记录。

新Manifest没有永久文件状态指纹。full仍结构验证、全部帧解码和哈希核对，正常完成后的下一轮full仍重查。没有持久检查缓存时，跨次quick缺少快跳依据会回退实际full；显式保留检查缓存时仍可按原规则使用。取消检查点与可选缓存不等于作品长期元数据。

## 验证范围

新增 `test_compact_manifest.py`，覆盖字段取舍、默认/例外、标题/范围、原图/转换、原名缺失、递归污染、CRC/截断/超限、未知字段保留、原根锁互斥、迁移发布前后取消、旧新ZIP、原CLI禁止图片读取/HTTP及真实SMB新进程恢复。原有验收保留，文本读取断言改为格式无关读取；操作统计改从本轮结果验证，不把已明确删除的诊断字段继续当长期接口。

现有61份清单、8305页在本地/SMB隔离副本验证，必要字段逐页对照。另复制现有WEBP/JPEG文件执行原入口取消、元数据迁移、新进程续检和再次full；原图库未修改，没有重新下载图片。数值及完整回归结果见 [改动记录](../../CHANGE_RECORD.zh.md)，真实TTY、安装包等证据分别报告，不能用测试总数替代覆盖范围。


独立源码包的更新校验要求包含清单编解码模块，避免升级后无法读取压缩清单。详见[发布说明](../RELEASE.zh.md)和[验收记录](../../CHANGE_RECORD.zh.md)。

## 自动精简复查：跳过与取消边界

启动精简对有效的当前压缩格式直接跳过，不重新编码、写入或更新mtime。若取消发生在新清单已发布、旧快照尚未清理的阶段，恢复会先核对迁移记录中的新旧摘要，只删除匹配的旧快照与标记，保留已发布文件的内容及mtime；发布前取消则从保留的旧快照重新迁移。外部修改或摘要不符仍拒绝清理。

结构损坏的清单（例如对象字段变成字符串或数组）按单个画廊报告WARN、保留原文件，不能中止其他画廊的启动整理。新压缩格式的p/m/d/w必须为对象；统一读取接口把结构错误转为ValueError，后续索引也能按原协议隔离坏记录，不拖累其他正常画廊。这里的跳过只针对启动元数据精简，正常任务若更新作品资料、文件映射或完成原事务，仍按原流程保存。

自动精简不修改图片校验检查点；中断full后仍按已完成页恢复，正常full完成后下一轮重新检查全部页。详细复查和真实SMB/终端结果见 [改动记录](../../CHANGE_RECORD.zh.md)。
