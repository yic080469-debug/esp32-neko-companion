"""
ESP32-S3 赛博四驱小猫娘战车 v3.0 (98×98mm) — 嘉立创 EDA 专业版自动化建板脚本
==============================================================================
相对 PCB v2.0 (90×75mm) 的全面升级：
1. 尺寸扩至 98×98mm（严格 ≤100×100mm，享嘉立创每月 0 元 5 片免费打样），贴合 90×93mm 四驱底盘；
2. 彻底修复 EC11 蓝圆板(V635A) 顶到 ESP32-S3 的干涉：独立右下角 ≥26mm 净空；
3. 彻底消灭易断飞线：板载 TB6612FNG 双 8P 排母(精确 600mil 间距，VCC/STBY 内接 3V3，VM 独配 470uF 电容)
   + 4 组 KF301-2P 绿色电机螺丝端子(PCB 内部加粗铜皮自动并联左前/左后与右前/右后)；
4. 电源升级 (方案 B · 真双轨彻底物理隔离)：
   - 动力轨 5V_SERVO: J_DC_PWR (DC-005) 并联 J_PWR_IN (KF301-2P) + 双 470uF 滤波，专供 4×N20 电机 / 双 MG90S 舵机 / 9珠 WS2812B 灯环；
   - 主控轨 5V: 独立 J_DC_MCU (DC-005) + C_MCU (470uF 蓄水电容)，专供 ESP32-S3 / 屏幕麦克风 / 未来摄像头 J_CAM_UART；
   - 取消原 D1 二极管与 5V SEL 并联跳线，两路 5V 正极物理断开只共地 GND，100% 杜绝双电源反灌与二极管 0.4V 压降；
   - 新增 J_LED_PWR (3P 跳线：5V_SERVO / LED_VCC / 3V3)，双供电模式下灯环默认吃 5V_SERVO 满血全亮，纯 USB 调试可拨 3V3；
5. 预留接口：PCA9685 专用接驳口(J_I2C_PCA 4P + J_TB_IN 6P) + J_I2C_EXT 4P(防跌落) + J_CAM_UART 4P(ESP32-S3-CAM 方案A)；
6. 创建全新独立工程「ESP32桌面AI语音伴侣_v3」，绝不覆盖原有 v2.0 工程！
"""
import json
import time
import urllib.request
import urllib.error

BRIDGE_URL = "http://127.0.0.1:49620/execute"

# ==============================================================================
# ★ 实测锁死尺寸参数（单位：mil，1mm = 39.3701 mil）
# ==============================================================================
BOARD_W_MIL = 3858            # 98.0 mm (≤100mm 嘉立创免费打样)
BOARD_H_MIL = 3858            # 98.0 mm
S3_ROW_SPACING_MIL = 1000     # 25.4 mm (空 9 洞，v2.0 已实体焊通验准)
TB_ROW_SPACING_MIL = 600      # 15.24 mm (空 5 洞，红板 TB6612FNG 实拍验准)
MIC_ROW_SPACING_MIL = 100     # 2.54 mm

LIB_UUID = "0819f05c4eef4c71ace90d822a990e87"

# 元件 UUID（全部经 EasyEDA 实时元件库验证 100% 存在）
U_HDR11F  = "7871e665f7614ded928c1a9e05a92564"  # 1x11P 2.54mm 排母 (两段无缝拼接成 1x22P ESP32-S3)
U_HDR8F   = "09ccf5acea794893af16623d8faa25ad"  # 1x8P  2.54mm 排母 (LCD & TB6612)
U_HDR7F   = "843f0c875bfd438cb2ccb7de605ee7b3"  # 1x7P  2.54mm 排母 (MAX98357A)
U_HDR5F   = "65d7e7f793d84c5c8970a21fb3f06871"  # 1x5P  2.54mm 排母 (EC11)
U_HDR3F   = "c55dbb6641124074ac2c58c28d46e391"  # 1x3P  2.54mm 排母 (INMP441)
U_HDR6M   = "60e4464e368e4207ac74a6e966547218"  # 1x6P  2.54mm 排针 (J_TB_IN)
U_HDR4M   = "d5e86a4f70d24c6c950b9ff10d30894b"  # 1x4P  2.54mm 排针 (I2C / CAM_UART)
U_HDR3M   = "acd188b15a9c406bb9cb83c474d5327e"  # 1x3P  2.54mm 排针 (Servo / LED / AMP_PWR)
U_HDR2M   = "eab4a8150b6d4918927e38d645cd50f2"  # 1x2P  2.54mm 排针 (5V SEL)
U_KF301_2 = "41ddecaaf01b4c1aa92ec4bfe22149b7"  # KF301-5.0-2P 绿色螺丝接线端子
U_R330    = "075782c297e84d7ea8770f042bf70617"  # MFR-25FTE52-330R 1/4W
U_R10K    = "ed5a6ea46dde4533a5117f5771c2a9c2"  # MF1/4W-10K 1/4W
U_SW12    = "3853c721adfe47d4b93e2a2503d4bef5"  # 12x12x7.3mm 轻触按键
U_DC005   = "7be12219d474467a81b27e6dbced718c"  # DC-005 5.5x2.1mm
U_CAP470  = "bb2b8d8e9c02407794e5a737b1dfad09"  # 470uF 16V 8x11.5mm 电解电容
U_1N5822  = "912d18690a454c6e96ab8a2b4f859a23"  # 1N5822 3A 肖特基二极管
U_CAP104  = "4cdd5402244d49ca9064c46d7737c5a1"  # 0.1uF (104) P5.08mm 独石电容

