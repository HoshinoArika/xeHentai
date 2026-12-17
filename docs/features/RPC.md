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
| `xeH.getImage` | Task GUID and optional page selection such as `1,3` |

The browser view exposes a subset of the API. Keep credentials, task lists and download paths private.
