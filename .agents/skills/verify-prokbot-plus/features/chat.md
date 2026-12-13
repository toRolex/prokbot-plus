# 看图、收通知、发消息和返回列表

用户能读到图片，给 Demo Bot 发送一条消息，并在手机上返回列表再打开它。

## Sub-features

- `chat-image` 显示截图。
- `chat-notify` 只提醒未显示的 Bot。
- `chat-send` 单次点击只送达一条消息。
- `chat-back` 返回列表并刷新后仍能重新进入。

## How to get to it (user POV)

先用带 Bot 的链接打开对话。在手机上按浏览器返回键，然后从列表选择 Demo Bot。

## Driving it with Playwright

Preconditions:

- 配对已通过，Demo Bot 对话包含示例截图。运行 `"$V"` 和 `"$V" --device "Android phone"`。
- **看图和通知** 在 `Conversation transcript` 中查找 `Demo screenshot`，图像自然宽度为 160。当前 Bot 和其他 Bot 各收到一次演示事件，只显示其他 Bot 的通知。
- **发送** 在 `.sand-prompt-form [contenteditable="true"]` 输入带设备名的问候，点击 `Send message`。检查 `steps.txt` 中的请求和唯一一条匹配的接收记录，以及 `*-chat.png`。
- **返回并刷新** 手机上返回后仍在网页端，出现 `grokbot-view-list`。检查 `*-list.png`。刷新后点击 `Demo Bot`，恢复 `grokbot-view-chat`。桌面刷新后仍能看到 Bot 行。

## Gotchas

图片缺失或发送记录重复都算失败。桌面的常驻侧栏不能证明手机返回历史正常。通知只验证页面逻辑，收件记录只证明消息到达模拟核心。
