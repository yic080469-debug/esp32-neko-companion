# Neko Cloud Portal (AI Workspace + Mode A / Mode B Hub)

部署于阿里云香港 ECS（`2核 2GiB`）的超轻量私人云端中枢（常驻内存约 `52 MiB`）：

- **🤖 AI 干活工作台（OpenAI 兼容，默认硅基流动 DeepSeek）**：
  - 真实工具调用 Agent：一键生成 16:9 宽屏精美 **`.pptx` 幻灯片**（多主题 + 多版式）、**`.docx` Word 文档**、**`.xlsx` Excel 表格**、多文件代码编写、隔离沙盒运行 Python 验证、项目 `.zip` 打包下载、以及单文件 `.html` 在线预览。
  - 支持在网页内随时切换模型（`DeepSeek-V3.2` / `V4-Flash` / `V4-Pro` / `R1` 或自定义模型 ID）与修改 `Base URL / API Key`。
  - 支持多会话持久化与联动家中 `neko-hub` 摘要/待办。
- **Mode A（实时穿透代理）**：经 TLS 加密 FRP 隧道（`127.0.0.1:18091` / `127.0.0.1:18090`）实时操作家中 `neko-hub` 与 `XiaoMusic` 远程点歌台（全局安全音量 `≤ 15`）。
- **Mode B（云端镜像同步）**：备用机定时增量同步数据与按需手动抓拍的压缩照片至云端 SQLite 镜像库；家中断网自动降级只读镜像，绝不报 502。
- **统一 Cookie 鉴权**：带防爆破限流的独立登录页，配合 Nginx `auth_request` 与 `:8090` XiaoMusic 共享登录态。