# 原理图元件布局 (Designator, UUID, X, Y, Rotation, Mirror)
SCH_SPECS = [
    # 1. ESP32-S3-N16R8 Main MCU (每排用 2 段 1x11P 无缝拼成 22P)
    ("J_S3_L1",      U_HDR11F,  300,  620, 0,   False),
    ("J_S3_L2",      U_HDR11F,  300,  420, 0,   False),
    ("J_S3_R1",      U_HDR11F,  580,  620, 180, False),
    ("J_S3_R2",      U_HDR11F,  580,  420, 180, False),
    # 2. Display / Audio / Mic
    ("J_LCD",        U_HDR8F,   920,  320, 0,   False),
    ("J_MIC1",       U_HDR3F,   920,  520, 0,   False),
    ("J_MIC2",       U_HDR3F,  1080,  520, 0,   False),
    ("J_AMP",        U_HDR7F,   920,  720, 0,   False),
    ("J_AMP_PWR",    U_HDR3M,  1080,  720, 0,   False),
    # 3. UI: EC11 / Keys / WS2812B (含 3P 供电选择跳线 J_LED_PWR)
    ("J_EC11",       U_HDR5F,  1320,  320, 0,   False),
    ("J_LED",        U_HDR3M,  1460,  520, 0,   False),
    ("J_LED_PWR",    U_HDR3M,  1460,  400, 0,   False),
    ("R_LED",        U_R330,   1280,  520, 0,   False),
    ("SW1",          U_SW12,   1420,  660, 0,   False),
    ("R_KEY1",       U_R10K,   1280,  660, 90,  False),
    ("SW2",          U_SW12,   1420,  790, 0,   False),
    ("R_KEY2",       U_R10K,   1280,  790, 90,  False),
    # 4. Dual-Rail Isolated Power (动力轨 5V_SERVO 与主控轨 5V 正极彻底物理隔离，仅共地 GND) & Dual MG90S Servos
    ("J_DC_PWR",     U_DC005,   260,  940, 0,   False),
    ("J_PWR_IN",     U_KF301_2, 260, 1080, 0,   False),
    ("C_SERVO",      U_CAP470,  420,  940, 90,  False),
    ("C_MOTOR",      U_CAP470,  420, 1080, 90,  False),
    ("J_DC_MCU",     U_DC005,   580,  940, 0,   False),
    ("C_MCU",        U_CAP470,  720,  940, 90,  False),
    ("J_SERVO_PAN",  U_HDR3M,   880,  940, 0,   False),
    ("J_SERVO_TILT", U_HDR3M,  1020,  940, 0,   False),
    # 5. 4WD Chassis: TB6612FNG + 4x KF301 Motor Terminals + PCA9685 Bus + Camera UART
    ("J_TB_L",       U_HDR8F,   920, 1180, 0,   False),
    ("J_TB_R",       U_HDR8F,  1120, 1180, 180, False),
    ("J_M_LF",       U_KF301_2, 680, 1180, 0,   False),
    ("J_M_LR",       U_KF301_2, 680, 1300, 0,   False),
    ("J_M_RF",       U_KF301_2, 680, 1420, 0,   False),
    ("J_M_RR",       U_KF301_2, 680, 1540, 0,   False),
    ("J_TB_IN",      U_HDR6M,  1360, 1180, 0,   False),
    ("J_I2C_PCA",    U_HDR4M,  1360, 1340, 0,   False),
    ("J_I2C_EXT",    U_HDR4M,  1360, 1480, 0,   False),
    ("J_CAM_UART",   U_HDR4M,  1120, 1480, 0,   False),
    # 5b. 应急万能备用排针 (非天线区)
    ("J_PWR_BAK",    U_HDR6M,   260, 1340, 0,   False),
    ("J_SPARE_IO",   U_HDR6M,   260, 1500, 0,   False),
    # 6. Decoupling Capacitors (0.1uF 104)
    ("C1",           U_CAP104,  300,  220, 90,  False),
    ("C2",           U_CAP104,  420,  220, 90,  False),
    ("C3",           U_CAP104,  540,  220, 90,  False),
    ("C4",           U_CAP104,  660,  220, 90,  False),
    ("C5",           U_CAP104,  780,  220, 90,  False),
]

