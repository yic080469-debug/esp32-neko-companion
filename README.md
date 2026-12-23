# ESP32-S3 Gemini Neko AI 语音桌宠伴侣 (`xiaozhi-esp32`)

基于 `xiaozhi-esp32` v2.6.0 深度定制的 **ESP32-S3-N16R8** 桌面 AI 猫娘语音伴侣 / 赛博四驱战车，融合 **16 组猫娘动态表情/日常动作**、**6 色限时串门小猫分身**、**3 分钟慵懒桌宠节奏**、**猫娘主动语音叫醒闹钟**、**NVS 持久化便签**、**5 页桌搭 UI（含小爱音乐环形进度页）**、**9 珠 WS2812B 氛围灯环**、**双 MG90S 180° 云台**、**PCA9685 + TB6612 四驱战车底盘**、**板载 `:8080` Web 控制台与无线局域网 OTA**、**EC11 上下文交互**、**局域网/云端语音点歌联动小爱音箱**，以及配套 **PCB v2.0 / v3.0 零飞线一体板** 开源硬件方案。

---

## 核心功能亮点

1. **16 组 Gemini 猫娘动作 GIF (`160×160`) + 6 色 Q 版小猫 (`52×52`)**
   - 基础表情（8 组）：`idle`、`eat`、`grin`、`love`、`xd`、`wait`、`pout`、`sleepy`
   - 日常动作（8 组）：`eat_fish`（吃小鱼干）、`eat_cake`（吃草莓蛋糕）、`milktea`（喝珍珠奶茶）、`workout`（举哑铃健身）、`anime`（看平板追番）、`gaming`（手柄开黑）、`music`（听歌摇摆）、`stretch`（伸大懒腰）
   - 6 色小猫分身：`sakura`（樱花粉）、`mint`（薄荷青）、`orange`（奶橘）、`sky`（星空蓝）、`cream`（奶油白）、`hetero`（紫金异瞳），支持同屏最多 4 只巡逻跳跃。
2. **3 分钟慵懒自主桌宠引擎 & 表情防抖**
   - `SetEmotion()` 内置同表情去重与 `2.5s` 冷却防抖，避免频繁闪切。
   - 待机每 **3 分钟（180s）** 自主挑一次日常活动（持续 `35～45s` 后回归平静 `neutral` 呼吸）；部分活动会随机召唤 1～2 只不同颜色的小猫串门陪玩，活动结束自动退场；语音手动召唤小猫默认陪玩 **3 分钟** 后自动回家（传入 `duration_sec=0` 可常驻并写入 NVS）。
3. **猫娘主动语音叫醒闹钟 & NVS 持久化便签**
   - 支持定时闹钟（单次/每日重复）与倒计时提醒，到点自动解除晚安静音并触发 `WakeWordInvoke` 让猫娘开口叫醒或播报提醒；断网 7 秒内自动降级本地铃声。
   - 最多保存 3 条屏幕便签与 4 个闹钟至 NVS，断电不丢失。
4. **5 页桌搭 UI + EC11 旋钮编码器交互**
   - 页面：`AI猫娘` / `大字时钟` / `番茄钟` / `便签闹钟` / `小爱音乐`（番茄钟同款环形进度页：外圈歌曲进度弧、状态与歌单名、长歌名横向平滑滚动、实时 `MM:SS / MM:SS`，后台 FreeRTOS 异步拉取进度，语音点歌时不打断猫娘聊天页，语音切页或双击可查看）
   - EC11：短按对话或启停番茄、双击切页、长按摸摸猫娘/切换主题/重置番茄、旋转调音量/亮度/分钟。
5. **23 个模型可见 MCP 工具 + 板载 `:8080` 网页控制台（含无线 OTA）**
   - 桌面与番茄钟：`self.desk.switch_page`、`self.desk.night_mode`、`self.pomodoro.start/stop/get_status`
   - 闹钟与便签：`self.alarm.set`、`self.alarm.set_countdown`、`self.alarm.manage`、`self.memo.manage`
   - 猫娘互动与分身：`self.neko.pat`、`self.neko.feed`、`self.neko.status`、`self.neko.emote`、`self.neko.activity`、`self.neko.kittens`
   - 硬件声光电与战车：`self.led_ring.control`（9 珠 WS2812B 8 种光效）、`self.gimbal.control`（双轴舵机摇头/点头/撒娇）、`self.chassis.control`（四驱战车前进/后退/转向/急停）
   - 小爱音箱联动：`self.xiaoai.music`（对接 `XiaoMusic` 服务端，支持语音点歌、放歌单、切歌、停播、切播放模式、安全音量锁 ≤15、查当前播放与列歌单）
   - 系统内置：`self.get_device_status`、`self.audio_speaker.set_volume`、`self.screen.set_brightness`、`self.screen.set_theme`
   - 板载 Web (`:8080`)：灯环逐珠涂色、云台摇杆、**`🚗 战车` 虚拟摇杆 / 键盘 WASD / 蓝牙手柄 `Gamepad API` / 单轮测试与 NVS 校准**，以及 `POST /api/ota/upload` 无线局域网固件升级。

---

## 硬件引脚表 (`ESP32-S3-N16R8`)

