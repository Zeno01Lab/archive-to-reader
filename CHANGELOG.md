# Clipping Cabinet · 剪报夹

## v0.2.0-beta.2

- [Copy the Codex setup prompt](README.md#set-up-with-codex-on-windows) or run `Setup.cmd` in a new Windows source folder. The local test needs no account. Use `Start.cmd` after setup.

The [Windows wizard](desktop-bridge/README.md) lets a new user scan a single-use QR code and verify an empty signal on both screens before choosing how to handle clips. The test creates no archive job. Local storage is the initial choice. The desktop-only portable build includes the runtime and QR renderer. The complete source tree also offers Start.cmd.

- Configure the computer address and port, opt into a local Codex installation, paste your own conversation identifier, and optionally enable Chrome review or temporary-session preferences. A test receipt establishes connectivity only.
- Wizard-managed receivers run while the window is open, with explicit confirmation on subsequent starts. New settings preserve held items and do not redirect pending work. Changing the listen address or port revokes the web pairing. Legacy CLI setups retain their own service lifecycle.
- HTTP is for trusted private networks only. The wizard neither installs a firewall exception nor reads browser credentials. A first-run test does not require an account. Model delivery can use account quota.

### 中文更新说明

- [复制配置提示词](README.zh-CN.md#让-codex-帮你配置)，让电脑上的 Codex 下载源码、准备独立环境并运行自检。也可以自己运行 `Setup.cmd`。保留手动扫码和回执确认。

- 同一可信网络下先扫码、发空白测试信号、核对六位回执。新手可选仅暂存，不需要模型账号。
- 向导安装可以从面板再启用 Codex、修改对话或切回暂存。已暂存材料不会自动补发。旧版手动配置继续沿用原有启动方式。
- 配对信息在使用者本机生成。更换监听地址或端口后需要重配手机。发布时请分开提供干净的桌面便携包和完整源码包。

## v0.2.0-beta.1

This beta keeps the original reader, capture command and basic Android bridge. The optional [Windows desktop bridge](desktop-bridge/README.md) has its own local configuration, inbox and vault. Use the [phone guide](desktop-bridge/phone/README.md) for setup. The interface and detailed setup instructions for this component are in Chinese.

- Pair a phone browser, hold shares, merge duplicates, batch compatible posts or request an independent archive. Use a temporary session per batch or configure a fixed local Codex thread.
- Use the desktop panel to find notes by receipt, view progress and review failures. File transfer through an installed LocalSend app stays separate from archiving selected local files.
- Opt in to routing Xiaohongshu links from both desktop inboxes to your chosen thread for read-only Chrome review. This requires a compatible Codex setup and an authorized, signed-in browser. The app never signs in for you.
- Distinguish a delivery receipt from an indexed archive. Missing pages, unavailable media and conflicting reading scopes remain incomplete. Recheck receipts after a move or edit.
- Keep private configuration and exports out of the source ZIP. Check blank setup templates and public archive rules before building.

### 中文更新说明

- **手机收集**　浏览器扫码配对，支持先暂存、稍后归档。iPhone 有分享菜单配置说明和未签名模板，Android 可在本机生成导入包。
- **桌面整理**　按编号查收件、按批整理普通分享、核对重复项，支持固定对话和按批临时会话。文件互传与送给模型整理分开确认。
- **小红书核读**　在电脑上显式启用后，普通与配对入口都能把含小红书网址的材料送往指定对话，请求用已登录的 Chrome 核读正文和配图。默认关闭。
- **进度和回执**　手机在前台继续查询排队和合并记录。旧回执、已有缺口、找不到原笔记或索引会分别提示。固定对话写出的部分读取记录也会在阅读台标明节选。
- **打包检查**　源码包按文件清单生成。已审核的空白模板、归档规则若被改动，打包器会中止并提示复核。

### Compatibility · 使用边界

Use a trusted private network. Phone traffic uses HTTP. One web pairing is active at a time. Physical phone setup and a live model run still need validation on a fresh installation. No signed iOS shortcut, personal credentials or turnkey installer is included.

沿用旧版基础桥接时无需迁移。增强版使用独立的收件数据和笔记目录。请勿同时向两个接收器发送同一条材料。仅在可信私网使用，安装和授权由使用者在本机完成。详见[数据与授权说明](desktop-bridge/SECURITY.md)。