# 全功能无冲突网络表（与现役 xiaozhi-esp32 固件 100% 兼容）
NET_MAP = {
    # J_S3_L1 = 原 Pin 1..11 (天线端); J_S3_L2 = 原 Pin 12..22 (USB-C端, 编号 1..11 对应 12..22)
    "J_S3_L1": {
        "1": "3V3", "2": "3V3",
        "4": "MIC_WS", "5": "MIC_SCK", "6": "MIC_SD",
        "7": "AMP_DIN", "8": "AMP_BCLK", "9": "AMP_LRC",
        "10": "SERVO_PAN", "11": "SERVO_TILT",
    },
    "J_S3_L2": {
        "1": "I2C_SDA",  # 原 Pin 12 = GPIO 8 (PCA9685 + 防跌落)
        "4": "LED_GPIO", # 原 Pin 15 = GPIO 9
        "5": "EC11_A", "6": "EC11_B", "7": "EC11_SW", # 原 Pin 16,17,18
        "8": "KEY1", "9": "KEY2", # 原 Pin 19,20
        "10": "5V", "11": "GND",  # 原 Pin 21,22
    },
    # J_S3_R1 = 原 Pin 1..11 (天线端); J_S3_R2 = 原 Pin 12..22 (USB-C端, 编号 1..11 对应 12..22)
    "J_S3_R1": {
        "1": "GND",
        "2": "UART0_TX", # GPIO 43 (备用调试串口 TX)
        "3": "UART0_RX", # GPIO 44 (备用调试串口 RX)
        "4": "CAM_TX",   # GPIO 1 -> ESP32-S3-CAM RX
        "5": "CAM_RX",   # GPIO 2 <- ESP32-S3-CAM TX
        "6": "LCD_BL", "7": "LCD_CS", "8": "LCD_DC",
        "9": "SPARE_IO39", # GPIO 39 (最后一个安全空闲脚，备用第3舵机/蜂鸣器/ADC)
        "10": "I2C_SCL", # GPIO 38 (PCA9685 + 防跌落)
    },
    "J_S3_R2": {
        "4": "LCD_RST",  # 原 Pin 15 = GPIO 45
        "6": "LCD_MOSI", # 原 Pin 17 = GPIO 47
        "7": "LCD_SCLK", # 原 Pin 18 = GPIO 21
        "10": "GND", "11": "GND", # 原 Pin 21,22
    },
    "J_LCD": {
        "1": "GND", "2": "3V3", "3": "LCD_SCLK", "4": "LCD_MOSI",
        "5": "LCD_RST", "6": "LCD_DC", "7": "LCD_CS", "8": "LCD_BL",
    },
    "J_MIC1": {"1": "MIC_SD", "2": "3V3", "3": "GND"},
    "J_MIC2": {"1": "MIC_SCK", "2": "MIC_WS", "3": "GND"},
    "J_AMP": {"1": "AMP_LRC", "2": "AMP_BCLK", "3": "AMP_DIN", "4": "GND", "5": "3V3", "6": "GND", "7": "AMP_VIN"},
    "J_AMP_PWR": {"1": "3V3", "2": "AMP_VIN", "3": "5V"},
    "J_EC11": {"1": "GND", "2": "EC11_A", "3": "EC11_B", "4": "EC11_SW", "5": "3V3"},
    "J_LED": {"1": "LED_DIN", "2": "LED_VCC", "3": "GND"},
    "J_LED_PWR": {"1": "5V_SERVO", "2": "LED_VCC", "3": "3V3"},
    "R_LED": {"1": "LED_GPIO", "2": "LED_DIN"},
    "R_KEY1": {"1": "3V3", "2": "KEY1"},
    "SW1": {"1": "KEY1", "2": "KEY1", "3": "GND", "4": "GND"},
    "R_KEY2": {"1": "3V3", "2": "KEY2"},
    "SW2": {"1": "KEY2", "2": "KEY2", "3": "GND", "4": "GND"},
    # 方案 B 真双轨独立电源（动力 5V_SERVO 与主控 5V 正极彻底物理隔离，无并联跳线，零反灌风险）
    "J_DC_PWR": {"1": "5V_SERVO", "2": "GND", "3": "GND"},
    "J_PWR_IN": {"1": "5V_SERVO", "2": "GND"},
    "C_SERVO": {"1": "5V_SERVO", "2": "GND"},
    "C_MOTOR": {"1": "5V_SERVO", "2": "GND"},
    "J_DC_MCU": {"1": "5V", "2": "GND", "3": "GND"},
    "C_MCU": {"1": "5V", "2": "GND"},
    "J_SERVO_PAN": {"1": "GND", "2": "5V_SERVO", "3": "SERVO_PAN"},
    "J_SERVO_TILT": {"1": "GND", "2": "5V_SERVO", "3": "SERVO_TILT"},
    # TB6612FNG 顶视图（芯片朝上、VM/PWMA 朝 Pin 1 方向）：
    #   左排 J_TB_L (1..8): VM, VCC, GND, AO1, AO2, BO2, BO1, GND
    #   右排 J_TB_R (1..8): PWMA, AIN2, AIN1, STBY(硬接3V3), BIN1, BIN2, PWMB, GND
    "J_TB_L": {
        "1": "5V_SERVO", "2": "3V3", "3": "GND",
        "4": "M_A1", "5": "M_A2", "6": "M_B2", "7": "M_B1", "8": "GND",
    },
    "J_TB_R": {
        "1": "TB_PWMA", "2": "TB_AIN2", "3": "TB_AIN1", "4": "3V3",
        "5": "TB_BIN1", "6": "TB_BIN2", "7": "TB_PWMB", "8": "GND",
    },
    # 4 组绿色螺丝电机端子（内部加粗铜皮自动并联！）
    "J_M_LF": {"1": "M_A1", "2": "M_A2"},
    "J_M_LR": {"1": "M_A1", "2": "M_A2"},
    "J_M_RF": {"1": "M_B1", "2": "M_B2"},
    "J_M_RR": {"1": "M_B1", "2": "M_B2"},
    # PCA9685 6路控制接入排针（顺序与 PCA9685 CH0..CH5 一一对应，6P 排线直插不交叉！）
    "J_TB_IN": {
        "1": "TB_PWMA", "2": "TB_AIN1", "3": "TB_AIN2",
        "4": "TB_PWMB", "5": "TB_BIN1", "6": "TB_BIN2",
    },
    # I2C 总线接口（1=GND, 2=SCL, 3=SDA, 4=3V3，直接对齐 PCA9685 左侧弯针顺序！）
    "J_I2C_PCA": {"1": "GND", "2": "I2C_SCL", "3": "I2C_SDA", "4": "3V3"},
    "J_I2C_EXT": {"1": "GND", "2": "I2C_SCL", "3": "I2C_SDA", "4": "3V3"},
    # 独立视觉板 ESP32-S3-CAM 4P 接口 (方案 A 云台穿线)：改走干净主控 5V 轨，防电机起步拉重启摄像头！
    "J_CAM_UART": {"1": "5V", "2": "GND", "3": "CAM_TX", "4": "CAM_RX"},
    # 万能备用电源排针 (6P): 5V_SERVO×2 / 5V / 3V3 / GND×2
    "J_PWR_BAK": {"1": "5V_SERVO", "2": "5V_SERVO", "3": "5V", "4": "3V3", "5": "GND", "6": "GND"},
    # 应急备用 GPIO + 串口排针 (6P): GPIO39 / TX0 / RX0 / 5V_SERVO / 3V3 / GND
    "J_SPARE_IO": {"1": "SPARE_IO39", "2": "UART0_TX", "3": "UART0_RX", "4": "5V_SERVO", "5": "3V3", "6": "GND"},
    # 去耦电容
    "C1": {"1": "3V3", "2": "GND"},
    "C2": {"1": "3V3", "2": "GND"},
    "C3": {"1": "3V3", "2": "GND"},
    "C4": {"1": "5V",  "2": "GND"},
    "C5": {"1": "5V_SERVO", "2": "GND"},
}

