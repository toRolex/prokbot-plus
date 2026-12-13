---
name: verify-prokbot-plus
description: 在本地用 Playwright 验证 ProkBot Plus 网页客户端与 Host 管理页。适用于改动网页桥接、配对登录、消息发送、手机导航、退出或管理页网页版入口后的行为验收。
---

从仓库根目录执行。先读 [功能地图](features/README.md)，按改动选入口。这个技能驱动实际 Host HTTP 服务和网页界面。桌面原生应用、iOS、Android 外壳、Docker 部署和真实模型调用需要各自验收。

## Launch

需要 Node.js 22.12+、pnpm、uv 和用户已有的原版 Windows 安装包。默认验证 1.1.0。首次准备依赖时执行以下命令，已有匹配的依赖和浏览器可跳过安装。

```sh
pnpm install --frozen-lockfile
npm ci --prefix host/server --omit=dev --ignore-scripts
uv run --no-project --python 3.12 --with playwright==1.48.0 playwright install chromium
```

先检查当前 TS 与交付产物是否一致。默认读取 Git 忽略的 `inputs/Grok_Bot_1.1.0_Setup.exe`。安装包在别处时，把 `PROKBOT_WEB_TEST_SOURCE` 设为实际位置。缺少原包就报告缺失的版本，不上传或分发原包。

```sh
pnpm check:generated
V=.agents/skills/verify-prokbot-plus/verify.py
"$V" --doctor
```

每条命令独立启动和关闭实例。脚本用 `web/patchers/patch.mjs --source` 在临时目录构建界面包，再经 `web/tests/fixture-host.mjs` 创建空数据目录、初始化管理员、安装界面包并启动 Demo Bot。管理、网页和模拟核心分别监听随机回环端口。只读检查通过后打印 `READY` 和本次子进程 PID。实例、浏览器上下文、临时目录和证据目录各自独立，可以并行运行。依赖安装和 TS 生成不能与验收并行。

## Doctor

异常时先跑 `"$V" --doctor`。它新建隔离环境，在里面只做读取检查，然后退出。每次正式操作前都会在同一个实例自动执行相同检查。

- 只接受本次子进程从管道报告的回环地址。管理端与网页端必须分开。
- 管理端 `GET /healthz` 必须返回 `ok` 和 `initialized`。网页端 `GET /web/api/session` 必须可用、未配对且版本与刚构建的 ZIP 一致。演示设备列表必须为空。
- `PASS doctor` 只证明初始状态合格。浏览器能否登录、发送消息、退出要靠 Drive 确认。禁止改接现网端口或复用日常浏览器资料。

## Drive

```sh
"$V"
"$V" --device "Android phone"
```

第一条运行 Windows Chrome 的配对、聊天、退出和管理页流程。第二条运行 Pixel 7 浏览器布局，覆盖返回列表、刷新和重新进入。设备名须与 `web/tests/browser-flows.py` 的 `devices()` 完全匹配。选中的引擎无法启动就算失败。要验证 iPhone 网页布局，先用上面的安装命令把 `chromium` 换成 `webkit`，再运行 `"$V" --device iPhone`。模拟设备不能证明原生应用可用。

## Evidence

每次启动打印独立的 `.cache/verify-prokbot-plus/run-*/`。保留 `steps.txt` 和同目录的 PNG。汇报设备、版本、ZIP 摘要、实际点击、请求结果、读取到的副作用和未覆盖入口。只接受退出码 0 且日志含 `CLEAN` 和对应设备的 `PASS`。配对前、对话和列表各有一张截图，桌面另有退出和停用截图。失败时保留已产生的记录，报告最后一步及错误。不要保存原始网络包、口令、配对码或带票据的地址。

所有用户动作都通过网页完成。夹具只负责前置数据、生成演示配对码、模拟外部通知与核心响应、读取收件记录和复原开关。真实 Host 处理配对、网页请求与设备撤销。通知使用浏览器替身，核心只接收消息，不生成模型回复。不能用控制接口直接写入期望状态，也不能把 HTTP 200 或一张截图当成完整证明。

## Cleanup

成功和异常退出都由脚本关闭浏览器上下文、关闭自己启动的夹具标准输入，等待夹具删除数据并退出。超时只终止该子进程并报告失败。临时目录包含本次 ZIP，退出时删除。证据始终保留在上面的独立目录。禁止按进程名清理或删除其他运行目录。

## Helpers

[verify.py](verify.py) 是唯一入口。上面的命令使用其 uv 启动行。也可以传 `"$V" --source "$PWD/inputs/Grok_Bot_0.71.2_Setup.exe"` 单独验证回退版本。Windows 或不支持多参数启动行的环境用 `uv run --no-project --python 3.12 --with playwright==1.48.0 python -B "$V"` 加相同参数。选择器、设备及行为断言复用 [browser-flows.py](../../../web/tests/browser-flows.py)。
