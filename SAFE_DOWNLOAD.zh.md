# 原入口增强版使用说明

## 启动与配置

继续使用 xeH.py / xeH；Windows 使用完整版 download.bat，download_simple.bat 是同入口的参考简版。
首次使用将 config.example.py 复制为 config.py，自行填写 Cookie 文件、URL 列表和下载位置。
日常设置只修改 config.py；优先级为项目默认值 < 用户配置 < 本次显式参数，BAT 不重复定义业务设置。
Cookie、链接与私有配置均留在本地。公开别名表只含虚构示例，自己的别名可放 naming_aliases.local.json。

## 本地优先与校验

正常流程只读取必要元数据，优先找到相同作品的本地目录，识别页码、full 验证及本地修复，然后仅补缺失页。
可靠的新旧名称可以混合识别；无法确定的映射、冲突或外部变化明确报告，不整本重新下载代替判断。
Manifest 长期保存在画廊目录，保存身份、元数据、来源名、映射、哈希及验证记录。
full 检查结构、全部动画帧和 SHA-256；hash/quick 是显式的其他模式，不能等同于重新 full。

```powershell
py xeH.py --check-only -d temp_downloads --verify-mode serial --verify-cores 1 --verify-level full
py xeH.py --check-only -d temp_downloads --verify-mode parallel --verify-cores 4 --verify-level full
```

并行核心数须为当前进程可用核心；读取线程和 RAM 压缩输入预算是独立配置。
Ctrl+C 后重跑原命令或原脚本恢复；已完成图片级复用不承诺未完成 HTTP 响应的字节范围续传。

## 命名、格式与清理

默认沿用原标题；自定义规则可组合标题、ID、分类、语言、作者及标签。
图片支持补零页码及原名，目录/文件名同时遵守 UTF-8 字节与完整路径限制。
已有图片的命名检查与自动迁移各有开关；未完成事务必须先恢复，不要手工删除其记录。
原格式、转换、原图分辨率、范围及 ZIP 是不同选项，不互相替代。
成功清理只处理 full 验证后可确认归属的暂存/重复副本；保留原图策略继续生效。

## SMB 与日志

下载目录支持 UNC 或已连接的映射盘，使用当前 Windows 身份的共享权限。
示意路径为 `\\server\share\downloads\GalleryDownload`；它不是可直接访问的服务器，请填写自己的地址。
作品标题与阶段清晰分隔，后台明细独立；结束时汇总失败和警告，运行日志/报告按配置保留近期轮次。

详见 UNIFIED_CONFIG.zh.md、IMAGE_NAMING.zh.md、BACKGROUND_PRECHECK.zh.md 与 TESTING_ACCEPTANCE.zh.md。
公开与提交前注意事项见 PRIVACY.zh.md。
