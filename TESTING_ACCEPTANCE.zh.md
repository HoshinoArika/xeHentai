# 下载与日志修改的验收要求

测试通过只证明被测场景。所有“已修复/正常”结论必须能对应入口、配置、故障点和可观察证据，不能用一个测试总数代替覆盖范围。

## 改动前与提交前

1. 先写用户现象的反例：旧代码为什么会失败，预期哪些终端文本、文件、状态或网络请求会变化。
2. 确认实际入口。校验引擎、原xeH.py、完整版download.bat和原逐URL后备模式分别验证；不能把离线resume=True当作下载入口接线证明，也不能把Logger颜色测试当作BAT回放证明。
3. 记录源码提交/dirty状态、脚本版本、Python/系统及关键配置；测试图逐页不同，避免同一图片掩盖错页。保存终端、完整日志、JSON状态、哈希和请求记录，检查实际产物。
4. 所有已有测试必须继续运行；新增测试应保护用户行为与故障恢复，不靠删除断言、只查退出码或只查某行出现来“通过”。行为改变导致断言更新时写明依据。
5. 仅对跑过的组合给结论；SKIP属于未验证，不得写成SMB/颜色/全部功能正常。发现遗漏要记录来源，不能把所有历史问题都归咎于最后一轮。

## 最低检查表

| 变更范围 | 必须检查的证据 |
|---|---|
| 日志等级 | 注入可恢复失败，必须WARN；最终失败ERROR；成功重试不能被误计失败 |
| 颜色 | 真实TTY，不经管道；原入口完整脚本和回放都触发WARN/ERROR；观察实际显示及API/控制码证据。纯文本或mock不够 |
| 日志精简 | 紧凑/详细两模式；完整文件没有丢异常、URL、计时；对应原生记录在主日志/任务日志中一致（旧逐URL主日志有多任务与脚本头，不要求整文件相等）；默认不把旧时间挤到结尾 |
| 阶段与并发 | 两个画廊，第一个有真正异步下载；按画廊模式下第二个标题必须在第一个收尾后；原预取开关仍可恢复 |
| 断点/取消 | 原入口或实际BAT进程触发KeyboardInterrupt，再新进程恢复；记录实际full检查数、请求页数、文件哈希和报告；正常后再运行full必须重查 |
| 取消边界 | 接收中、最终校验、已验证页移名后、等待上一画廊、重复取消；输出锁保持，收尾后没有线程迟到日志；原可选ZIP受影响时也测 |
| 文件顺序 | 不同内容和格式，故意乱序完成；页码映射、最终命名与排序一致；已有数据不擅自改名 |
| SMB/本地 | 真实SMB明确启用，隔离目录和路径校验；没有SMB就记录未测，不能用本地路径模拟结论 |
| 原入口/完整脚本 | 批量及旧逐URL、成功及混合失败、退出码、失败列表、日志和配置；不新增下载入口，不删除完整版流程 |

## 可复跑命令

完整套件在独立工作目录运行，避免读写用户h.json。SMB必须填写本机已授权的实际共享目录；程序只在它下面建立自己的随机临时目录。

```powershell
$repo = 'C:\path\to\xeHentai'
$env:PYTHONPATH = $repo
$env:PYTHONUTF8 = '1'
$env:XEH_TEST_SMB_PARENT = '\\server\share\downloads\GalleryDownload'
$env:XEH_TEST_LOG_ARTIFACT_DIR = Join-Path $repo 'runtime\acceptance'
Remove-Item Env:XEH_LOG_NATIVE_TTY -ErrorAction SilentlyContinue
$testRun = Join-Path $env:TEMP ('xeh-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRun | Out-Null
Push-Location $testRun
try {
    py -m unittest discover -s $repo -p 'test_*.py' -v *> (Join-Path $testRun 'tests.log')
    $testExit = $LASTEXITCODE
} finally { Pop-Location }
Get-Content (Join-Path $testRun 'tests.log') -Tail 10
```

另在真实终端直接运行颜色验收，不要重定向或Tee输出：

