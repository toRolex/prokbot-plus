# 用配对码打开指定 Bot

用户打开分享给自己的 Bot 链接时，登录后应进入该对话。

## Sub-features

- `pair-invalid` 拒绝无效配对码。
- `pair-link` 接受带空格的小写输入，并保留目标 Bot。

## How to get to it (user POV)

在未配对的桌面或手机浏览器打开网页端的 `/web/?agent=demo`。

## Driving it with Playwright

Preconditions:

- 设备列表为空，Demo Bot 存在。运行 `"$V"` 和 `"$V" --device "Android phone"`。
- **打开链接** 检查跳转到 `/web/login?agent=demo` 且 `#web-code` 可见。检查 `*-sign-in.png`。
- **输入错误码** 按 Enter 后 `#web-message` 显示 `Pairing code is invalid, used or expired`。
- **输入新码** 用演示配对码的小写加空格形式输入，确认输入框已规范化，按 Enter。`POST /web/api/pair` 返回 201。进入 `/web/renderer/index.html`，能看到 `Conversation transcript` 和演示图片。

## Gotchas

只由夹具生成本次配对码。不要抄录配对码或重新使用旧码。仅看到登录页或空白聊天框不能证明深链接生效。
