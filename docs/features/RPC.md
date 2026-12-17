# 本地任务管理与 JSON-RPC

默认不启动 RPC 服务。需要在浏览器中管理任务时，在装好依赖的环境中运行以下命令。请先准备好个人配置和 Cookie。

```sh
python xeH.py --no-urls-file --rpc-interface 127.0.0.1 --rpc-port 8010 --rpc-open-browser True
```

浏览器打开本机的 `/ui/` 页面。若浏览器没有自动打开，可访问 `http://127.0.0.1:8010/ui/`。端口已占用时请换一个可用端口。命令中的 `--no-urls-file` 避免自动提交个人链接列表。按 Ctrl+C 正常结束程序。

页面和脚本由本机程序提供，无需下载外部网页资源。账户登录使用个人 Cookie。RPC 访问密钥则在 `User/config.py` 的 `advanced.rpc_secret` 中设置，建议配置独立的随机密钥并保持回环监听。页面不会自动填入密钥，输入后点击“刷新”。页面可提交画廊链接、查看页数和状态、暂停或恢复任务。提交真实链接会启动正常的网络任务。

## Local Web UI

Run the command above to start a loopback RPC server without automatically queuing the URL file. The bundled page lets you add galleries, view progress, pause and resume. Set an RPC secret in your personal profile. Enter it on the page, then select **Refresh**. The secret is separate from your site Cookie. Keep the service on loopback.

## JSON-RPC 2.0

Send a JSON POST to `/jsonrpc`. The first parameter array contains positional arguments, followed by an object for keyword arguments. With authentication enabled, prepend `token:` followed by the secret as the first positional argument. The example below assumes no secret.

```json
{"jsonrpc":"2.0","id":1,"method":"xeH.getInfo","params":[[],{}]}
```

| Method | Arguments after authentication |
|---|---|
| `xeH.getInfo` | None |
| `xeH.taskSummary` | None. Returns task IDs, titles, states and page counts |
| `xeH.addTask` | Gallery URL |
| `xeH.pauseTask` / `xeH.resumeTask` | Task GUID |
| `xeH.listTasks` | Optional state filter, such as `download` |
| `xeH.getImage` | Task GUID and optional inclusive page range such as `1,3` (pages 1 through 3) |

The browser view exposes a subset of the API. Keep credentials, task lists and download paths private.

## 带密钥的请求与常见操作

使用 POST 发送 JSON 到本机的 /jsonrpc。下面是示意请求。把 YOUR_RPC_SECRET 换成个人配置里的 RPC 密钥。没有启用密钥时删掉第一个数组中的凭据元素，保留两层数组和最后的对象。密钥不放在地址栏里。

```json
{"jsonrpc":"2.0","id":2,"method":"xeH.taskSummary","params":[["token:YOUR_RPC_SECRET"],{}]}
```

| 目的 | 方法 | 第一个数组中紧跟密钥的参数 |
|---|---|---|
| 取任务标识 | xeH.taskSummary | 无。取返回的 guid，和作品 GID 不同 |
| 加入队列 | xeH.addTask | 画廊 URL。会产生网络请求 |
| 暂停或继续 | xeH.pauseTask 或 xeH.resumeTask | 任务 guid |
| 查看页图 | xeH.getImage | 任务 guid 和可选范围字符串。单页用 "2"，连续三页用 "1,3" |
| 删除队列任务 | xeH.delTask | 任务 guid。运行中需先暂停。先核对 delete_task_files，开启会一并删除文件 |

getImage 返回本机相对地址。把它拼到服务根地址后可查看页面，在地址后加 ?w=320 可以请求缩略图。只有启用打包模式才会尝试从 ZIP 读图。把返回的地址视作私密信息。页面只提供常用队列操作，完整调用见 [RPC 实现](../../xeHentai/rpc.py) 和 [任务接口](../../xeHentai/core.py)。

旧版页面依赖外部脚本。当前页面和脚本由本地服务提供。打开 /ui/，粘贴单个链接后点击添加即可。无需浏览器用户脚本，也无需关闭浏览器安全检查。旧书签如有密钥片段请删除并更换密钥。收到 403 时核对密钥，400 检查 JSON 结构，404 检查路由、方法或图片是否存在。服务没有内置 TLS，请保持本机监听。