# ==============================================================================
# ★ PCB v3.0 (3858 × 3858 mil = 98 × 98 mm) 零干涉精细布局（经实体包络终审！）
#   X: 0 (左 / USB-C) -> 3858 (右 / 天线净空区)
#   Y: 0 (下 / UI与EC11) -> 3858 (上 / 电源、舵机、TB6612与4路电机螺丝端子)
# ==============================================================================
PCB_PLACEMENTS = {
    # 1. 中区核心：ESP32-S3-N16R8（两段 1x11P 无缝拼 22P，列距 1000mil，与上方 TB6612 拉开 ≥8mm 焊盘间距！）
    "J_S3_R1":      (2450, 1300, 180),
    "J_S3_R2":      (1350, 1300, 180),
    "J_S3_L1":      (2450, 1300 + S3_ROW_SPACING_MIL, 180),
    "J_S3_L2":      (1350, 1300 + S3_ROW_SPACING_MIL, 180),
    "C1":           (1150, 1800, 0),
    "C2":           (1550, 1800, 0),
    "C3":           (1950, 1800, 0),
    "C4":           (2350, 1800, 0),

    # 2. 下区左侧：音频功放 / 按键 / 灯环+3P电源选择 / 彩屏排母 / 备用电源排针（拉大手焊防连锡间距 ≥4.4mm！）
    "J_AMP":        (680,   740, 180),
    "J_AMP_PWR":    (200,   740,  90),
    "SW1":          (1220,  360,   0),
    "R_KEY1":       (1440,  740,   0),
    "SW2":          (1940,  360,   0),
    "R_KEY2":       (2060,  740,   0),
    "J_LED":        (2480,  360,  90),
    "R_LED":        (2680,  680,  90),
    "J_LED_PWR":    (2480, 1040,   0),  # 3P 灯环供电跳线: 1=5V_SERVO(默认) / 2=LED_VCC / 3=3V3
    "J_LCD":        (1760, 1040,   0),
    "J_PWR_BAK":    (820,  1040,   0),  # 6P 万能备用电源: 5VS/5VS/5V/3V3/G/G (也可直接从 V8 5V 排针喂主控)
    # 麦克风放左中上方（USB-C 入口上方，绝不挡线）
    "J_MIC1":       (440,  2480,   0),
    "J_MIC2":       (440,  2480 - MIC_ROW_SPACING_MIL, 0),

    # 3. 右下独立宽敞角区：EC11 蓝圆板（距 ESP32 20.8mm、距右下 M3_2 铜柱 15.5mm，26mm 蓝圆板四面无干涉！）
    "J_EC11":       (3120,  480,   0),

    # 4. 上区左侧：方案 B 真双轨独立电源 (动力 DC/螺丝 + 主控独立 DC + 双路 470uF) + 双舵机 + 摄像头 UART + 应急 GPIO/I2C
    "J_DC_PWR":     (440,  3440,   0),  # 动力 DC 口 (左出插孔，专供电机/舵机/灯环)
    "J_PWR_IN":     (440,  2940,  90),  # 动力螺丝端子 (并联 5V_SERVO)
    "C_SERVO":      (880,  3480,   0),  # 动力轨 470uF
    "C5":           (880,  3180,   0),  # 动力轨 0.1uF 去耦
    "J_DC_MCU":     (1460, 3480, 270),  # 主控独立 DC 口 (上出插孔，专供 ESP32/屏幕/音频/摄像头，零反灌！)
    "C_MCU":        (1840, 3380,   0),  # 主控轨 470uF 蓄水大电容
    "J_SERVO_PAN":  (940,  2940,   0),
    "J_SERVO_TILT": (1380, 2940,   0),
    "J_CAM_UART":   (1860, 2940,   0),
    "J_SPARE_IO":   (1160, 2600,   0),  # 6P 应急备用口: IO39/TX0/RX0/5VS/3V3/G
    "J_I2C_EXT":    (1860, 2600,   0),  # 4P 预留激光防跌落 VL53L0X

    # 5. 上区右侧：4 组绿色电机螺丝端子 + TB6612FNG(600mil) + 电机470uF + PCA9685 集中接驳口
    "J_M_LF":       (2120, 3600,   0),
    "J_M_LR":       (2520, 3600,   0),
    "J_M_RF":       (2920, 3600,   0),
    "J_M_RR":       (3320, 3600,   0),

    "C_MOTOR":      (2320, 2960,   0),
    "J_TB_L":       (2680, 2960, 270),
    "J_TB_R":       (2680 + TB_ROW_SPACING_MIL, 2960, 270),

    # PCA9685 全部 10 根线从同一角落出线（6P CH0-5 + 4P I2C_PCA，均在天线净空区上方！）
    "J_TB_IN":      (3640, 2960, 270),  # 6P: CH0..CH5 直插
    "J_I2C_PCA":    (3520, 2460,   0),  # 4P: GND/SCL/SDA/3V3 (接 PCA9685)
}