```powershell
Set-Location 'C:\path\to\xeHentai'
$env:XEH_LOG_NATIVE_TTY = '1'
py -m unittest -v test_launcher_logging.FullLauncherLoggingTests.test_full_batch_compact_ordered_retry_and_summary test_launcher_logging.FullLauncherLoggingTests.test_legacy_script_details_and_replay_remain_available
Remove-Item Env:XEH_LOG_NATIVE_TTY
```

看test_artifacts中的console.log、script.log、task.log及native_colors.jsonl，不只读OK。故障注入中的BAT返回1是预期，测试必须证明失败列表只含坏链接、恢复画廊没有被误判。原始脚本标题/清屏/暂停功能会在隔离进程里实际执行。

测试拦截器必须预编译并在保护包装中显式加载，禁止依赖sitecustomize自动导入失败后仍继续运行。未经会话授权不使用真实Cookie、不重新下载用户图片、不用真实网站进行故障注入。

## 报告格式

列出：发现与原因；改动及兼容选择；实际运行的入口/模式/存储/故障；产物和数值；完整回归与安装包结果；未测边界。说明文件级续传与字节级续传的区别、历史回放与迟到日志的区别、图片有效与来源正确的区别。改动记录最后更新，代码和文档按授权提交，不推断远端推送授权。


## 图片名迁移新增验收

检查默认关闭/用户开启、迁移开/关、新图命名、旧清单/旧数字编号/无映射、混合格式乱序完成、范围页码、宽度变化、240 字节/全路径、同名与大小写冲突、源名回退、转换/修复和 ZIP 均需检查实际产物。暂存/提交/清单提交及清理间取消后必须能在开关关闭时恢复；真实原入口进程注入 KeyboardInterrupt 后新进程重启，核对哈希、清单、失败报告和零图片请求。测试使用隔离本地及真实 SMB，不能在用户图片上批量试改名。详见 IMAGE_NAMING.zh.md。


## 多链接后台预检查验收

必须有真实时间/事件证据证明后台在当前下载结束前完成，且前台接管不重复解码未变化页。检查缺目录/失效链接零图片读取、ZIP-only、表里站切换、权限/暂时错误不当成不存在、重复 URL/作品/旧目录互斥、元数据过期、配置或认证变化、变化文件 full 重查、暂停、未完成改名事务、前台优先与共享池/预算。目录负查询要固定旧时间戳重现新目录识别，不能靠 sleep 通过。后台工作进程临时错误必须允许前台本地重查而非直接补下载。

真实 CLI 在后台已完成 full 小批次后取消，再新进程恢复，核对检查点、哈希、状态及失败清单；完成正常 full 后再跑须重新检查。前后台细节必须落到不同文件，完整 BAT 的批量及旧逐 URL、真实 SMB、真实 TTY 颜色继续验收。性能区分真实目录查找、现有文件检查和受控下载窗口，不能把固定窗口模拟值称为真实网络下载速度，不重新下载用户图片。详见 BACKGROUND_PRECHECK.zh.md。


## 统一配置、轮次保留与副本清理验收

新增 `test_unified_config_cleanup.py`。测试隔离配置，原套件可设置 `XEH_CONFIG_FILE` 指向临时文件 `CONFIG = {"advanced": {"runtime_enabled": False}}`，保持旧 API 布局断言；实际 BAT 验收创建自己的分组配置并开启新布局，不能通过关闭统一配置绕过接线检查。

必须检查：默认/分组/旧平铺/CLI优先级与来源、代理覆盖、无效配置提前失败、预览和帮助零副作用；完整批次及旧子进程计一轮、10轮+活跃轮、按结束时间轮换、损坏/非归属记录保留、短期快照结束即清理；本地及真实SMB的成品哈希不变、同字节副本/转换原图策略、ZIP无重复成员、未知/空/损坏/变化文件保留、范围/共享源图所有者、清理删除中断后新进程恢复。全目录检查取消后的检查点必须在画廊内，正常full结束后再跑必须重新检查。

真实用户文件先dry-run再实施，仅清理已通过full与哈希归属确认的副本；不推断可删除未知文件，不下载图片。取消故障在现有图片的隔离副本上，通过原入口新进程验证；不能拿直接调用 clean 成功代替 CLI 恢复证据。诊断产物放程序运行目录，不放下载根目录。有限轮次内可保留近期报告，长期库信息以画廊 Manifest 为准。