| 模块 | 引脚 | ESP32-S3 GPIO | 说明 |
| :--- | :--- | :--- | :--- |
| `1.54" ST7789 240×240` | `SCK/MOSI/RST/DC/CS/BL` | `21 / 47 / 45 / 40 / 41 / 42` | SPI3，`3V3` 供电 |
| `INMP441` 麦克风 | `WS/SCK/SD` | `4 / 5 / 6` | I2S RX，`L/R→GND` |
| `MAX98357A` 功放 | `DIN/BCLK/LRC` | `7 / 15 / 16` | I2S TX，`I2S_STD_SLOT_BOTH` |
| `EC11` 旋转编码器 | `A/B/KEY` | `10 / 11 / 12` | `3V3` 供电（禁 5V） |
| `WS2812B` / 按键 / 双舵机 | `DIN` / `SW1,SW2` / `PAN,TILT` | `9` / `13,14` / `17,18` | 灯环串 `330Ω`，舵机独立 `5V_SERVO` |
| 四驱底盘 I2C 总线 | `SDA / SCL` | `8 / 38` | `PCA9685 (0x40)` → `TB6612FNG` + 预留 `ToF` |
| 视觉与应急扩展 | `CAM_TX/RX` / `SPARE_IO` | `1 / 2` / `39` | 预留方案 A `ESP32-S3-CAM` UART1 与备用 IO |

---

## 目录与编译烧录

- 板级源码：`main/boards/bread-compact-wifi-lcd/`（`config.h`、`compact_wifi_board_lcd.cc`、`neko_desk_display.h`、`neko_desk_state.h`、`xiaoai_music_client.h`、`neko_led_ring.h`、`neko_gimbal.h`、`neko_chassis.h`、`neko_led_web.h`）
- 电脑端无线 MCP：`pc_mcp/`（基于 `xiaozhi.me` 云端 WebSocket MCP 接入点实现无线电脑切歌/音量/锁屏/定时关机/打开软件与网站，不改动 ESP32 固件，见 [pc_mcp/README.md](pc_mcp/README.md)）
- 动图生成：`scripts/gen_neko_emojis.py`（可用环境变量 `NEKO_ASSETS_DIR` 指定素材目录）
- 硬件与 PCB v2.0 / v3.0：`hardware/pcb/`（`build_easyeda_v1.py` / `v2.py` / **`v3.py` 98×98mm 方案 B 真双轨物理隔离四驱战车零飞线一体板：42 器件含双 DC-005 独立供电 + 3×470uF + J_LED_PWR 3P 跳线 + TB6612 排母 + 4×KF301 电机端子 + EC11 独立净空 + 方案 A 摄像头干净 5V 口 + 双备用口，动力/电机线加粗 30/24 mil，手焊间距 ≥4.44mm、严格 DRC 0 错**，含已验证投板 `Gerber_ESP32_AI_Companion_v3.0B.zip`）、`hardware/photos/`（PCB v3.0B 焊装与四驱战车实拍图鉴）、`hardware/tests/`（MicroPython 硬件测试脚本）、`hardware/ESP32桌面AI语音伴侣采购与路线清单.md`
- PC 端视觉追踪控制台：`scripts/face_gimbal_studio.py`（`YuNet` + `SFace` 认主 + **`YOLO11n-Pose` CUDA GPU 骨骼追手**，支持追手 / 逗猫手优先 / 追脸、固定摄像头大行程直映云台与四驱底盘联动）

---

## 硬件实拍与接线图鉴（PCB v3.0B 赛博四驱战车）

| PCB v3.0B 主控与器件焊装 | 4 组 KF301 电机端子与排母特写 |
| :---: | :---: |
| ![PCB v3.0B 焊装实拍](hardware/photos/pcb_v3b_soldered_board.jpg) | ![4 组电机端子特写](hardware/photos/pcb_v3b_motor_terminals.jpg) |

| 四驱 4 轮对应 8 孔绿端子接线图 | TB6612 + PCA9685 + 双舵机接线标注 |
| :---: | :---: |
| ![四驱电机端子标注](hardware/photos/chassis_4wd_motor_wiring_guide.jpg) | ![TB6612 与 PCA9685 标注](hardware/photos/pca9685_tb6612_wiring_guide.jpg) |

| 全车模块合体实拍 | 18650 双 DC 真双轨隔离无线供电首航 |
| :---: | :---: |
| ![全车模块合体](hardware/photos/tank_full_assembly.jpg) | ![双 DC 电池供电首航](hardware/photos/tank_dual_dc_battery_run.jpg) |

```powershell
# 仅修改 C++ 代码时（有线，保留 NVS 与资源）：
idf.py build
idf.py -p COM7 app-flash

# 局域网无线 OTA 升级（免插数据线）：
curl.exe -X POST --data-binary "@build\xiaozhi.bin" "http://<ESP32_IP>:8080/api/ota/upload"

# 更新了 neko_emojis GIF 资源时（保留 NVS）：
idf.py build
idf.py -p COM7 flash
```

---

## 致谢与上游开源协议

- **固件底座**：基于开源项目 [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32)（MIT License），原版说明与完整许可协议请见 [README_UPSTREAM.md](README_UPSTREAM.md) 与 [LICENSE](LICENSE)。
- **Gemini 猫娘形象来源**：本项目中的 Gemini 猫娘基础立绘与表情差分素材源自开源桌宠项目 [yunjuanyunshu114-byte/antigravity-observer](https://github.com/yunjuanyunshu114-byte/antigravity-observer)（`Gemini 猫娘观察台 / gemini-neko-cockpit`，MIT License），并一并致谢其视觉参考上游 [Void-LifeStream/dsh-gemini-kitten-widget](https://github.com/Void-LifeStream/dsh-gemini-kitten-widget)。本项目在此基础上二次适配与扩展了 160×160 ESP32 屏显动图与日常动作。