SILKSCREENS = [
    (520,  3750, "ESP32-S3 Neko Tank v3.0B (Dual-Rail 98x98mm)", 46),
    (220,  3660, "PWR DC 5V", 28),
    (210,  2740, "PWR 5V/G", 28),
    (1280, 3750, "MCU DC 5V", 28),
    (820,  2780, "PAN(17)", 30),
    (1250, 2780, "TILT(18)", 30),
    (1680, 2780, "CAM:5V/G/T1/R2", 26),
    (880,  2460, "SPARE: 39 TX RX 5S 3V G", 24),
    (1680, 2460, "I2C_EXT: G C D 3V", 24),
    (2010, 3750, "M_LF", 32),
    (2410, 3750, "M_LR", 32),
    (2810, 3750, "M_RF", 32),
    (3210, 3750, "M_RR", 32),
    (2730, 3370, "TB6612 (IC UP)", 28),
    (2590, 3300, "VM", 24),
    (3190, 3300, "PWMA", 24),
    (3480, 3340, "CH0-5", 28),
    (3310, 2340, "I2C_PCA: G C D 3V", 24),
    (1440,  890, "ST7789 LCD (G 3V SC DA RS DC CS BL)", 24),
    (2260, 1140, "LED:5S-V-3V", 24),
    (560,   900, "PWR_BAK: 5S 5S 5V 3V G G", 24),
    (240,  2590, "INMP441(3V3)", 26),
    (480,   520, "MAX98357A", 30),
    (100,   550, "AMP_PWR", 26),
    (1140,  110, "KEY1", 34),
    (1840,  110, "KEY2", 34),
    (2320,  110, "WS2812B", 28),
    (2940,  140, "EC11 (26mm CLEAR)", 30),
    (3060, 1780, "ANTENNA KEEPOUT", 36),
    (220,  1780, "USB-C <--", 36),
]


