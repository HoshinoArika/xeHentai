# 版本、更新与发布

本分支沿用原来的平铺布局。日常入口是 [完整版脚本](../User/download.bat)，个人配置和输入仍在 User 目录。内置默认与 [公开模板](../examples/config.example.py) 均关闭更新。

## 识别版本

运行 `python xeH.py --version` 或安装后的 `xeH --version`。本分支版本由 xeHentai/version.py 管理。常规 Git 检出还会尽量显示提交短号，未提交的改动不会改变短号。批处理整轮固定使用启动时的程序版本，即使后续准备了新版也留到下轮。每轮 run.json 的 build 字段保存程序版本、提交号、Python 和平台。独立包无法获得提交号时该字段为 null。

## 自动更新

在 User/config.py 的 advanced 组配置 auto_update。临时覆盖可传 `--auto-update off`、`check` 或 `download`。

| 设置 | 行为 |
|---|---|
| off | 不检查远端，不加载下载缓存。源码包直接使用自带程序。 |
| check | 只提示当前分支的较新发布。 |
| download | 独立源码包下载符合条件的更新并在下次启用该模式时加载。Git 工作区和通过 pip 安装的命令只提示。 |

只查询 [本分支 Releases](https://github.com/HoshinoArika/xeHentai/releases) 最近 100 条发布记录，跳过草稿。默认只比较正式版。update_beta_channel=True 可加入测试版。版本使用 X.Y.Z 或 X.Y.ZbN 等格式，标签加 v 前缀。只选择高于当前版本且通过校验的发布包。帮助、历史日志回放等显示命令不读取私人输入。查看自带版本时可直接运行 `--version`。

发布附件须与标签匹配，名为 xeHentai-X.Y.Z.zip，且 GitHub API 提供 SHA-256 摘要。没有合格附件时只提示。下载附件时只接受 GitHub 及指定附件域名上的 HTTPS 地址，每次跳转前重新检查，最多跟随 5 次。下载及解压内容各限 32 MiB。通过摘要、版本、必需模块和 ZIP 完整性校验后，原子写入程序目录的 .xeh-update-摘要.zip 和 .xeh-update.json。缺少网络、续传或本地管理页等运行模块的包不会替换已有更新指针。缓存损坏或导入失败则使用原程序。摘要用于校验下载完整性，信任来源为 GitHub 上的本仓库发布账号，不提供独立的作者签名。请勿将程序放入不受信任的可写目录。

缓存只更新 Python 包。涉及启动器、依赖或个人模板变化时，请下载完整新包或使用 Git 更新，保留个人目录。退出所有进程后可移走更新指针和关联缓存来回退。更新不覆盖已有程序、个人配置或图库。Git 工作区建议用 GitHub Desktop 管理更新。

## 命令参考的维护

从源码根目录运行下面两条命令。第一条根据当前参数解析器、三种语言的 CLI_HELP 和项目内置配置重新生成[简体](CLI.zh.md)、[繁体](CLI.cht.md)和[英文](CLI.md)参考。第二条核对参考表、入口链接和使用示例。它们不需要个人输入。修改参数、枚举、默认值或翻译后，请一起提交更新的表格。启动脚本内部的四个桥接参数不会进入公开帮助。

```sh
python -B tools/cli_reference.py
python -B -m unittest tests.test_cli_reference
```

## 开发与构建

在当前分支干净的检出目录执行。Python 3.10 以上，运行依赖集中在 requirements.txt，pyproject.toml 读取同一文件。用于打包的 setuptools 要求 77 以上。

```shell
python -m pip install -r requirements.txt
python -m pip install build
python tools/check_privacy.py
python tools/check_docs.py
python tools/run_tests.py
python -m build
python tools/build_release.py
```

先运行配置覆盖检查 `python -B -m unittest tests.test_config_coverage -v`。未配个人文件时个人项会跳过。自动回归使用临时配置，不启用 SMB 或真实终端模式。真实 SMB 与终端另按[验收指南](testing/TESTING_ACCEPTANCE.zh.md)执行。不要使用私人 Cookie 做发布测试。

构建工具从 Git 跟踪清单选择源码、说明、模板、图标、原入口及公开启动器。只将明确允许的文件写进独立 ZIP。不要压缩整个工作目录。对 dist 目录内每个 ZIP、wheel 和源码包运行 `python tools/check_privacy.py 文件路径`，发布前人工检查清单。扫描覆盖常见凭据、真实链接格式、路径和本地记录，不能替代人工复核。

GitHub Actions 的 tests、privacy、package 分别执行跨平台测试、公开文件检查和打包安装。手动 release 流程只生成可供审核的附件，不创建标签、推送、上传到 PyPI 或发布 GitHub Release。确认检查通过后由维护者决定发布。
