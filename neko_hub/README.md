# Neko-Hub 24h 备用机中枢 (`OPPO PHJ110`)

运行在备用机 Ubuntu 24.04 `proot` + 宿主机 Termux 上的 24 小时陪伴中枢（端口 `8091`），与同机 `XiaoMusic (:8090)` 并行保活：

- **早安闭环**：缓存深圳（或配置城市）天气与雨伞提醒 + 汇总「今日待办」，供 ESP32 起床闹钟唤醒播报，并延迟固定 **15 音量**播放起床歌单（默认 `周杰伦`，无惩罚机制）。
- **全局小爱音量安全锁**：所有经过 `neko-hub` 的小爱音量调节均硬限制在 `1 ~ 15`。
- **24h SQLite 持久化**：个人记账本、无限便签/今日待办、猫娘长期记忆库。
- **局域网看家模式**：纯 Pillow 帧差移动侦测 + 本地相册网页（未布防时零拍照省电，不强制常亮屏）。
- **手机管理网页**：浏览器访问 `http://192.168.1.3:8091`。
- **24h 云端 MCP 工具**：`hub_ledger`、`hub_memory_todo`、`hub_morning_brief`、`hub_sentry`。
- **公网远程访问（FRP + Nginx 密码反代）**：在备用机 Termux 中执行 `FRP_SERVER=<ECS_IP> FRP_TOKEN=<TOKEN> bash setup_frpc_termux.sh`，将本地 `8091`（`neko-hub`）与 `8090`（`XiaoMusic`）经 TLS 加密隧道穿透至云端，并自动写入 `~/.termux/boot/start-frpc-boot.sh` 实现开机自启。