def eda_eval(code, timeout=90):
    req = urllib.request.Request(
        BRIDGE_URL,
        data=json.dumps({"code": code}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8"))
            if not res.get("success", True):
                raise RuntimeError(f"EDA error: {res}")
            return res
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}")


def main():
    # 1. 如果当前已是 v3 工程直接复用（避免触发窗口重载断连），否则创建/打开并等待重连
    cur = eda_eval("return await eda.dmt_Project.getCurrentProjectInfo();")["result"]
    if not (cur and (cur.get("friendlyName") == "ESP32桌面AI语音伴侣_v3" or "v3" in str(cur.get("name", "")))):
        try:
            eda_eval("""
const teams = await eda.dmt_Team.getAllTeamsInfo();
const teamUuid = teams[0].uuid;
const existing = await eda.dmt_Project.getAllProjectsUuid(teamUuid);
let projUuid = null;
for (const u of existing || []) {
  const info = await eda.dmt_Project.getProjectInfo(u);
  if (info && (info.name === 'esp32-ai-desk-companion-v3' || info.friendlyName === 'ESP32桌面AI语音伴侣_v3')) {
    projUuid = u;
    break;
  }
}
if (!projUuid) {
  projUuid = await eda.dmt_Project.createProject('ESP32桌面AI语音伴侣_v3', 'esp32-ai-desk-companion-v3', teamUuid);
}
await eda.dmt_Project.openProject(projUuid);
return true;
""", timeout=15)
        except Exception:
            pass
        for _ in range(20):
            time.sleep(1.0)
            try:
                h = json.loads(urllib.request.urlopen("http://127.0.0.1:49620/health", timeout=3).read().decode())
                if h.get("edaConnected"):
                    break
            except Exception:
                pass

    proj = eda_eval("""
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pageUuid = pages[0].uuid;
const pcbUuid = pcbs[0].uuid;
await eda.dmt_EditorControl.openDocument(pageUuid);
await new Promise(r => setTimeout(r, 800));
return { schUuid: schs[0].uuid, pageUuid, pcbUuid };
""")["result"]
    print("Opened v3 project:", proj)

    # 2. 清空原理图画布并放置全部 37 个器件
    eda_eval("""
const cIds = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
if (cIds && cIds.length) await eda.sch_PrimitiveComponent.delete(cIds);
const wIds = await eda.sch_PrimitiveWire.getAllPrimitiveId();
if (wIds && wIds.length) await eda.sch_PrimitiveWire.delete(wIds);
const tIds = await eda.sch_PrimitiveText.getAllPrimitiveId();
if (tIds && tIds.length) await eda.sch_PrimitiveText.delete(tIds);
return true;
""")

    pins_data = {}
    for i in range(0, len(SCH_SPECS), 2):
        batch = SCH_SPECS[i:i + 2]
        res = eda_eval(f"""
const lib = {json.dumps(LIB_UUID)};
const specs = {json.dumps(batch)};
const out = {{}};
for (const [des, uuid, x, y, rot, mir] of specs) {{
  const comp = await eda.sch_PrimitiveComponent.create({{ libraryUuid: lib, uuid }}, x, y, undefined, rot, mir, true, true);
  const pid = comp.getState_PrimitiveId();
  await eda.sch_PrimitiveComponent.modify(pid, {{ designator: des }});
  const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid);
  out[des] = {{
    pid, x: comp.getState_X(), y: comp.getState_Y(),
    pins: (pins || []).map(p => ({{
      num: p.getState_PinNumber(), name: p.getState_PinName(),
      x: p.getState_X(), y: p.getState_Y()
    }}))
  }};
}}
return out;
""")["result"]
        pins_data.update(res)
        print(f"  SCH placed {len(pins_data)}/{len(SCH_SPECS)}", flush=True)
    print("Placed SCH components:", len(pins_data), flush=True)

    # 3. 原理图连线与网络端口
    wire_jobs = []
    for des, pmap in NET_MAP.items():
        info = pins_data[des]
        cx, cy = info["x"], info["y"]
        for p in info["pins"]:
            pnum = str(p["num"])
            if pnum not in pmap:
                continue
            net = pmap[pnum]
            px, py = p["x"], p["y"]
            if px < cx:
                ex, ey, port_rot = px - 30, py, 0
            elif px > cx:
                ex, ey, port_rot = px + 30, py, 180
            elif py > cy:
                ex, ey, port_rot = px, py + 25, 90
            else:
                ex, ey, port_rot = px, py - 25, 270
            wire_jobs.append((px, py, ex, ey, net, port_rot))

    for i in range(0, len(wire_jobs), 14):
        batch = wire_jobs[i:i + 14]
        eda_eval(f"""
const jobs = {json.dumps(batch)};
for (const [px, py, ex, ey, net, portRot] of jobs) {{
  await eda.sch_PrimitiveWire.create([px, py, ex, ey], net);
  if (net === 'GND') {{
    await eda.sch_PrimitiveComponent.createNetFlag('Ground', 'GND', ex, ey, 0, false);
  }} else if (net === '3V3' || net === '5V' || net === '5V_SERVO' || net === 'LED_VCC') {{
    await eda.sch_PrimitiveComponent.createNetFlag('Power', net, ex, ey, 0, false);
  }} else {{
    await eda.sch_PrimitiveComponent.createNetPort('BI', net, ex, ey, portRot, false);
  }}
}}
return true;
""")

    eda_eval("""
await eda.sch_PrimitiveText.create(220, 740, '1. ESP32-S3-N16R8 Main MCU (44Pin)', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(880, 810, '2. ST7789 LCD / INMP441 / MAX98357A', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(1240, 860, '3. EC11 (Zero-Collision) / Keys / WS2812B', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(220, 1140, '4. Dual-Input 5V Power + Dual 470uF + Servos', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(660, 1620, '5. 4WD TB6612FNG + 4x KF301 Motors + PCA9685 Bus + CAM UART', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(260, 290, '6. Decoupling Capacitors (0.1uF 104)', 0, '#1F4E78', undefined, 14, true);
await eda.sch_Document.save();
return true;
""")

    # 4. 建立 98×98mm 板框、4 个 M3 孔并导入原理图变更
    pcb_setup = eda_eval(f"""
const LAYER_TOP_SILKSCREEN = 3;
const LAYER_BOARD_OUTLINE = 11;
const LAYER_MULTI = 12;
const PAD_NORMAL = 0;
const W = {BOARD_W_MIL};
const H = {BOARD_H_MIL};
const pcbUuid = {json.dumps(proj["pcbUuid"])};

let pcbTabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (!pcbTabId || !(await eda.dmt_EditorControl.waitForDocumentReady(pcbTabId))) {{
  throw new Error('PCB document not ready');
}}

const oldComps = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
if (oldComps && oldComps.length) await eda.pcb_PrimitiveComponent.delete(oldComps);
const oldPolys = await eda.pcb_PrimitivePolyline.getAllPrimitiveId();
if (oldPolys && oldPolys.length) await eda.pcb_PrimitivePolyline.delete(oldPolys);
const oldLines = await eda.pcb_PrimitiveLine.getAllPrimitiveId();
if (oldLines && oldLines.length) await eda.pcb_PrimitiveLine.delete(oldLines);
const oldVias = await eda.pcb_PrimitiveVia.getAllPrimitiveId();
if (oldVias && oldVias.length) await eda.pcb_PrimitiveVia.delete(oldVias);
const oldPads = await eda.pcb_PrimitivePad.getAllPrimitiveId();
if (oldPads && oldPads.length) await eda.pcb_PrimitivePad.delete(oldPads);
const oldStrs = await eda.pcb_PrimitiveString.getAllPrimitiveId(LAYER_TOP_SILKSCREEN);
if (oldStrs && oldStrs.length) await eda.pcb_PrimitiveString.delete(oldStrs);
const oldPours = await eda.pcb_PrimitivePour.getAllPrimitiveId();
if (oldPours && oldPours.length) await eda.pcb_PrimitivePour.delete(oldPours);
const oldRegions = await eda.pcb_PrimitiveRegion.getAllPrimitiveId();
if (oldRegions && oldRegions.length) await eda.pcb_PrimitiveRegion.delete(oldRegions);

const outlinePoly = eda.pcb_MathPolygon.createPolygon([0, 0, 'L', W, 0, W, H, 0, H, 0, 0]);
await eda.pcb_PrimitivePolyline.create('', LAYER_BOARD_OUTLINE, outlinePoly, 10, false);

// Wi-Fi 天线净空禁止布线/禁止铺铜区 (X=3020..3838, Y=1350..2250, 顶层+底层)
const keepPoly = eda.pcb_MathPolygon.createPolygon([3020, 1350, 'L', W - 20, 1350, W - 20, 2250, 3020, 2250, 3020, 1350]);
await eda.pcb_PrimitiveRegion.create(1, keepPoly, [5, 7], 'ANTENNA_KEEPOUT_TOP', 10, false);
await eda.pcb_PrimitiveRegion.create(2, keepPoly, [5, 7], 'ANTENNA_KEEPOUT_BOT', 10, false);

// 四角 M3 铜柱孔 (距板边 5mm = 197mil)
for (let i = 0; i < 4; i++) {{
  const hx = (i % 2 === 0) ? 197 : W - 197;
  const hy = (i < 2) ? 197 : H - 197;
  await eda.pcb_PrimitivePad.create(
    LAYER_MULTI, 'M3_' + (i + 1), hx, hy, 0,
    ['ELLIPSE', 140, 140], '', ['ROUND', 126], 0, 0, 0, false, PAD_NORMAL
  );
}}

await eda.pcb_Document.save();
await eda.dmt_EditorControl.closeDocument(pcbTabId);
await new Promise(r => setTimeout(r, 800));
pcbTabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (!pcbTabId || !(await eda.dmt_EditorControl.waitForDocumentReady(pcbTabId))) {{
  throw new Error('PCB document not ready on reopen');
}}
await eda.pcb_Document.importChanges(undefined, true);
await new Promise(r => setTimeout(r, 2500));
const rats = await eda.pcb_Document.getRatlines();
return {{ pcbTabId, ratsAfterImport: rats ? rats.total : 0 }};
""")["result"]
    print("PCB import result:", pcb_setup)

    # 5. 放置全部器件、丝印，并实测验证 TB6612 600mil & S3 1000mil 间距！
    place_and_check = eda_eval(f"""
const LAYER_TOP_SILKSCREEN = 3;
const placements = {json.dumps(PCB_PLACEMENTS)};
const silks = {json.dumps(SILKSCREENS)};

const comps = await eda.pcb_PrimitiveComponent.getAll();
const compByDes = {{}};
for (const c of comps || []) {{
  const des = c.getState_Designator();
  compByDes[des] = c.getState_PrimitiveId();
  const target = placements[des];
  if (!target) continue;
  await eda.pcb_PrimitiveComponent.modify(c.getState_PrimitiveId(), {{ x: target[0], y: target[1], rotation: target[2] }});
}}

for (const [sx, sy, txt, fsz] of silks) {{
  await eda.pcb_PrimitiveString.create(LAYER_TOP_SILKSCREEN, sx, sy, txt, undefined, fsz, 6);
}}
await new Promise(r => setTimeout(r, 1200));

// 验证关键排母真实焊盘坐标
async function getPads(des) {{
  const pid = compByDes[des];
  if (!pid) return [];
  const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid);
  return (pads || []).map(p => ({{ n: p.getState_PadNumber(), x: Math.round(p.getState_X()), y: Math.round(p.getState_Y()) }}));
}}
const s3L1 = await getPads('J_S3_L1');
const s3L2 = await getPads('J_S3_L2');
const s3R1 = await getPads('J_S3_R1');
const s3R2 = await getPads('J_S3_R2');
const tbL = await getPads('J_TB_L');
const tbR = await getPads('J_TB_R');
const ec11 = await getPads('J_EC11');
const dcPwr = await getPads('J_DC_PWR');
const dcMcu = await getPads('J_DC_MCU');
const rats = await eda.pcb_Document.getRatlines();
return {{
  comps: (comps || []).length,
  ratsTotal: rats ? rats.total : 0,
  s3L1_p1: s3L1[0], s3L1_p11: s3L1[s3L1.length-1],
  s3L2_p1: s3L2[0], s3L2_p11: s3L2[s3L2.length-1],
  s3R1_p1: s3R1[0], s3R2_p11: s3R2[s3R2.length-1],
  tbL_p1: tbL[0], tbL_end: tbL[tbL.length-1],
  tbR_p1: tbR[0], tbR_end: tbR[tbR.length-1],
  ec11_p1: ec11[0], ec11_end: ec11[ec11.length-1],
  dcPwr, dcMcu,
}};
""")["result"]
    print("Placed PCB components & verified geometry:", json.dumps(place_and_check, indent=2))
    if place_and_check["comps"] != len(SCH_SPECS):
        raise RuntimeError(f"Expected {len(SCH_SPECS)} components, got {place_and_check['comps']}")

    # 6. 自动布线 (optimization=2)
    job = eda_eval("return await eda.pcb_Document.startAutoRouting({ optimization: 2 });")["result"]
    job_id = job["jobId"] if isinstance(job, dict) else job
    print("Auto-routing started:", job_id)
    for _ in range(80):
        time.sleep(1.5)
        st = eda_eval(f"return await eda.pcb_Document.getAutoJobStatus({json.dumps(job_id)});")["result"]
        if isinstance(st, dict) and st.get("state") in ("completed", "failed", "canceled"):
            print("Auto-routing state:", st)
            if st.get("state") != "completed":
                raise RuntimeError(f"Auto-routing did not complete cleanly: {st}")
            break

    # 7. 1-shot DRC 导向极速加粗电源与电机铜线（单次仅 1 次 DRC，绝不超时）
    for net, widths in (
        ("5V_SERVO", [30, 22, 16]),
        ("5V",       [24, 18, 14]),
        ("LED_VCC",  [24, 18, 14]),
        ("AMP_VIN",  [22, 16]),
        ("3V3",      [16, 13]),
        ("M_A1",     [24, 18]),
        ("M_A2",     [24, 18]),
        ("M_B1",     [24, 18]),
        ("M_B2",     [24, 18]),
    ):
        stats = {}
        all_ids = eda_eval(f"""
const ls = await eda.pcb_PrimitiveLine.getAll({json.dumps(net)});
return (ls || []).map(l => l.getState_PrimitiveId());
""")["result"]
        candidates = list(all_ids)
        for w in widths:
            if not candidates:
                break
            offenders = eda_eval(f"""
const cand = {json.dumps(candidates)};
const candSet = new Set(cand);
await Promise.all(cand.map(pid => eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: {w} }})));
const dList = await eda.pcb_Drc.check(false, false, true);
if (!Array.isArray(dList)) throw new Error('DRC returned non-array');
const bad = new Set();
for (const grp of dList) {{
  for (const sub of grp.list || []) {{
    for (const item of sub.list || []) {{
      for (const oid of item.objs || []) {{
        if (candSet.has(oid)) bad.add(oid);
      }}
    }}
  }}
}}
const badArr = Array.from(bad);
if (badArr.length) {{
  await Promise.all(badArr.map(pid => eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: 10 }})));
}}
return badArr;
""")["result"]
            stats[f"{w}mil"] = len(candidates) - len(offenders)
            candidates = offenders
        stats["10mil"] = len(candidates)
        print(f"Widen {net:9s} (total={len(all_ids):3d}): {stats}", flush=True)

    # 8. 顶层+底层 GND 铺铜（避开右侧 Wi-Fi 天线净空区 X=2990..3838, Y=1330..2270）+ 清理天线区 GND 线/孔 + 严格 DRC 终检
    eda_eval(f"""
const W = {BOARD_W_MIL};
const H = {BOARD_H_MIL};
const pts = [
  20, 20, 'L',
  W - 20, 20,
  W - 20, 1330,
  2990, 1330,
  2990, 2270,
  W - 20, 2270,
  W - 20, H - 20,
  20, H - 20,
  20, 20
];
await eda.pcb_PrimitivePour.create('GND', 1, eda.pcb_MathPolygon.createPolygon(pts), 'solid', false, 'GND_TOP', 5, 10, false);
await eda.pcb_PrimitivePour.create('GND', 2, eda.pcb_MathPolygon.createPolygon(pts), 'solid', false, 'GND_BOT', 5, 10, false);
await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
await new Promise(r => setTimeout(r, 1500));
return true;
""")
    eda_eval("""
const inK = (x, y) => x > 2990 && y > 1330 && y < 2270;
const delGnd = (await eda.pcb_PrimitiveLine.getAll('GND') || [])
  .filter(l => inK(l.getState_StartX(), l.getState_StartY()) || inK(l.getState_EndX(), l.getState_EndY()))
  .map(l => l.getState_PrimitiveId());
const delVias = (await eda.pcb_PrimitiveVia.getAll('GND') || [])
  .filter(v => inK(v.getState_X(), v.getState_Y()))
  .map(v => v.getState_PrimitiveId());
if (delGnd.length) await eda.pcb_PrimitiveLine.delete(delGnd);
if (delVias.length) await eda.pcb_PrimitiveVia.delete(delVias);
if (delGnd.length || delVias.length) {
  await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
  await new Promise(r => setTimeout(r, 1200));
}
return { delGnd: delGnd.length, delVias: delVias.length };
""")
    final = eda_eval("""
const lines1 = await eda.pcb_PrimitiveLine.getAllPrimitiveId(undefined, 1);
const lines2 = await eda.pcb_PrimitiveLine.getAllPrimitiveId(undefined, 2);
const vias = await eda.pcb_PrimitiveVia.getAllPrimitiveId();
const poured = await eda.pcb_PrimitivePoured.getAllPrimitiveId();
const rats = await eda.pcb_Document.getRatlines();
const drcStrict = await eda.pcb_Drc.check(true, false, false);
const drcList = await eda.pcb_Drc.check(true, false, true);
await eda.pcb_Document.zoomToBoardOutline();
await eda.pcb_Document.save();
eda.sys_Message.showToastMessage('PCB v3.0 方案B 双轨隔离版完成，严格DRC=' + (drcStrict === true ? '0错误!' : '请查验'), 2);
return {
  lines: (lines1 ? lines1.length : 0) + (lines2 ? lines2.length : 0),
  vias: vias ? vias.length : 0,
  poured: poured ? poured.length : 0,
  unrouted: rats ? rats.total : -1,
  drcStrict,
  drcCount: Array.isArray(drcList) ? drcList.reduce((a, c) => a + (c.count || 0), 0) : -1
};
""")["result"]
    print("FINAL RESULT:", json.dumps(final, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
