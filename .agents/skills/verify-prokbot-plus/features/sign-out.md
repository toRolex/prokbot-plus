# 退出当前浏览器

用户退出后，即使直接打开旧对话地址也必须重新配对。

## Sub-features

- `logout-confirm` 通过设置确认退出。
- `logout-reopen` 重新打开旧地址并确认设备已撤销。

## How to get to it (user POV)

打开账户菜单，选择 Settings，然后选择 Sign Out。

## Driving it with Playwright

Preconditions:

- 运行 `"$V"`。桌面浏览器已配对且只有当前一个网页设备。
- **确认退出** 在 `.sand-settings-layout` 点击 `Sign Out`，在 `alertdialog` 内点击 `Sign out`。登录页重新显示 `#web-code`。
- **重开地址** 直接访问 `/web/renderer/index.html`，仍然回到登录页。检查 `*-signed-out.png` 和日志中的 `Device revoked`。夹具读回的唯一网页设备必须已有撤销时间。

## Gotchas

1.1.0 用工作区名称标记账户按钮，0.71.2 使用 `Open account menu`。刷新、关闭标签或删除浏览器资料都不能代替退出操作。手机流程不执行该项。
