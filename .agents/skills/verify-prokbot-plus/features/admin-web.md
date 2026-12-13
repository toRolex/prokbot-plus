# 管理员打开和停用网页版

管理员可以直接在当前浏览器打开网页版，再通过开关停止访问。

## Sub-features

- `admin-open` 从管理页进入新标签。
- `admin-legacy` 旧入口跳转到独立网页端。
- `admin-disable` 停用后用户看到停用提示。

## How to get to it (user POV)

在管理页选择网页版，点击在此浏览器打开。也可以访问管理端口下的旧 `/web/` 链接。回到管理页可关闭网页版。

## Driving it with Playwright

Preconditions:

- 运行 `"$V"`，桌面退出流程已结束，演示管理账户已初始化，网页包已安装并启用。
- **打开** 进入 `/admin?view=web-client`，通过 `#auth-password` 登录。检查 `#web-client-bundle` 的版本和 `#web-client-url`。点击 `#web-client-open` 后新标签页显示 `Demo Bot`，无需输入配对码。
- **走旧入口** 打开管理端的 `/web/`，断言浏览器落在独立网页端的 `/web/renderer/index.html`。
- **关闭** 点击 `#web-client-enabled`，打开按钮变为不可用。访问网页端首页，检查 `#web-status` 含 `not enabled` 及 `*-disabled.png`。

## Gotchas

两个页面的端口必须不同。新标签能看到 Demo Bot 才算打开成功。只在停用提示已验证后由夹具复原开关。不得在日常 Host 上执行。
