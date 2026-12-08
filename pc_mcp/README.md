# Windows PC MCP 接入点 (`pc_mcp`)

为 `ESP32-S3 Gemini Neko` 提供的**无线 Windows 电脑遥控端**。通过 `xiaozhi.me` 云端 MCP WebSocket 接入点与小智联动：

- **ESP32 无需插在电脑上**：ESP32 正常插充电头即可，笔记本开机联网自动上线，关机或合盖时自动离线降级，**不改动也不影响 ESP32 原有固件和 19 个板端工具**。
- **零额外依赖 & 低 Token 占用**：纯 `ctypes` Win32/Core Audio COM + `websockets` + `python-dotenv`，仅暴露 4 个精简工具。

## 工具清单

| 工具名 | 常用语音示例 | 说明 |
| :--- | :--- | :--- |
| `pc_media_control` | “下一首歌 / 上一首 / 暂停音乐 / 播放音乐” | 发送 Windows 全局媒体键，兼容网易云、QQ 音乐、B 站等 |
| `pc_volume` | “电脑音量调到 40 / 电脑声音大一点 / 电脑静音 / 取消静音” | 读写 Windows 主音量与静音状态（与 ESP32 喇叭互不干扰） |
| `pc_power` | “电脑锁屏 / 关掉电脑屏幕 / 30 分钟后定时关机 / 取消定时关机” | 锁屏、熄屏、安全定时关机（1～720 分钟，禁止 0 秒直接关机） |
| `pc_open` | “打开微信 / 帮我开音乐 / 打开 B 站 / 打开嘉立创 / 打开计算器” | 扫描开始菜单/桌面快捷方式并匹配 `apps.json` 别名，安全屏蔽卸载项 |

### 自定义常用软件 / 网站别名

- 默认别名与常用网址配置在同目录 [apps.json](apps.json)（热加载，改完无需重启即可生效）。
- 如需添加个人私有路径或快捷方式，可在同目录新建 `apps.local.json`（格式同 `apps.json`，已在 `.gitignore` 中忽略，不会上传 GitHub）。

## 快速上手

1. **填写 `xiaozhi.me` MCP 接入点**
   - 复制本目录 `.env.example` 为 `.env`。
   - 登录 `xiaozhi.me` 控制台 → 进入你的智能体 → **MCP 设置**，复制 `wss://api.xiaozhi.me/mcp/?token=...` 填入 `.env` 的 `MCP_ENDPOINT=`。
2. **首次前台测试连接**
   - 双击 `run_console.bat`（或在终端运行 `D:\python3.11\python.exe server.py`），看到 `Connected to MCP endpoint successfully.` 即已连通。
3. **无黑窗后台运行**
   - 双击 `start_silent.vbs` 即可在后台静默运行（运行日志会写入同目录 `pc_mcp.log`，且已屏蔽 Token 输出）。
4. **设置 Windows 开机自启（可选）**
   ```powershell
   # 启用开机静默自启（写入当前用户 HKCU Run，无需管理员权限）
   powershell -ExecutionPolicy Bypass -File .\autostart.ps1 -Install

   # 查看自启状态 / 取消自启
   powershell -ExecutionPolicy Bypass -File .\autostart.ps1 -Status
   powershell -ExecutionPolicy Bypass -File .\autostart.ps1 -Uninstall
   ```

## 自检命令

```powershell
& "D:\python3.11\python.exe" .\server.py --self-test
```
