# 绅♂士♂站♂小♂爬♂虫

增强版 · [发布与更新说明](docs/RELEASE.zh.md) · 默认关闭更新。Git 工作区和安装版仅提示新版本。

[![Build Status](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/HoshinoArika/xeHentai/actions/workflows/tests.yml)

[English](README.md) [繁體中文](README.cht.md)

[xeHentai Web界面](https://github.com/fffonion/xeHentai-webui)

[用户目录与首次启动说明](User/README.md)

## 遇到异常时如何继续

仍然运行原来的 `User/download.bat` 或 `xeH.py`。网站出现明确的等待提示，或短时间连续返回无法使用的内容时，前后台会一同暂停发出新请求。收到 HTTP 200 仍需验证内容。等待结束后只放行一个必要请求，验证通过才继续。看到登录或验证提示时，请先在浏览器处理，再运行原入口。

- `request_control` 控制请求间隔、异常阈值和恢复次数。默认前后台共享请求时间线，图片传输可以并行。单独指定的元数据和图片间隔不能缩短公共间隔。
- `logging` 控制终端堆栈、异常诊断和网络统计。建议保留默认值，完整示例见 [config.example.py](examples/config.example.py)。
- `failed_urls.txt` 列出明确失败的链接，`pending_urls.txt` 列出暂停、取消、未执行及需要继续核对画质的链接。再次运行原链接列表即可复用已完成的页面。运行目录中的 `network_summary.json` 和 `diagnostic.log` 用于排查异常。
- 全局暂停后返回 3。CLI 用户取消返回 130，完整版批处理沿用取消时的非零结果，详细状态见 `run.json`。单个任务失败返回 1。
- 画质下载具有可信的强 ETag 和匹配的部分文件时可尝试字节续传。若服务器不支持或文件身份发生改变，重新获取该页。保留原有完整性和画质验证，校验完成前不覆盖旧图片。

## 本分支增加了什么

在原入口和完整版 `User/download.bat` 上增加：图片full完整性校验、本地优先复用及补缺、Manifest、可恢复的已有图片/目录改名、跨平台名称预算、后台预检查、SMB性能优化、按画廊分隔的日志及失败链接汇总、统一配置和近期记录清理。

正常启动默认自动精简下载目录中已有Manifest，已精简跳过，不额外读取图片或访问网站。

默认保留原版目录命名，公开配置模板提供可选的原标题补缺/紧凑后缀、ID+补零页码+原名、后台检查等组合。项目默认、模板和你的本机配置是不同层级；具体行为、限制及最新回归范围见 [完整改动记录](CHANGE_RECORD.zh.md)。

## 快速入门

下载质量默认沿用普通模式。可以分别选择缩放版和同尺寸转码版的处理方式，允许三项预算独立设为无限，遇到网站临时限制可自动等待。详见[画质配置与升级规则](docs/configuration/UNIFIED_CONFIG.zh.md#图片来源质量和已有图片升级)。

本分支需要 Python 3.10+ 与 Pillow 12+。在本仓库源码目录建立虚拟环境、安装 `requirements.txt`，首次运行 `User/download.bat` 自动创建个人文件，填写自己的 Cookie、URL文件和下载目录后，运行完整版 `User/download.bat`。原 `xeH.py` / 安装后的 `xeH` 入口继续可用；交互模式为 `xeH.py -i`。

逐步命令与配置差异见 [增强版使用说明](docs/features/SAFE_DOWNLOAD.zh.md)。上游发布页的旧可执行包不包含这里的增强功能。

- [精简压缩Manifest、字段取舍与旧格式迁移](docs/features/MANIFEST_FORMAT.zh.md)
- [统一配置、10轮日志与暂存清理](docs/configuration/UNIFIED_CONFIG.zh.md)
- [图片命名、页序识别与取消恢复](docs/features/IMAGE_NAMING.zh.md)
- [多链接后台预检查](docs/features/BACKGROUND_PRECHECK.zh.md)
- [测试验收要求](docs/testing/TESTING_ACCEPTANCE.zh.md) / [隐私与公开说明](docs/configuration/PRIVACY.zh.md)

## 详细说明

### 配置文件

首次运行 `User/download.bat` 初始化 `User/config.py`；已有配置保留。`xeHentai/config.py` 为项目默认值来源，日常不修改。

配置的优先级为 交互模式 > 命令行参数 > 用户config.py > 内置config.py。

常用参数: 

 - **daemon** 后台模式，仅支持posix兼容的系统，参见[运行模式](#运行模式)，默认为否
 - **dir** 下载目录，默认为当前目录
 - **download_ori** 是否下载原图，默认为否
 - **jpn_title** 是否使用日语标题，如果关闭则使用英文或罗马字标题，默认为是
 - **rename_ori** 将图片重命名为原始名称，如果关闭则使用序号，默认为否
 - **make_archive** 是否下载完成后生成zip压缩包，并删除下载目录，默认为否

高级参数: 

 - **proxy** 代理列表，参见[代理](#代理)。
 - **proxy_image** 是否同时使用代理来下载图片和扫描网页，默认为是
 - **proxy_image_only** 是否仅使用代理来下载图片，不用于扫描网页，默认为否
 - **rpc_interface** RPC绑定的IP，参见[JSON-RPC](#json-rpc)，默认为`localhost`
 - **rpc_port** RPC绑定的端口，默认为`None`
 - **rpc_secret** RPC密钥，默认为`None` (不开启RPC服务器)
 - **rpc_open_browser** RPC服务端启动后自动打开浏览器页面，默认为是
 - **delete_task_files** 是否删除任务时同时删除下载的文件，默认为否
 - **download_range** 设置下载的图片范围，参见[下载范围](#下载范围)
 - **scan_thread_cnt** 扫描线程数，默认为`1`
 - **download_thread_cnt** 下载线程数，默认为`5`
 - **download_timeout** 设置下载图片的超时，默认为`10`秒
 - **low_speed_threshold** 设置最低下载速度，低于此值将换源重新下载，单位为KB/s，默认为`10`
 - **ignored_errors** 设置忽略的错误码，默认为空，错误码可以从`const.py`中获得
 - **auto_update** 自动检查更新，`check` 仅检查更新，`download` 下载更新，`off` 关闭检查；默认为`off`
 - **update_beta_channel** 设置是否更新到测试版，默认为否
 - **log_path** 日志路径，默认为`eh.log`
 - **log_verbose** 日志等级，可选1-3，值越大输出越详细，默认为`2`
 - **save_tasks** 是否保存任务到`h.json`，可用于断点续传，默认为否
 

### 命令行模式
```
用法: xeH [-u USERNAME] [-k KEY] [-c COOKIE] [-i] [--daemon] [-d DIR] [-o]
           [-j BOOL] [-r BOOL] [-p PROXY] [--proxy-image | --proxy-image-only]
           [--rpc-interface ADDR] [--rpc-port PORT] [--rpc-secret ...]
           [--rpc-open-browser BOOL] [--delete-task-files BOOL] [-a BOOL]
           [--download-range a-b,c-d,e] [-t N] [--timeout N]
           [--low-speed-threshold N] [-f] [--auto-update {check,download,off}]
           [--update-beta-channel BOOL] [-l /path/to/eh.log] [-v] [-h]
           [--version]
           [url [url ...]]

绅♂士下载器

必选参数:
  url                   下载页的网址

可选参数:
  -u USERNAME, --username USERNAME
                        用户名
  -k KEY, --key KEY     密码
  -c COOKIE, --cookie COOKIE
                        Cookie字符串, 如果指定了用户名和密码, 此项会被忽略
  -i, --interactive     交互模式, 如果开启后台模式, 此项会被忽略 (默认: False)
  --daemon              后台模式 (默认: False)
  -d DIR, --dir DIR     设置下载目录 (默认: 当前目录)
  -o, --download-ori    是否下载原始图片（如果存在）, 需要登录 (默认: False)
  -j BOOL, --jpn-title BOOL
                        使用日语标题, 如果关闭则使用英文或罗马字标题 (默认: True)
  -r BOOL, --rename-ori BOOL
                        将图片重命名为原始名称, 如果关闭则使用序号 (默认: False)
  -p PROXY, --proxy PROXY
                        设置代理, 可以指定多次, 当前支持的类型: socks5/4a, http(s), glype.
                        代理默认只用于扫描网页 (默认: 空)
  --proxy-image         同时使用代理来下载图片和扫描网页（默认: True)
  --proxy-image-only    仅使用代理来下载图片, 不用于扫描网页 (默认: False)
  --rpc-interface ADDR  设置JSON-RPC监听IP (默认: localhost)
  --rpc-port PORT       设置JSON-RPC监听端口 (默认: None)
  --rpc-secret ...      设置JSON-RPC密钥 (默认: None)
  --rpc-open-browser BOOL
                        RPC服务端启动后自动打开浏览器页面 (默认: True)
  --delete-task-files BOOL
                        删除任务时同时删除下载的文件 (默认: False)
  -a BOOL, --archive BOOL
                        下载完成后生成zip压缩包并删除下载目录 (默认: False)
  --download-range a-b,c-d,e
                        设置下载的图片范围, 格式为 开始位置-结束位置, 或者单张图片的位置, 使用逗号来分隔多个范围, 例如
                        5-10,15,20-25, 默认为下载所有
  --low-speed-threshold N
                        设置最低下载速度，低于此值将换源重新下载 (默认: 10 KB/s)
  -t N, --thread N      下载线程数 (默认: 5)
  --timeout N           设置下载图片的超时 (默认: 10秒)
  -f, --force           忽略配额判断, 继续下载 (默认: False)
  --auto-update {check,download,off}
                        检查并自动下载更新 (默认: off)
  --update-beta-channel BOOL
                        是否更新到测试分支 (默认: True)
  -l /path/to/eh.log, --logpath /path/to/eh.log
                        保存日志的路径 (默认: eh.log)
  -v, --verbose         设置日志装逼等级 (默认: 2)
  -h, --help            显示本帮助信息
  --version             显示版本信息

```

如果参数未指定, 则使用config.py中的默认值；否则将覆盖config.py设置的值。

### JSON-RPC

在指定`rpc_interface`和`rpc_port`后, xeHentai会启动RPC服务器。使用[JSON-RPC 2.0](http://www.jsonrpc.org/specification)标准。典型的请求如下：

```
$ curl localhost:8010/jsonrpc -d '{"jsonrpc": "2.0", "id": 1, "method":"xeH.addTask", "params":[[args],{kwargs}]}'
{"jsonrpc": "2.0", "id": 1, "result": "36df423e"}
```

`rpc_secret`可用于提高安全性。如果`rpc_secret`设置为**hentai**, 则需在params中带上这个值：
```
$ curl localhost:8010/jsonrpc -d '{"jsonrpc": "2.0", "id": 1, "method":"xeH.addTask", "params":["token:hentai",[args],{kwargs}]}'
{"jsonrpc": "2.0", "id": 1, "result": "36df423e"}
```

其中`method`为调用的方法，必须以**xeH.** 开头。在[core.py](xeHentai/core.py)的xeHentai类中，所有不以下划线`_`开头的方法均可以通过RPC调用，但需将方法名的下划线命名法改为驼峰命名法。如`add_task`需改为`addTask`。

参数列表请参阅xeHentai类。

如果浏览器安装了用户脚本插件，可以[下载xeHentaiHelper.user.js](http://dl.yooooo.us/userscripts/xeHentaiHelper.user.js)，将会在页面上添加`Add to xeHentai`链接，以支持将当前页面添加到xeHentai中。Chrome用户需要安装[Tampermonkey](https://chrome.google.com/webstore/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo)，
Firefox用户需要安装[Greasemonkey](https://addons.mozilla.org/en-US/firefox/addon/greasemonkey/)，Opera和傲游用户需要安装暴力猴。

**由于绅士站启用了https，而rpc走的是http，所以chrome用户需要点击地址栏右侧盾牌，选择“加载不安全的脚本”**

### 运行模式

如果通过命令行或交互模式指定了下载url，xeHentai会在下载完成`h.json`中存储的任务（如果存在）及指定的url后退出。

如果命令行没有指定url，xeHentai将会在完成存档`h.json`中的队列（如果存在）后继续等待。

如果指定了后台模式（`-d`或设置`daemon`为`True`），xeHentai将会在保持后台运行。

### 代理

目前支持三种模式的代理: 

 - socks代理，如`socks5h://127.0.0.1:1080`；如果需要在客户端解析DNS，请使用`socks5://127.0.0.1:1080`。
 - http(s)代理，如`http://127.0.0.1:8080`。
 - glype代理，如`http://example.com/browse.php?u=a&b=4`。请根据实际情况修改`b`的名称。glype是目前使用最广的php在线代理，使用时请取消勾选“加密url(Encrypt URL)”、取消勾选“移除脚本 (Remove Scripts)”、勾选“允许cookies (Allow Cookies)”后随意打开一个网页，然后把网址粘贴进来

可以指定多个代理，格式如`['socks5h://127.0.0.1:1080', 'http://127.0.0.1:8080']`。

默认情况下代理会被用于扫描网页和下载图片。如果不需要使用代理下载图片，请在配置文件中设置`proxy_image`为**False**。

如果使用代理仅用于突破封锁的目的，则此项可以设置为`False`；如果需要保证隐私，请将此项设置为`True`。使用glype代理的用户建议将此项设为`False`。

如果仅需要使用代理下载图片，不需要扫描网页，请在配置文件中设置`proxy_image_only`为**True**，或者在运行时加上`--proxy-image-only`参数。如果在配置中的`proxy_image`和`proxy_image_only`均为**True**，则`proxy_image`将被忽略。

### 下载范围

下载范围的格式为使用`开始位置-结束位置`，例如`5-10`表示下载第5到第10张图片，包括第5和第10张；或者单个位置，例如`15`表示下载第15张图片。

可以通过逗号来分割多个范围，例如`5-10,15`表示下载第5到第10张图片以及第15张图片。

如果不输入下载范围，则默认下载所有图片。


## 其他说明

### 配额

直接从服务器及镜像途径下载的图片计入配额，从H@H下载的不计算；下载新发布的、冷门的漫画以及原图更有可能消耗配额，下载热门漫画基本不消耗配额

## License

GPLv3
***
![@fffonion](http://img.t.sinajs.cn/t5/style/images/register/logo.png)[@fffonion](http://weibo.com/376463435)&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;![Blog](https://s.w.org/about/images/logos/wordpress-logo-32-blue.png)&nbsp;&nbsp;[博客](https://yooooo.us)


## 增强功能的进一步说明

性能、RAM及动画校验原理见 [性能说明](docs/performance/PERFORMANCE_OPTIMIZATION.zh.md) 和 [动画校验说明](docs/features/ANIMATION_VERIFICATION.zh.md)；取消与日志要求见 [取消恢复](docs/testing/CANCELLATION_REVIEW.zh.md)、[日志说明](docs/testing/LOGGING_REVIEW.zh.md)。具体改动和最新验证范围统一记录在 [CHANGE_RECORD.zh.md](CHANGE_RECORD.zh.md)，个人原始运行记录不公开。
