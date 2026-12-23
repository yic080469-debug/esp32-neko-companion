"""
ESP32-S3 赛博四驱小猫娘战车 (PCB v3.0B) — 机甲透明展示风 3 轴 CNC 平板拼装 & 3D 打印图纸生成器
====================================================================================================
设计特点：
  1. 严格基于 PCB v3.0B (98×98mm, build_easyeda_v3.py) 真实坐标与金逸晨 1.54" ST7789 官方工程图；
  2. 4 层三明治悬浮架空机甲架构（彻底避让 4WD 外探宽胎，支持透明/磨砂亚克力全景展示主板与 9 珠灯环）；
  3. 9 个全 2.5D 平板 CNC 零件（无翻面装夹，默认适配 Ø3.0mm 平底立铣刀，内角 R>=1.6mm，带榫卯卡槽与狗骨头清角）；
  4. 高度参数化：所有【待实测】的外设尺寸均集中在顶部 `USER_MEASURED` 区，实测后改数字重跑 5 秒全量刷新；
  5. 一键输出：
     - 厂里 3 轴 CNC 2.5D 排料总图 & 9 个独立零件 DXF（白=外形 / 绿=通孔 / 红=盲槽沉台 / 青=标注 / 紫=Wi-Fi净空）
     - 3D 打印 / CAM 直接可用的 9 个独立水密二进制 STL + 整车完整装配 STL
     - AutoCAD 2026 分图层 3D 总装 DXF（可开关 STEP0~STEP4 图层，支持 DI 量距）
     - 2D 排料核验图 + 3D 透明机甲四视角渲染图 + 离线交互式 3D 爆炸预览网页 (HTML)

运行命令：
  D:\\python3.11\\python.exe generate_tank_v3_cnc.py
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import ezdxf
from ezdxf import enums
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle as MplCircle, Polygon as MplPolygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np
import shapely
from shapely.affinity import rotate as shp_rotate, translate as shp_translate
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import unary_union


# ==============================================================================
# ★ 一、待你后续用尺子实测微调的尺寸集中配置区（单位：mm）
#     说明：标 [待实测] 的参数目前按同款市面标准件 + 实拍图比例估算；
#           等你拿卡尺/直尺量完实物后，直接改这里的数字再跑本脚本，
#           所有 9 个 CNC 图纸、STL、3D 总装和干涉检查会自动联动重算！
# ==============================================================================
USER_MEASURED = {
    # 1. 4WD 不锈钢 N20 底盘 [待实测]
    "chassis_plate_w": 58.0,        # 不锈钢底盘金属板宽度 (左右方向 X)
    "chassis_plate_l": 93.0,        # 不锈钢底盘金属板长度 (前后方向 Y)
    "chassis_plate_t": 2.0,         # 不锈钢底盘厚度
    "chassis_mount_dx": 42.0,       # 底盘顶部 M3 安装孔左右中心距 (底托板做腰槽自动兼容 ±8mm)
    "chassis_mount_dy": 74.0,       # 底盘顶部 M3 安装孔前后中心距 (底托板做腰槽自动兼容 ±10mm)
    "wheel_diameter": 43.0,         # 4 个软胶宽胎外径
    "wheel_width": 22.0,            # 单轮宽度
    "wheel_outer_span": 110.0,      # 左右轮最外侧总跨距
    "chassis_deck_lift": 20.0,      # 底盘顶面 -> 底托板底面的 M3 铜柱高度 (需高于车轮顶部，默认 20mm 绝对不蹭胎)

    # 2. 18650 Battery Shield V8 双节电池扩展板 [待实测]
    #    (装上两节 18650 后整体外廓；采用短 USB 一分二双 DC 弯头线，已取消长条 Hub)
    "bat_v8_l": 99.0,               # 长度 (横向沿 X 放置)
    "bat_v8_w": 44.5,               # 宽度 (沿 Y 放置)
    "bat_v8_h": 24.0,               # 装电池后总高度
    "bat_v8_hole_dx": 91.0,         # V8 四角固定孔左右距 (底托板配腰槽微调)
    "bat_v8_hole_dy": 37.5,         # V8 四角固定孔前后距

    # 3. PCA9685 16路 PWM 驱动板 [待实测，按常规蓝板标准]
    "pca_l": 62.5,                  # 长度
    "pca_w": 25.4,                  # 宽度
    "pca_h": 15.0,                  # 含排针与电解电容高度
    "pca_hole_dx": 56.0,            # 四角 M3 孔长边距
    "pca_hole_dy": 19.0,            # 四角 M3 孔短边距

    # 4. 3020 带腔体迷你喇叭 [待实测]
    "spk_l": 30.0,
    "spk_w": 20.0,
    "spk_h": 9.5,

    # 5. 成品黑色 2-DOF 双 MG90S 云台支架 [待实测]
    "gimbal_base_w": 30.0,          # 云台底部方板宽
    "gimbal_base_l": 30.0,          # 云台底部方板长
    "gimbal_base_hole_dx": 22.0,    # 底座 4 孔左右距 (M3/M2.5，顶板留腰槽兼容 18~26mm)
    "gimbal_base_hole_dy": 22.0,    # 底座 4 孔前后距
    "gimbal_total_h": 58.0,         # 底座底面到顶部俯仰安装面高度
    "gimbal_top_hole_dx": 22.0,     # 云台顶部固定头壳的 4 孔左右距
    "gimbal_top_hole_dy": 22.0,     # 云台顶部固定头壳的 4 孔前后距

    # 6. 机身三明治层高与 CNC 刀具工艺 [按厂里实际板材与铣刀改]
    "layer1_clear_h": 30.0,         # L1 动力夹层净高 (装 24mm 电池盒 + 6mm 走线余量，配 M3×30mm 铜柱)
    "layer2_clear_h": 28.0,         # L2 主板展示层净高 (PCB 底部垫 5mm 铜柱 + 23mm 净空，EC11 从顶盖探出)
    "pcb_standoff_h": 5.0,          # PCB 离中隔板的绝缘铜柱高度
    "plate_t": 3.0,                 # 机身平板厚度 (3.0mm 亚克力 / POM / 铝)
    "head_front_t": 4.0,            # 猫耳头壳前框厚度 (4.0mm POM / 亚克力，容纳两级沉台)
    "head_back_t": 3.0,             # 猫耳头壳后盖厚度
    "cnc_tool_d": 3.0,              # 3 轴 CNC 最小平底立铣刀直径 (决定内角最小圆角 R >= tool_d/2 + 0.1)
    "slot_clearance": 0.20,         # 榫槽装配单边间隙 (亚克力/POM 推荐 0.15~0.25mm)
}


# ==============================================================================
# ★ 二、已实测/图纸锁死参数（来自 build_easyeda_v3.py 与金逸晨 1.54" 工程图）
# ==============================================================================
MIL_TO_MM = 0.0254

# 1. PCB v3.0B (98.0 × 98.0 × 1.6 mm)
#    车体坐标映射约定：
#      车头 = -Y，车尾 = +Y，车左 = -X，车右 = +X
#      PCB 原点 (0,0) 在左下角 -> 映射到车体:
#        X_car = (px_mm - 49.0) + PCB_OX
#        Y_car = (py_mm - 49.0) + PCB_OY
PCB_W = 98.0
PCB_H = 98.0
PCB_T = 1.6
PCB_M3_MARGIN = 5.0                 # 197 mil = 5.0 mm
PCB_HOLE_DX = PCB_W - 2 * PCB_M3_MARGIN  # 88.0 mm
PCB_HOLE_DY = PCB_H - 2 * PCB_M3_MARGIN  # 88.0 mm

# 主板在机甲内腔中微偏移 (+5, -5)，给左侧 J_DC_PWR 与后侧 J_DC_MCU 弯头留出 16mm 充裕走线通道！
PCB_OX = +5.0
PCB_OY = -5.0

def pcb_mil_to_car(x_mil: float, y_mil: float) -> Tuple[float, float]:
    return (x_mil * MIL_TO_MM - PCB_W / 2.0 + PCB_OX,
            y_mil * MIL_TO_MM - PCB_H / 2.0 + PCB_OY)

# 从 build_easyeda_v3.py 精确换算的板载交互件坐标 (车体坐标系)
EC11_CAR = pcb_mil_to_car(3120, 480)        # (+35.25, -41.81) 右前角高耸旋钮
SW1_CAR = pcb_mil_to_car(1220, 360)         # (-13.01, -44.86) 前左按键
SW2_CAR = pcb_mil_to_car(1940, 360)         # (+5.28,  -44.86) 前中按键
USB_C_CAR_Y = pcb_mil_to_car(0, 1800)[1]    # (-8.28) 左侧双 USB-C 中心 Y
DC_PWR_CAR = pcb_mil_to_car(440, 3440)      # (-32.82, +33.38) 左后动力 DC 口 (向 -X 出线)
DC_MCU_CAR = pcb_mil_to_car(1460, 3480)     # (-6.92,  +34.39) 后侧主控 DC 口 (向 +Y 出线)
MIC_CAR = pcb_mil_to_car(440, 2430)         # (-32.82, +7.72)  麦克风排母位
ANT_X_MIN_CAR, ANT_Y_MIN_CAR = pcb_mil_to_car(3020, 1350)
ANT_X_MAX_CAR, ANT_Y_MAX_CAR = pcb_mil_to_car(3838, 2250)

# 2. 金逸晨 1.54" ST7789 240×240 彩屏官方尺寸
LCD_PCB_W = 32.00
LCD_PCB_H = 43.70
LCD_PCB_T = 1.50
LCD_HOLE_DX = 26.95
LCD_HOLE_DY = 38.65
LCD_BL_W = 31.52
LCD_BL_H = 31.87
LCD_AA_W = 27.72
LCD_AA_H = 27.72
LCD_AA_DY = -0.80
LCD_BL_DY = -1.425
LCD_HDR_W = 18.20

# 3. 9 珠圆形 WS2812B 灯环 + 未来摄像头预留
LED_RING_OD = 32.20
LED_RING_ID = 17.60
CAM_LENS_D = 10.50

# 4. 机甲车身外廓尺寸 (确保 16mm DC 弯头净空 + 四角主铜柱距 PCB M3 孔 > 9mm)
BODY_W = 136.0                      # 外宽 X ∈ [-68, +68]
BODY_L = 136.0                      # 外长 Y ∈ [-68, +68]
BODY_CHAMFER = 12.0                 # 四角赛博机甲 45° 切角
WALL_CENTER = 61.5                  # 四块透明侧板中心线 (内壁 ±60.0, 外壁 ±63.0)
WALL_INNER = WALL_CENTER - USER_MEASURED["plate_t"] / 2.0  # 60.0 mm (内腔 120×120mm)
MAIN_POST_XY = 55.0                 # 四角主锁紧 M3 铜柱中心 (±55.0, ±55.0，距侧板内壁5mm、距CNC_02边4.5mm)
SIDE_PANEL_W = 98.0                 # 四块侧板宽度 (X/Y ∈ [-49, +49]，两端完全避让四角主铜柱)
TAB_W = 18.0                        # 榫头宽度
TAB_POS = (-28.0, +28.0)            # 每块侧板上下各 2 个定位榫头中心

# 5. Z 轴层高计算 (Z=0 为地面)
P = USER_MEASURED
T_PLATE = P["plate_t"]
R_CNC = P["cnc_tool_d"] / 2.0 + 0.15  # Ø3mm 铣刀 -> 最小安全内圆角 R=1.65mm

Z_WHEEL_CENTER = P["wheel_diameter"] / 2.0                    # 21.5 mm
Z_CHASSIS_BOT = Z_WHEEL_CENTER - 5.0                          # 16.5 mm (不锈钢底盘底面离地间隙)
Z_CHASSIS_TOP = Z_CHASSIS_BOT + P["chassis_plate_t"]          # 18.5 mm
Z_DECK1_BOT = Z_CHASSIS_TOP + P["chassis_deck_lift"]          # 38.5 mm (底托板架高 20mm -> 离车轮顶 43mm 虽略低但底盘居中；检查！)
# ★ 关键几何护栏：底托板底面必须严格高于车轮最顶端 (wheel_diameter + 4mm 净空)！
MIN_SAFE_DECK1_BOT = P["wheel_diameter"] + 4.0                # 47.0 mm
if Z_DECK1_BOT < MIN_SAFE_DECK1_BOT:
    Z_DECK1_BOT = MIN_SAFE_DECK1_BOT
    EFFECTIVE_LIFT = Z_DECK1_BOT - Z_CHASSIS_TOP              # 自动抬升至 28.5mm (配 28~30mm 铜柱，100% 永不蹭胎！)
else:
    EFFECTIVE_LIFT = P["chassis_deck_lift"]

Z_DECK1_TOP = Z_DECK1_BOT + T_PLATE                           # 50.0 mm (CNC_01 顶面 = L1 地板)
Z_MID_BOT = Z_DECK1_TOP + P["layer1_clear_h"]                 # 80.0 mm (CNC_02 底面)
Z_MID_TOP = Z_MID_BOT + T_PLATE                               # 83.0 mm (CNC_02 顶面)
Z_PCB_BOT = Z_MID_TOP + P["pcb_standoff_h"]                   # 88.0 mm (PCB v3.0B 底面)
Z_PCB_TOP = Z_PCB_BOT + PCB_T                                 # 89.6 mm (PCB v3.0B 顶面)
Z_DECK3_BOT = Z_MID_TOP + P["layer2_clear_h"]                 # 111.0 mm (CNC_03 顶盖底面)
Z_DECK3_TOP = Z_DECK3_BOT + T_PLATE                           # 114.0 mm (CNC_03 顶盖顶面)

SIDE_CLEAR_H = Z_DECK3_BOT - Z_DECK1_TOP                      # 61.0 mm (底托顶到顶盖底净高)
SIDE_TOTAL_H = SIDE_CLEAR_H + 2 * T_PLATE                     # 67.0 mm (含上下各 3mm 榫头，全插入上下板)

# 头部云台与猫耳头壳 Z 坐标 (车头朝 -Y)
GIMBAL_CENTER = (0.0, -8.0)                                   # 云台装在顶板居中微偏前，平衡车尾电机/电池重心
Z_GIMBAL_TOP = Z_DECK3_TOP + P["gimbal_total_h"]              # 172.0 mm (俯仰轴/头壳中心高度)
HEAD_W = 50.0
HEAD_H = 88.0                                                 # 抬高猫耳肩线，确保摄像头孔上方留足 3.5mm+ 肉厚
HEAD_CENTER_Z = Z_GIMBAL_TOP + 8.0                            # 180.0 mm
HEAD_Y_BACK = GIMBAL_CENTER[1] - 12.0                         # 头壳后背贴云台前面

# L1 动力层内各模块水平中心 (X, Y)
BAT_POS = (0.0, +16.0)                                        # V8 电池盒居中偏后，X ∈ [-49.5, +49.5], Y ∈ [-6.25, +38.25]
PCA_POS = (+16.0, -25.0)                                      # PCA9685 靠右前，紧邻主板右上排针，与底盘左前腰槽零干涉
SPK_POS = (-41.0, -30.0)                                      # 3020 喇叭竖放靠左前 (20×30mm)，远离底盘腰槽与电池槽


# ==============================================================================
# ★ 三、几何基元构造工具（2D Shapely + 真圆弧 DXF 元数据 + 水密 STL 网格）
# ==============================================================================

@dataclass
class CircleFeat:
    cx: float
    cy: float
    r: float
    layer: str = "02_THRU_HOLES"
    depth: Optional[float] = None  # None=通孔, float=沉台盲孔深度


@dataclass
class SlotFeat:
    cx: float
    cy: float
    length: float       # 总长 (含两端半圆)
    width: float        # 槽宽 (直径)
    angle_deg: float = 0.0
    layer: str = "02_THRU_HOLES"
    depth: Optional[float] = None


@dataclass
class RectFeat:
    cx: float
    cy: float
    w: float
    h: float
    r: float = 0.0      # 圆角半径
    layer: str = "02_THRU_HOLES"
    depth: Optional[float] = None


@dataclass
class CNCPart:
    code: str
    name: str
    material: str
    thickness: float
    outline_pts: List[Tuple[float, float]]           # 外廓顶点 (CCW)
    outline_fillet: float                            # 外廓统一倒圆 (0=保留棱角)
    thru_circles: List[CircleFeat]
    thru_slots: List[SlotFeat]
    thru_rects: List[RectFeat]
    pockets: List[Tuple[Polygon, float, str]]        # (沉台/盲槽多边形, 深度mm, 说明)
    notes: List[str]
    color_rgba: Tuple[float, float, float, float]    # 3D 渲染颜色 (R,G,B,A)
    # 3D 装配位姿: 局部 (x,y,z∈[0,thickness]) -> 世界 (X,Y,Z)
    pose: str = "XY"                                 # "XY", "FRONT_XZ", "REAR_XZ", "LEFT_YZ", "RIGHT_YZ", "HEAD_XZ"
    pose_origin: Tuple[float, float, float] = (0.0, 0.0, 0.0)


def chamfered_rect_pts(w: float, h: float, c: float) -> List[Tuple[float, float]]:
    hw, hh = w / 2.0, h / 2.0
    if c <= 0:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [
        (-hw + c, -hh), (hw - c, -hh),
        (hw, -hh + c), (hw, hh - c),
        (hw - c, hh), (-hw + c, hh),
        (-hw, hh - c), (-hw, -hh + c),
    ]


def rounded_rect_poly(cx: float, cy: float, w: float, h: float, r: float, segs: int = 12) -> Polygon:
    hw, hh = w / 2.0, h / 2.0
    r = max(0.0, min(r, hw - 1e-3, hh - 1e-3))
    if r < 1e-4:
        return Polygon([
            (cx - hw, cy - hh), (cx + hw, cy - hh),
            (cx + hw, cy + hh), (cx - hw, cy + hh),
        ])
    inner = Polygon([
        (cx - hw + r, cy - hh + r), (cx + hw - r, cy - hh + r),
        (cx + hw - r, cy + hh - r), (cx - hw + r, cy + hh - r),
    ])
    return inner.buffer(r, quad_segs=segs)


def slot_poly(s: SlotFeat, segs: int = 16) -> Polygon:
    r = s.width / 2.0
    straight = max(0.0, s.length - s.width)
    if straight < 1e-4:
        return Point(s.cx, s.cy).buffer(r, quad_segs=segs)
    p1 = Point(-straight / 2.0, 0.0)
    p2 = Point(+straight / 2.0, 0.0)
    base = shapely.LineString([p1, p2]).buffer(r, quad_segs=segs)
    if abs(s.angle_deg) > 1e-4:
        base = shp_rotate(base, s.angle_deg, origin=(0, 0))
    return shp_translate(base, s.cx, s.cy)


def side_panel_with_tabs_pts(w: float, h_clear: float, t: float, tab_w: float, tab_xs: Sequence[float]) -> List[Tuple[float, float]]:
    """构造带上下定位榫头的 2D 侧板轮廓（局部 X∈[-w/2, w/2], Y∈[-h_clear/2 - t, +h_clear/2 + t]）"""
    hw = w / 2.0
    hy = h_clear / 2.0
    ht = tab_w / 2.0
    xs_sorted = sorted(tab_xs)
    pts: List[Tuple[float, float]] = [(-hw, -hy)]
    # 下边 (左->右) 加向下榫头
    for tx in xs_sorted:
        pts.extend([
            (tx - ht, -hy),
            (tx - ht, -hy - t),
            (tx + ht, -hy - t),
            (tx + ht, -hy),
        ])
    pts.extend([(hw, -hy), (hw, hy)])
    # 上边 (右->左) 加向上榫头
    for tx in reversed(xs_sorted):
        pts.extend([
            (tx + ht, hy),
            (tx + ht, hy + t),
            (tx - ht, hy + t),
            (tx - ht, hy),
        ])
    pts.append((-hw, hy))
    return pts


def neko_head_outline_pts(w: float, h: float) -> List[Tuple[float, float]]:
    """机甲猫耳头壳外廓 (CCW)，顶部双尖猫耳 + 充裕额头肉厚容纳摄像头孔"""
    hw = w / 2.0
    y_bot = -h / 2.0 + 4.0       # -40
    y_shoulder = h / 2.0 - 18.0  # +26 (头顶肩线)
    y_ear_tip = h / 2.0          # +44 (猫耳尖)
    y_valley = y_shoulder + 2.0  # +28 (两耳之间凹谷，距 Ø10 摄像头孔顶 25.5 有充足肉厚)
    c = 6.0                      # 底部机甲斜角
    return [
        (-hw + c, y_bot),
        (hw - c, y_bot),
        (hw, y_bot + c),
        (hw, y_shoulder),
        (hw - 4.0, y_ear_tip),
        (hw - 12.0, y_ear_tip),
        (hw - 17.5, y_valley),
        (-hw + 17.5, y_valley),
        (-hw + 12.0, y_ear_tip),
        (-hw + 4.0, y_ear_tip),
        (-hw, y_shoulder),
        (-hw, y_bot + c),
    ]


def build_part_2d_solid(part: CNCPart) -> Polygon:
    outer = Polygon(part.outline_pts)
    if part.outline_fillet > 0:
        r = part.outline_fillet
        outer = outer.buffer(-r, join_style=2).buffer(r, quad_segs=10)
    holes = []
    for c in part.thru_circles:
        holes.append(Point(c.cx, c.cy).buffer(c.r, quad_segs=24))
    for s in part.thru_slots:
        holes.append(slot_poly(s, segs=14))
    for rc in part.thru_rects:
        holes.append(rounded_rect_poly(rc.cx, rc.cy, rc.w, rc.h, rc.r, segs=10))
    if holes:
        res = outer.difference(unary_union(holes))
    else:
        res = outer
    if isinstance(res, MultiPolygon):
        res = max(res.geoms, key=lambda g: g.area)
    return res


def polygon_to_mesh_prism(poly: Polygon, z0: float, z1: float) -> Tuple[np.ndarray, np.ndarray]:
    """用 Shapely constrained_delaunay_triangles 将带孔 2D 多边形拉伸为水密 3D 三角网格"""
    tris = shapely.constrained_delaunay_triangles(poly)
    verts: List[Tuple[float, float, float]] = []
    vmap: Dict[Tuple[float, float, float], int] = {}

    def add_v(x: float, y: float, z: float) -> int:
        key = (round(x, 4), round(y, 4), round(z, 4))
        idx = vmap.get(key)
        if idx is None:
            idx = len(verts)
            verts.append((float(x), float(y), float(z)))
            vmap[key] = idx
        return idx

    faces: List[Tuple[int, int, int]] = []
    geoms = tris.geoms if hasattr(tris, "geoms") else [tris]
    for g in geoms:
        if g.area < 1e-6:
            continue
        if not poly.contains(g.representative_point()):
            continue
        coords = list(g.exterior.coords)[:3]
        if len(coords) < 3:
            continue
        # 确保 CCW
        (x0, y0), (x1, y1), (x2, y2) = coords[0][:2], coords[1][:2], coords[2][:2]
        cross = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        if cross < 0:
            coords = [coords[0], coords[2], coords[1]]
        # 顶面 (CCW -> +Z)
        t0, t1, t2 = (add_v(c[0], c[1], z1) for c in coords)
        faces.append((t0, t1, t2))
        # 底面 (CW -> -Z)
        b0, b1, b2 = (add_v(c[0], c[1], z0) for c in coords)
        faces.append((b0, b2, b1))

    # 侧面墙（外环 CCW，内孔 CW）
    rings = [(list(poly.exterior.coords), True)] + [(list(r.coords), False) for r in poly.interiors]
    for ring, is_ext in rings:
        # 保证外环 CCW、内孔 CW
        area2 = sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1))
        if (is_ext and area2 < 0) or (not is_ext and area2 > 0):
            ring = list(reversed(ring))
        for i in range(len(ring) - 1):
            ax, ay = ring[i][:2]
            bx, by = ring[i + 1][:2]
            if math.hypot(bx - ax, by - ay) < 1e-5:
                continue
            v_b0 = add_v(ax, ay, z0)
            v_b1 = add_v(bx, by, z0)
            v_t1 = add_v(bx, by, z1)
            v_t0 = add_v(ax, ay, z1)
            faces.append((v_b0, v_b1, v_t1))
            faces.append((v_b0, v_t1, v_t0))

    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int32)


def build_part_3d_local_mesh(part: CNCPart) -> Tuple[np.ndarray, np.ndarray]:
    """构建单个 CNC 零件的局部 3D 水密网格（支持多级盲槽沉台分级拉伸）"""
    base_2d = build_part_2d_solid(part)
    if not part.pockets:
        return polygon_to_mesh_prism(base_2d, 0.0, part.thickness)

    # 分层切片：把 [0, thickness] 按各沉台底面高度切片（默认沉台从 Z=0 背面铣入，或从顶面铣入）
    # 约定：pockets 里的 depth 表示从 Z=0（内侧/背面）向上铣去的深度 [0, depth]
    depths = sorted({0.0, part.thickness} | {min(part.thickness - 0.2, max(0.2, d)) for _, d, _ in part.pockets})
    all_v = []
    all_f = []
    v_offset = 0
    for i in range(len(depths) - 1):
        za, zb = depths[i], depths[i + 1]
        z_mid = (za + zb) / 2.0
        layer_poly = base_2d
        for p_poly, p_depth, _ in part.pockets:
            if z_mid < p_depth:
                layer_poly = layer_poly.difference(p_poly)
        if layer_poly.is_empty:
            continue
        geoms = layer_poly.geoms if isinstance(layer_poly, MultiPolygon) else [layer_poly]
        for g in geoms:
            if g.area < 1e-4:
                continue
            v, f = polygon_to_mesh_prism(g, za, zb)
            all_v.append(v)
            all_f.append(f + v_offset)
            v_offset += len(v)
    return np.vstack(all_v), np.vstack(all_f)


def transform_local_to_world(verts: np.ndarray, pose: str, origin: Tuple[float, float, float]) -> np.ndarray:
    """将局部 2D/3D 零件网格变换到世界装配坐标 (车头=-Y, 车尾=+Y, 左=-X, 右=+X, 上=+Z)"""
    ox, oy, oz = origin
    x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
    if pose == "XY":
        wx, wy, wz = x + ox, y + oy, z + oz
    elif pose == "FRONT_XZ":
        # 前面板：局部 +Z(沉台在 Z=0) 朝车外 -Y，Z=0 朝车内 +Y -> wy = oy - z
        wx, wy, wz = x + ox, oy - z, y + oz
    elif pose == "REAR_XZ":
        # 后背板：局部 Z=0 朝车内 -Y，+Z 朝车外 +Y
        wx, wy, wz = -x + ox, oy + z, y + oz
    elif pose == "LEFT_YZ":
        # 左侧板：局部 +X 朝车尾 +Y，Z=0 朝车内 +X，+Z 朝车外 -X
        wx, wy, wz = ox - z, x + oy, y + oz
    elif pose == "RIGHT_YZ":
        # 右侧板：局部 +X 朝车头 -Y，Z=0 朝车内 -X，+Z 朝车外 +X
        wx, wy, wz = ox + z, -x + oy, y + oz
    elif pose == "HEAD_FRONT_XZ":
        # 头壳前框：Z=0(背面沉台) 朝 +Y(贴屏幕)，+Z(正面视窗) 朝 -Y(车头前方)
        wx, wy, wz = x + ox, oy - z, y + oz
    elif pose == "HEAD_BACK_XZ":
        # 头壳后盖：Z=0(内侧避让槽) 朝 -Y(贴屏幕背面)，+Z 朝 +Y(贴云台)
        wx, wy, wz = x + ox, oy + z, y + oz
    else:
        raise ValueError(f"Unknown pose: {pose}")
    return np.column_stack([wx, wy, wz])


def write_binary_stl(path: Path, meshes: Sequence[Tuple[np.ndarray, np.ndarray]], header_text: str = "ESP32 Neko Tank v3.0B CNC") -> int:
    total_tris = sum(len(f) for _, f in meshes)
    header = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b"\x00")
    with path.open("wb") as fp:
        fp.write(header)
        fp.write(struct.pack("<I", total_tris))
        for v, f in meshes:
            p0 = v[f[:, 0]]
            p1 = v[f[:, 1]]
            p2 = v[f[:, 2]]
            n = np.cross(p1 - p0, p2 - p0)
            norms = np.linalg.norm(n, axis=1, keepdims=True)
            norms = np.where(norms < 1e-12, 1.0, norms)
            n = n / norms
            buf = np.zeros(len(f), dtype=[
                ("n", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3), ("attr", "<u2")
            ])
            buf["n"] = n
            buf["v0"] = p0
            buf["v1"] = p1
            buf["v2"] = p2
            fp.write(buf.tobytes())
    return total_tris


def make_box_mesh(cx: float, cy: float, cz: float, sx: float, sy: float, sz: float) -> Tuple[np.ndarray, np.ndarray]:
    poly = rounded_rect_poly(cx, cy, sx, sy, 0.0)
    return polygon_to_mesh_prism(poly, cz - sz / 2.0, cz + sz / 2.0)


def make_cyl_mesh(cx: float, cy: float, z0: float, z1: float, r: float, segs: int = 20) -> Tuple[np.ndarray, np.ndarray]:
    poly = Point(cx, cy).buffer(r, quad_segs=segs // 4 + 2)
    return polygon_to_mesh_prism(poly, z0, z1)


def make_wheel_mesh(cx: float, cy: float, cz: float, r: float, width: float, segs: int = 24) -> Tuple[np.ndarray, np.ndarray]:
    """车轮轴沿 X 方向的圆柱网格"""
    v_z, f = make_cyl_mesh(0.0, 0.0, -width / 2.0, +width / 2.0, r, segs=segs)
    # 旋转：局部 Z -> 世界 X，局部 X -> 世界 Y，局部 Y -> 世界 Z
    wx = v_z[:, 2] + cx
    wy = v_z[:, 0] + cy
    wz = v_z[:, 1] + cz
    return np.column_stack([wx, wy, wz]), f


# ==============================================================================
# ★ 四、定义全部 9 个 3 轴 CNC 机甲透明外壳零件
# ==============================================================================

def create_cnc_parts() -> List[CNCPart]:
    parts: List[CNCPart] = []
    tab_slot_w = T_PLATE + 2 * P["slot_clearance"]     # 3.4 mm
    tab_slot_l = TAB_W + 2 * P["slot_clearance"]       # 18.4 mm
    main_posts = [
        (-MAIN_POST_XY, -MAIN_POST_XY), (+MAIN_POST_XY, -MAIN_POST_XY),
        (-MAIN_POST_XY, +MAIN_POST_XY), (+MAIN_POST_XY, +MAIN_POST_XY),
    ]
    # 侧板插槽公共定义 (XY 平面底托板与顶盖板共用，确保上下 100% 垂直对齐！)
    side_tab_slots = []
    for tx in TAB_POS:
        # 前面板 (-Y) & 后背板 (+Y) 的水平槽
        side_tab_slots.append(SlotFeat(tx, -WALL_CENTER, tab_slot_l, tab_slot_w, 0.0))
        side_tab_slots.append(SlotFeat(tx, +WALL_CENTER, tab_slot_l, tab_slot_w, 0.0))
        # 左侧板 (-X) & 右侧板 (+X) 的竖直槽
        side_tab_slots.append(SlotFeat(-WALL_CENTER, tx, tab_slot_l, tab_slot_w, 90.0))
        side_tab_slots.append(SlotFeat(+WALL_CENTER, tx, tab_slot_l, tab_slot_w, 90.0))

    # ------------------------------------------------------------------
    # CNC_01: 底盘转接托板 (136×136×3.0mm, 推荐 3mm 6061 铝 或 黑 POM)
    # ------------------------------------------------------------------
    c01_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # V8 电池盒四角固定孔 (带 ±3mm 容差：这里用腰槽，下面加入 slots)
    # PCA9685 四角 M3 固定孔
    for sx in (-1, 1):
        for sy in (-1, 1):
            c01_circles.append(CircleFeat(
                PCA_POS[0] + sx * P["pca_hole_dx"] / 2.0,
                PCA_POS[1] + sy * P["pca_hole_dy"] / 2.0,
                1.60,
            ))
    # 3020 喇叭左右两侧束带/螺钉过孔 (各 Ø3.2，远离电池腰槽与底盘腰槽)
    c01_circles.append(CircleFeat(SPK_POS[0] - 12.5, SPK_POS[1], 1.65))
    c01_circles.append(CircleFeat(SPK_POS[0] + 12.5, SPK_POS[1], 1.65))

    c01_slots = list(side_tab_slots)
    # 4WD 不锈钢底盘通用安装腰槽 (4 个纵向长槽 14mm，兼容孔距误差 ±7mm，与前后走线窗零碰撞!)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c01_slots.append(SlotFeat(
                sx * P["chassis_mount_dx"] / 2.0,
                sy * 33.0,
                length=14.0, width=3.4, angle_deg=90.0,
            ))
    # V8 电池盒 4 个横向安装腰槽 (兼容孔距误差 ±4mm)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c01_slots.append(SlotFeat(
                BAT_POS[0] + sx * P["bat_v8_hole_dx"] / 2.0,
                BAT_POS[1] + sy * P["bat_v8_hole_dy"] / 2.0,
                length=9.0, width=3.4, angle_deg=0.0,
            ))
    # 后部 4 路电机线向上过线槽 (Y=+49.5，与底盘后腰槽 Y_max=40 留足 5.5mm 实体筋!)
    c01_slots.append(SlotFeat(0.0, +49.5, length=46.0, width=8.0, angle_deg=0.0))
    # 中央前偏辅助走线槽 (Y=-8.5，与底盘腰槽完全错开)
    c01_slots.append(SlotFeat(0.0, -8.5, length=32.0, width=7.0, angle_deg=0.0))
    # 3020 喇叭竖向辅助出音/减重长槽 (沿 Y 放置)
    c01_slots.append(SlotFeat(SPK_POS[0], SPK_POS[1], length=24.0, width=9.0, angle_deg=90.0))

    parts.append(CNCPart(
        code="CNC_01",
        name="Chassis_Deck_Bottom",
        material="3mm 6061-T6 铝 / 黑 POM",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(BODY_W, BODY_L, BODY_CHAMFER),
        outline_fillet=0.0,
        thru_circles=c01_circles,
        thru_slots=c01_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            f"136x136x{T_PLATE:.1f}mm 悬浮底托板 (架高离地 {Z_DECK1_BOT:.1f}mm 零蹭胎)",
            "含4组通用腰槽对接4WD底盘 + V8电池槽 + PCA9685孔 + 8线电机穿线窗",
            "四周8组榫槽插接透明机甲侧板 (Ø3mm立铣刀一刀成型)",
        ],
        color_rgba=(0.28, 0.32, 0.38, 0.95),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_DECK1_BOT),
    ))

    # ------------------------------------------------------------------
    # CNC_02: L2 主板透明承托隔板 (118×118×3.0mm, 推荐 3mm 透明亚克力 / POM)
    # ------------------------------------------------------------------
    # 四角切角刚好包住主铜柱 (±55.5, ±55.5)，由下 30mm + 上 28mm 铜柱锁夹！
    c02_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # PCB v3.0B 四角 M3 铜柱孔 (左后角预留孔位，其余 3 孔主锁紧)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c02_circles.append(CircleFeat(
                PCB_OX + sx * PCB_HOLE_DX / 2.0,
                PCB_OY + sy * PCB_HOLE_DY / 2.0,
                1.65,
            ))
    c02_slots = [
        # 后侧 8 根电机线 + 主控 DC 线直穿绿端子大槽
        SlotFeat(+10.0, +48.5, length=58.0, width=10.0, angle_deg=0.0),
        # 左侧动力 DC 线 + 喇叭线穿线槽
        SlotFeat(-48.5, +12.0, length=40.0, width=10.0, angle_deg=90.0),
        # 右侧 PCA9685 10 根控制线直穿 J_TB_IN / J_I2C_PCA 槽
        SlotFeat(+50.0, +16.0, length=38.0, width=9.0, angle_deg=90.0),
        # 前侧 9 珠灯环线 + 喇叭线穿线槽
        SlotFeat(-10.0, -51.0, length=36.0, width=8.0, angle_deg=0.0),
    ]
    c02_rects = [
        # 中央大镂空减重 & 透视散热窗 (避开 4 个 PCB 铜柱)
        RectFeat(0.0, -4.0, 62.0, 56.0, r=6.0),
    ]
    parts.append(CNCPart(
        code="CNC_02",
        name="Mid_PCB_Carrier",
        material="3mm 透明亚克力 / 黑 POM",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(119.0, 119.0, 0.0),
        outline_fillet=3.0,
        thru_circles=c02_circles,
        thru_slots=c02_slots,
        thru_rects=c02_rects,
        pockets=[],
        notes=[
            "119x119x3.0mm L2主板承托隔板 (R3圆角，四角主孔壁厚>=2.8mm)",
            "PCB v3.0B 偏移 (+5, -5)mm 留出16mm双DC弯头走线净空",
            "四周穿线槽分别对应8路电机线 / PCA9685 10线 / 双DC / 灯环线",
        ],
        color_rgba=(0.40, 0.72, 0.90, 0.45),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_MID_BOT),
    ))

    # ------------------------------------------------------------------
    # CNC_03: 机甲透明顶盖云台板 (136×136×3.0mm, 强烈推荐 3mm 透明亚克力!)
    # ------------------------------------------------------------------
    c03_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # 右前角 EC11 蓝圆板旋钮探出大圆孔 (Ø28mm 轻松穿过 20mm 旋钮帽且手指好拧)
    c03_circles.append(CircleFeat(EC11_CAR[0], EC11_CAR[1], 14.0))
    # SW1 / SW2 按键顶面直按/延长柱通孔 (Ø11mm)
    c03_circles.append(CircleFeat(SW1_CAR[0], SW1_CAR[1], 5.5))
    c03_circles.append(CircleFeat(SW2_CAR[0], SW2_CAR[1], 5.5))
    # 云台中央穿线大孔 (8根屏幕硅胶线 + 2根舵机线 + 预留4根摄像头线)
    c03_circles.append(CircleFeat(GIMBAL_CENTER[0], GIMBAL_CENTER[1], 7.0))
    # INMP441 顶面拾音阵孔 (左前偏中，远离底部左前喇叭)
    c03_circles.append(CircleFeat(-38.0, -32.0, 2.2))
    c03_circles.append(CircleFeat(-38.0, -25.0, 1.65))
    c03_circles.append(CircleFeat(-38.0, -39.0, 1.65))

    c03_slots = list(side_tab_slots)
    # 成品黑色 2-DOF 云台底座 4 孔 (采用斜向/横向腰槽，兼容 18~26mm 不同孔距支架!)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c03_slots.append(SlotFeat(
                GIMBAL_CENTER[0] + sx * P["gimbal_base_hole_dx"] / 2.0,
                GIMBAL_CENTER[1] + sy * P["gimbal_base_hole_dy"] / 2.0,
                length=8.0, width=3.3, angle_deg=0.0,
            ))
    # 后部与右侧机甲散热格栅槽 (兼顾 Wi-Fi 透波与散热，避开云台底座)
    for y_vent in (24.0, 32.0, 40.0):
        c03_slots.append(SlotFeat(-16.0, y_vent, length=32.0, width=3.6, angle_deg=0.0))
        c03_slots.append(SlotFeat(+22.0, y_vent, length=32.0, width=3.6, angle_deg=0.0))

    parts.append(CNCPart(
        code="CNC_03",
        name="Top_Gimbal_Deck_Clear",
        material="3mm 透明亚克力 (透视主板 + Wi-Fi 透波)",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(BODY_W, BODY_L, BODY_CHAMFER),
        outline_fillet=0.0,
        thru_circles=c03_circles,
        thru_slots=c03_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            "136x136x3.0mm 透明机甲顶盖 (俯视直视 PCB v3.0B 与 ESP32-S3)",
            f"右前角 Ø28mm 孔精准对齐 EC11 ({EC11_CAR[0]:.1f}, {EC11_CAR[1]:.1f})",
            "中央预留双舵机云台4孔腰槽 + Ø14mm 穿线孔 + SW1/SW2按键孔 + 麦孔",
        ],
        color_rgba=(0.75, 0.92, 1.0, 0.35),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_DECK3_BOT),
    ))

    # 侧板局部坐标约定：X ∈ [-49, +49]，Y ∈ [-SIDE_CLEAR_H/2, +SIDE_CLEAR_H/2] (Y=0 对应 Z_mid_side)
    z_side_mid = (Z_DECK1_TOP + Z_DECK3_BOT) / 2.0  # 80.5 mm
    side_pts = side_panel_with_tabs_pts(SIDE_PANEL_W, SIDE_CLEAR_H, T_PLATE, TAB_W, TAB_POS)

    # ------------------------------------------------------------------
    # CNC_04: 前面板灯环装甲 (98×67×3.0mm, 强烈推荐 3mm 磨砂亚克力!)
    # ------------------------------------------------------------------
    # 灯环中心放在前面板中央偏上 (局部 y = +8.0 -> 世界 Z = 88.5mm，避开下层 PCA9685，视觉最居中)
    led_cy = +8.0
    led_pocket_ring = Point(0.0, led_cy).buffer(LED_RING_OD / 2.0 + 0.4, quad_segs=32).difference(
        Point(0.0, led_cy).buffer(LED_RING_ID / 2.0 - 0.3, quad_segs=24)
    )
    c04_circles = [
        # 灯环中心穿线/中心1号灯珠透光孔 (Ø14mm，不遮挡中心第9颗灯珠!)
        CircleFeat(0.0, led_cy, 7.0),
    ]
    c04_slots = []
    # 左下 3020 喇叭出音斜槽 (对应 SPK_POS X=-35, 世界 Z≈55 -> 局部 y ≈ -20)
    for dy in (-23.0, -18.0, -13.0):
        c04_slots.append(SlotFeat(-32.0, dy, length=20.0, width=3.2, angle_deg=0.0))
    # 右侧对称机甲装饰散热槽 (给 PCA9685 散热)
    for dy in (-23.0, -18.0, -13.0):
        c04_slots.append(SlotFeat(+32.0, dy, length=20.0, width=3.2, angle_deg=0.0))
    # 上方左右对称赛博斜切散热孔
    c04_slots.append(SlotFeat(-32.0, +16.0, length=18.0, width=4.0, angle_deg=-25.0))
    c04_slots.append(SlotFeat(+32.0, +16.0, length=18.0, width=4.0, angle_deg=+25.0))

    parts.append(CNCPart(
        code="CNC_04",
        name="Front_LED_Armor_Frosted",
        material="3mm 磨砂亚克力 (灯环匀光展示)",
        thickness=T_PLATE,
        outline_pts=side_pts,
        outline_fillet=0.0,
        thru_circles=c04_circles,
        thru_slots=c04_slots,
        thru_rects=[],
        pockets=[(led_pocket_ring, 1.5, "9珠WS2812B灯环背面沉槽 深1.5mm")],
        notes=[
            "车头前面板：背面铣 Ø33/17mm 深1.5mm 环形沉槽内嵌 9珠 WS2812B 灯环",
            "中央 Ø14mm 孔让第9颗中心灯珠直出，外环8珠透过磨砂亚克力柔和匀光",
            "左下出音格栅正对 3020 喇叭腔体",
        ],
        color_rgba=(0.90, 0.96, 1.0, 0.50),
        pose="FRONT_XZ",
        pose_origin=(0.0, -WALL_INNER, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_05: 后背动力与开关检修板 (98×67×3.0mm, 3mm 透明亚克力)
    # ------------------------------------------------------------------
    # 注意 REAR_XZ 映射：局部 +x -> 世界 -X
    c05_rects = [
        # 下层：V8 电池盒开关 / 充电口 / 快拆检修窗 (世界 Z=54..76 -> 局部 y=-26.5..-4.5)
        RectFeat(0.0, -15.5, 68.0, 20.0, r=3.0),
        # 上层：电机绿端子 & 主控 DC 线检修窗 (世界 Z=91..105 -> 局部 y=+10.5..+24.5)
        RectFeat(0.0, +16.0, 56.0, 14.0, r=3.0),
    ]
    c05_slots = [
        SlotFeat(-38.0, +16.0, length=14.0, width=4.0, angle_deg=90.0),
        SlotFeat(+38.0, +16.0, length=14.0, width=4.0, angle_deg=90.0),
    ]
    parts.append(CNCPart(
        code="CNC_05",
        name="Rear_Power_Access_Clear",
        material="3mm 透明亚克力",
        thickness=T_PLATE,
        outline_pts=side_pts,
        outline_fillet=0.0,
        thru_circles=[],
        thru_slots=c05_slots,
        thru_rects=c05_rects,
        pockets=[],
        notes=[
            "车尾后背板：下层大窗直达 V8 电池盒开关/充电口与拔插维护",
            "上层检修窗方便用螺丝刀拧紧 4 组 8 孔绿色电机端子与插拔主控 DC 线",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.35),
        pose="REAR_XZ",
        pose_origin=(0.0, +WALL_INNER, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_06: 左侧 USB-C 调试装甲板 (98×67×3.0mm, 3mm 透明亚克力)
    # ------------------------------------------------------------------
    # LEFT_YZ 映射：局部 +x -> 世界 +Y，局部 +y -> 世界 +Z (相对 z_side_mid=80.5)
    # ESP32-S3 双 USB-C 位于世界 Y = USB_C_CAR_Y (-8.3), Z ≈ Z_PCB_TOP + 11.5 (101.1) -> 局部 y ≈ +20.6
    usb_local_x = USB_C_CAR_Y
    usb_local_y = (Z_PCB_TOP + 11.5) - z_side_mid
    c06_slots = [
        # 双 Type-C 调试长圆窗 (30×12mm，免拆壳随时插 USB-C 刷机/看串口!)
        SlotFeat(usb_local_x, usb_local_y, length=30.0, width=12.0, angle_deg=0.0),
        # 下层 V8 电池侧边充电/走线辅助长窗 (对应 BAT_POS Y=+16, 局部 y=-16)
        SlotFeat(+16.0, -16.0, length=38.0, width=14.0, angle_deg=0.0),
        # 左前下部装饰散热槽
        SlotFeat(-24.0, -16.0, length=24.0, width=5.0, angle_deg=0.0),
        # 左后上部 J_DC_PWR 散热/观察槽
        SlotFeat(+28.0, +16.0, length=22.0, width=8.0, angle_deg=0.0),
    ]
    parts.append(CNCPart(
        code="CNC_06",
        name="Left_USB_Debug_Clear",
        material="3mm 透明亚克力",
        thickness=T_PLATE,
        outline_pts=side_pts,
        outline_fillet=0.0,
        thru_circles=[],
        thru_slots=c06_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            f"左侧装甲：精准对齐 ESP32-S3 双 Type-C (Y={usb_local_x:.1f}mm) 开 30x12mm 调试窗",
            "下层开窗方便插拔 V8 侧边短一分二 USB-DC 分线或充电线",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.35),
        pose="LEFT_YZ",
        pose_origin=(-WALL_INNER, 0.0, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_07: 右侧 Wi-Fi 透波全景展示板 (98×67×3.0mm, 必须用透明亚克力/POM，严禁金属!)
    # ------------------------------------------------------------------
    # RIGHT_YZ 映射：局部 +x -> 世界 -Y
    c07_slots = [
        # 下层右侧 V8 / PCA9685 散热与 I2C_EXT 传感器外引线槽
        SlotFeat(+16.0, -16.0, length=32.0, width=12.0, angle_deg=0.0),
        SlotFeat(-18.0, -16.0, length=28.0, width=12.0, angle_deg=0.0),
        # 上层斜向机甲散热窗 (全透明亚克力保证 Wi-Fi 天线零衰减，全景秀出红板 TB6612 与 S3)
        SlotFeat(-24.0, +16.0, length=24.0, width=6.0, angle_deg=0.0),
        SlotFeat(+18.0, +16.0, length=24.0, width=6.0, angle_deg=0.0),
    ]
    parts.append(CNCPart(
        code="CNC_07",
        name="Right_WiFi_Showcase_Clear",
        material="3mm 透明亚克力 (Wi-Fi 天线透波区，严禁金属!)",
        thickness=T_PLATE,
        outline_pts=side_pts,
        outline_fillet=0.0,
        thru_circles=[],
        thru_slots=c07_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            "右侧展示板：紧贴 ESP32-S3 Wi-Fi 天线，必须使用亚克力/POM 非金属材料!",
            "全景透视红板 TB6612FNG、主板走线与下层 PCA9685 驱动板",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.35),
        pose="RIGHT_YZ",
        pose_origin=(+WALL_INNER, 0.0, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_08: 猫耳机甲头壳前框 (50×88×4.0mm, 4mm POM / 透明或白亚克力)
    # ------------------------------------------------------------------
    # 局部原点 (0, 0) 对应 1.54" ST7789 屏幕 PCB 中心下偏 7.5mm (让出充裕额头放摄像头且不破边!)
    lcd_cy = -7.5
    head_pts = neko_head_outline_pts(HEAD_W, HEAD_H)
    c08_circles = [
        # 未来方案 A: ESP32-S3-CAM (OV3660/OV2640) 镜头孔 (Y=+20.5, 距顶部凹谷 +28 留足 2.5mm+ 实体壁厚!)
        CircleFeat(0.0, +20.5, CAM_LENS_D / 2.0),
    ]
    # 屏幕四角 M3 锁紧通孔 (与后盖对穿 M3 螺钉，精准对齐金逸晨 26.95 × 38.65 mm)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c08_circles.append(CircleFeat(
                sx * LCD_HOLE_DX / 2.0,
                lcd_cy + sy * LCD_HOLE_DY / 2.0,
                1.60,
            ))
    # 正面屏幕视窗 (28.4 × 28.4 mm, R=1.7mm 适配 Ø3mm 铣刀)
    c08_rects = [
        RectFeat(0.0, lcd_cy + LCD_AA_DY, LCD_AA_W + 0.68, LCD_AA_H + 0.68, r=R_CNC),
    ]
    # 背面两级 CNC 沉台 (从 Z=0 背面铣入)
    # 1) PCB 外框沉槽 (32.6 × 44.3 × 深 1.6mm，四角 Ø3.2mm 狗骨头清角确保直角 PCB 轻松落槽)
    pcb_pocket = rounded_rect_poly(0.0, lcd_cy, LCD_PCB_W + 0.6, LCD_PCB_H + 0.6, r=0.5)
    for sx in (-1, 1):
        for sy in (-1, 1):
            dogbone = Point(sx * (LCD_PCB_W / 2.0 + 0.1), lcd_cy + sy * (LCD_PCB_H / 2.0 + 0.1)).buffer(1.65, quad_segs=12)
            pcb_pocket = pcb_pocket.union(dogbone)
    # 2) 玻璃背光层深沉槽 (32.1 × 32.5 × 总深 2.7mm)
    glass_pocket = rounded_rect_poly(0.0, lcd_cy + LCD_BL_DY, LCD_BL_W + 0.6, LCD_BL_H + 0.6, r=R_CNC)
    # 3) 顶部 8P 排针避让槽 (深 2.4mm)
    hdr_pocket = rounded_rect_poly(0.0, lcd_cy + LCD_PCB_H / 2.0 - 2.5, LCD_HDR_W + 2.0, 5.5, r=1.65)

    parts.append(CNCPart(
        code="CNC_08",
        name="Head_Neko_Front_Bezel",
        material="4mm POM (黑/白) 或 4mm 亚克力",
        thickness=P["head_front_t"],
        outline_pts=head_pts,
        outline_fillet=1.5,
        thru_circles=c08_circles,
        thru_slots=[],
        thru_rects=c08_rects,
        pockets=[
            (pcb_pocket, 1.6, "ST7789 PCB背面沉槽+狗骨头清角 深1.6mm"),
            (glass_pocket, 2.7, "ST7789 玻璃背光深槽 总深2.7mm"),
            (hdr_pocket, 2.4, "顶部8P排针避让槽 深2.4mm"),
        ],
        notes=[
            "50x82x4.0mm 机甲猫耳头壳前框，严格按金逸晨 1.54\" ST7789 官方图纸建模",
            "正面 28.4x28.4mm 视窗 + 上方预留 Ø10.5mm ESP32-S3-CAM 镜头孔",
            "背面两级沉台+狗骨头清角，Ø3mm铣刀单面即可加工到位",
        ],
        color_rgba=(0.18, 0.21, 0.27, 0.96),
        pose="HEAD_FRONT_XZ",
        pose_origin=(GIMBAL_CENTER[0], HEAD_Y_BACK - 2.0, HEAD_CENTER_Z),
    ))

    # ------------------------------------------------------------------
    # CNC_09: 猫耳机甲头壳后背板 (50×82×3.0mm, 3mm POM / 透明亚克力)
    # ------------------------------------------------------------------
    c09_circles = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            c09_circles.append(CircleFeat(
                sx * LCD_HOLE_DX / 2.0,
                lcd_cy + sy * LCD_HOLE_DY / 2.0,
                1.65,
            ))
    c09_slots = [
        # 下方 8 根屏幕硅胶线 + 4 根摄像头线出线槽
        SlotFeat(0.0, lcd_cy - 25.0, length=16.0, width=6.0, angle_deg=0.0),
    ]
    # 成品双舵机云台顶部 4 孔安装腰槽 (兼容 18~26mm 孔距)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c09_slots.append(SlotFeat(
                sx * P["gimbal_top_hole_dx"] / 2.0,
                lcd_cy + sy * P["gimbal_top_hole_dy"] / 2.0,
                length=7.0, width=3.2, angle_deg=0.0,
            ))
    back_pocket = rounded_rect_poly(0.0, lcd_cy + 1.0, 26.0, 32.0, r=3.0)

    parts.append(CNCPart(
        code="CNC_09",
        name="Head_Neko_Back_Cover",
        material="3mm POM 或 透明亚克力",
        thickness=P["head_back_t"],
        outline_pts=head_pts,
        outline_fillet=1.5,
        thru_circles=c09_circles,
        thru_slots=c09_slots,
        thru_rects=[],
        pockets=[(back_pocket, 1.4, "屏幕背面元件与焊点避让沉槽 深1.4mm")],
        notes=[
            "50x82x3.0mm 猫耳头壳后盖，4颗M3螺钉与前框对锁夹紧ST7789屏幕",
            "中央4个腰槽直连成品双MG90S云台顶板，下方留16x6mm硅胶线出口",
        ],
        color_rgba=(0.68, 0.85, 0.98, 0.48),
        pose="HEAD_BACK_XZ",
        pose_origin=(GIMBAL_CENTER[0], HEAD_Y_BACK, HEAD_CENTER_Z),
    ))

    return parts


# ==============================================================================
# ★ 五、硬件占坑模型（用于 3D 装配展示与零干涉校验）
# ==============================================================================

def build_hardware_reference_meshes() -> List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]]:
    """返回 [(step_layer, label, rgba, verts, faces), ...]"""
    items = []

    # STEP0: 4WD 不锈钢底盘 + 4 个宽胎
    v, f = make_box_mesh(0.0, 0.0, (Z_CHASSIS_BOT + Z_CHASSIS_TOP) / 2.0,
                         P["chassis_plate_w"], P["chassis_plate_l"], P["chassis_plate_t"])
    items.append(("STEP0_CHASSIS_4WD", "4WD_Chassis_Steel", (0.72, 0.75, 0.78, 0.95), v, f))
    wx_off = P["wheel_outer_span"] / 2.0 - P["wheel_width"] / 2.0
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_wheel_mesh(sx * wx_off, sy * 26.0, Z_WHEEL_CENTER,
                                   P["wheel_diameter"] / 2.0, P["wheel_width"])
            items.append(("STEP0_CHASSIS_4WD", f"Wheel_{sx}_{sy}", (0.14, 0.14, 0.16, 0.98), v, f))
    # 4 根底盘架高铜柱
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_cyl_mesh(sx * P["chassis_mount_dx"] / 2.0, sy * P["chassis_mount_dy"] / 2.0,
                                 Z_CHASSIS_TOP, Z_DECK1_BOT, 3.0)
            items.append(("STEP0_CHASSIS_4WD", "Lift_Standoff", (0.85, 0.68, 0.25, 1.0), v, f))

    # STEP1: L1 动力层 (V8 18650 电池盒 + PCA9685 + 3020 喇叭 + 4 根外框主铜柱)
    v, f = make_box_mesh(BAT_POS[0], BAT_POS[1], Z_DECK1_TOP + P["bat_v8_h"] / 2.0,
                         P["bat_v8_l"], P["bat_v8_w"], P["bat_v8_h"])
    items.append(("STEP1_POWER_PCA", "Battery_V8_18650", (0.20, 0.65, 0.42, 0.95), v, f))
    v, f = make_box_mesh(PCA_POS[0], PCA_POS[1], Z_DECK1_TOP + P["pca_h"] / 2.0,
                         P["pca_l"], P["pca_w"], P["pca_h"])
    items.append(("STEP1_POWER_PCA", "PCA9685_Board", (0.12, 0.32, 0.72, 0.95), v, f))
    v, f = make_box_mesh(SPK_POS[0], SPK_POS[1], Z_DECK1_TOP + P["spk_h"] / 2.0,
                         P["spk_w"], P["spk_l"], P["spk_h"])
    items.append(("STEP1_POWER_PCA", "Speaker_3020", (0.18, 0.18, 0.20, 0.98), v, f))
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_cyl_mesh(sx * MAIN_POST_XY, sy * MAIN_POST_XY, Z_DECK1_TOP, Z_DECK3_BOT, 3.0)
            items.append(("STEP1_POWER_PCA", "Main_Standoff_M3", (0.85, 0.68, 0.25, 1.0), v, f))

    # STEP2: L2 PCB v3.0B + 核心大器件 (ESP32-S3, TB6612, 绿端子, 双DC口, EC11 旋钮, 9珠灯环)
    v, f = make_box_mesh(PCB_OX, PCB_OY, (Z_PCB_BOT + Z_PCB_TOP) / 2.0, PCB_W, PCB_H, PCB_T)
    items.append(("STEP2_PCB_V3B", "PCB_v3.0B_98x98", (0.10, 0.48, 0.22, 0.98), v, f))
    # ESP32-S3 核心板
    s3_cx, s3_cy = pcb_mil_to_car(1900, 1800)
    v, f = make_box_mesh(s3_cx, s3_cy, Z_PCB_TOP + 9.0, 56.0, 28.0, 18.0)
    items.append(("STEP2_PCB_V3B", "ESP32_S3_N16R8", (0.12, 0.12, 0.15, 0.98), v, f))
    # 红板 TB6612FNG
    tb_cx, tb_cy = pcb_mil_to_car(2980, 2960)
    v, f = make_box_mesh(tb_cx, tb_cy, Z_PCB_TOP + 8.0, 20.5, 20.5, 16.0)
    items.append(("STEP2_PCB_V3B", "TB6612FNG_Red", (0.82, 0.18, 0.18, 0.98), v, f))
    # 4 组绿色电机螺丝端子
    term_cx, term_cy = pcb_mil_to_car(2720, 3600)
    v, f = make_box_mesh(term_cx, term_cy, Z_PCB_TOP + 6.5, 41.0, 8.0, 13.0)
    items.append(("STEP2_PCB_V3B", "Motor_Terminals_8P", (0.35, 0.68, 0.28, 0.98), v, f))
    # EC11 高耸旋钮帽 (探出顶盖!)
    v, f = make_cyl_mesh(EC11_CAR[0], EC11_CAR[1], Z_PCB_TOP, Z_PCB_TOP + 16.0, 12.5)
    items.append(("STEP2_PCB_V3B", "EC11_Base", (0.12, 0.45, 0.78, 0.98), v, f))
    v, f = make_cyl_mesh(EC11_CAR[0], EC11_CAR[1], Z_PCB_TOP + 16.0, Z_PCB_TOP + 34.0, 8.5)
    items.append(("STEP2_PCB_V3B", "EC11_Knob", (0.15, 0.58, 0.95, 0.98), v, f))
    # 9 珠 WS2812B 圆形灯环 (嵌在前面板背面)
    led_ring_2d = Point(0.0, 0.0).buffer(LED_RING_OD / 2.0, quad_segs=24).difference(
        Point(0.0, 0.0).buffer(LED_RING_ID / 2.0, quad_segs=18)
    )
    lv, lf = polygon_to_mesh_prism(led_ring_2d, 0.0, 3.0)
    lv_w = transform_local_to_world(lv, "FRONT_XZ", (0.0, -WALL_INNER + 1.5, (Z_DECK1_TOP + Z_DECK3_BOT) / 2.0 + 8.0))
    items.append(("STEP2_PCB_V3B", "WS2812B_9LED_Ring", (1.0, 0.35, 0.78, 0.95), lv_w, lf))
    # Wi-Fi 天线净空参考框
    v, f = make_box_mesh((ANT_X_MIN_CAR + ANT_X_MAX_CAR) / 2.0, (ANT_Y_MIN_CAR + ANT_Y_MAX_CAR) / 2.0,
                         Z_PCB_TOP + 10.0, ANT_X_MAX_CAR - ANT_X_MIN_CAR, ANT_Y_MAX_CAR - ANT_Y_MIN_CAR, 20.0)
    items.append(("REF_WIFI_ANTENNA", "WiFi_Antenna_Keepout", (0.85, 0.20, 0.90, 0.25), v, f))

    # STEP4: 成品双舵机云台 + 1.54" ST7789 彩屏
    v, f = make_box_mesh(GIMBAL_CENTER[0], GIMBAL_CENTER[1], Z_DECK3_TOP + P["gimbal_total_h"] / 2.0,
                         P["gimbal_base_w"], P["gimbal_base_l"], P["gimbal_total_h"])
    items.append(("STEP4_GIMBAL_HEAD", "Dual_MG90S_Gimbal", (0.15, 0.16, 0.18, 0.92), v, f))
    v, f = make_box_mesh(GIMBAL_CENTER[0], HEAD_Y_BACK - 1.0, HEAD_CENTER_Z - 6.0,
                         LCD_PCB_W, 2.6, LCD_PCB_H)
    items.append(("STEP4_GIMBAL_HEAD", "ST7789_1.54_LCD", (0.10, 0.35, 0.85, 0.98), v, f))

    return items


# ==============================================================================
# ★ 六、自动几何干涉与 DFM 工艺校验
# ==============================================================================

def run_clearance_checks() -> List[str]:
    report = []
    # 1. 车轮顶部与底托板底面间隙
    wheel_clearance = Z_DECK1_BOT - P["wheel_diameter"]
    assert wheel_clearance >= 3.0, f"底托板撞车轮! 间隙={wheel_clearance:.2f}mm"
    report.append(f"[OK] 底托板离车轮顶端净空: +{wheel_clearance:.1f} mm (需用 M3×{EFFECTIVE_LIFT:.0f}mm 铜柱架高)")

    # 2. L1 电池盒 / PCA9685 / 喇叭平面与高度干涉检查
    bat_box = rounded_rect_poly(BAT_POS[0], BAT_POS[1], P["bat_v8_l"], P["bat_v8_w"], 0)
    pca_box = rounded_rect_poly(PCA_POS[0], PCA_POS[1], P["pca_l"], P["pca_w"], 0)
    spk_box = rounded_rect_poly(SPK_POS[0], SPK_POS[1], P["spk_w"], P["spk_l"], 0)
    cavity_box = rounded_rect_poly(0, 0, WALL_INNER * 2, WALL_INNER * 2, 0)
    assert cavity_box.contains(bat_box) and cavity_box.contains(pca_box) and cavity_box.contains(spk_box), "L1 器件超出内腔!"
    assert not bat_box.intersects(pca_box), "V8 电池与 PCA9685 碰撞!"
    assert not bat_box.intersects(spk_box), "V8 电池与喇叭碰撞!"
    assert not pca_box.intersects(spk_box), "PCA9685 与喇叭碰撞!"
    bat_h_margin = P["layer1_clear_h"] - P["bat_v8_h"]
    assert bat_h_margin >= 4.0, f"L1 高度不够装电池! 余量={bat_h_margin:.1f}mm"
    report.append(f"[OK] L1 动力层零干涉: 电池顶余量 +{bat_h_margin:.1f} mm, 电池↔PCA 净距 {bat_box.distance(pca_box):.1f} mm, PCA↔喇叭净距 {pca_box.distance(spk_box):.1f} mm")

    # 3. PCB v3.0B 四边 DC 弯头净空 & 与主铜柱最小中心距
    left_gap = (PCB_OX - PCB_W / 2.0) - (-WALL_INNER)
    rear_gap = WALL_INNER - (PCB_OY + PCB_H / 2.0)
    right_gap = WALL_INNER - (PCB_OX + PCB_W / 2.0)
    front_gap = (PCB_OY - PCB_H / 2.0) - (-WALL_INNER)
    assert left_gap >= 14.0 and rear_gap >= 14.0, f"DC弯头净空不足! left={left_gap}, rear={rear_gap}"
    min_post_dist = min(
        math.hypot((PCB_OX + sx * PCB_HOLE_DX / 2.0) - px, (PCB_OY + sy * PCB_HOLE_DY / 2.0) - py)
        for sx in (-1, 1) for sy in (-1, 1)
        for px in (-MAIN_POST_XY, MAIN_POST_XY) for py in (-MAIN_POST_XY, MAIN_POST_XY)
    )
    assert min_post_dist >= 8.0, f"PCB孔与主铜柱过近! dist={min_post_dist:.2f}mm"
    report.append(f"[OK] PCB v3.0B 净空: 左(DC_PWR)={left_gap:.1f}mm / 后(DC_MCU)={rear_gap:.1f}mm / 右(天线)={right_gap:.1f}mm / 前={front_gap:.1f}mm; 最近铜柱距={min_post_dist:.2f}mm")

    # 4. EC11 旋钮与云台底座不打架
    gimbal_box = rounded_rect_poly(GIMBAL_CENTER[0], GIMBAL_CENTER[1], P["gimbal_base_w"], P["gimbal_base_l"], 0)
    ec11_circle = Point(EC11_CAR[0], EC11_CAR[1]).buffer(14.0)
    assert not gimbal_box.intersects(ec11_circle), "EC11 旋钮孔与云台底座干涉!"
    report.append(f"[OK] 顶盖布局零干涉: EC11 旋钮孔 ↔ 云台底座净距 {gimbal_box.distance(ec11_circle):.1f} mm")

    # 5. CNC 刀具约束核对
    report.append(f"[OK] 3 轴 CNC 工艺约束: 最小铣刀 Ø{P['cnc_tool_d']:.1f}mm -> 榫槽宽 {T_PLATE + 2*P['slot_clearance']:.2f}mm, 内角 R>={R_CNC:.2f}mm, 无翻面侧孔")
    return report


def run_2d_hole_integrity_checks(parts: List[CNCPart]) -> List[str]:
    """自动化检查全部 9 件 CNC 零件：任何通孔/通槽之间不得交叉破壁，且不得破外轮廓边缘!"""
    msgs = []
    for part in parts:
        outer = Polygon(part.outline_pts)
        if part.outline_fillet > 0:
            r = part.outline_fillet
            outer = outer.buffer(-r, join_style=2).buffer(r, quad_segs=10)
        feats: List[Tuple[str, Polygon]] = []
        for idx, c in enumerate(part.thru_circles):
            feats.append((f"C{idx}({c.cx:.1f},{c.cy:.1f})", Point(c.cx, c.cy).buffer(c.r, quad_segs=20)))
        for idx, s in enumerate(part.thru_slots):
            feats.append((f"S{idx}({s.cx:.1f},{s.cy:.1f})", slot_poly(s, segs=12)))
        for idx, rc in enumerate(part.thru_rects):
            feats.append((f"R{idx}({rc.cx:.1f},{rc.cy:.1f})", rounded_rect_poly(rc.cx, rc.cy, rc.w, rc.h, rc.r, segs=8)))

        min_edge = 999.0
        min_pair = 999.0
        for name, poly in feats:
            assert outer.contains(poly), f"{part.code} 特征 {name} 突破外轮廓!"
            d_edge = outer.exterior.distance(poly)
            min_edge = min(min_edge, d_edge)
            assert d_edge >= 1.4, f"{part.code} 特征 {name} 距外边过近 ({d_edge:.2f}mm < 1.4mm)!"
        for i in range(len(feats)):
            for j in range(i + 1, len(feats)):
                d = feats[i][1].distance(feats[j][1])
                min_pair = min(min_pair, d)
                assert d >= 1.2, f"{part.code} 特征 {feats[i][0]} 与 {feats[j][0]} 交叉/壁厚过薄 ({d:.2f}mm)!"
        msgs.append(f"[OK] {part.code} 孔槽壁厚自检通过 (最小边距={min_edge:.2f}mm, 最小孔距={min_pair:.2f}mm)")
    return msgs


# ==============================================================================
# ★ 七、2.5D CNC DXF 导出器（带真圆弧 LWPOLYLINE / CIRCLE / 分层颜色）
# ==============================================================================

def setup_cnc_dxf_layers(doc: ezdxf.document.Drawing) -> None:
    layers = [
        ("01_OUTLINE_CUT", 7),        # 白：外形轮廓通切
        ("02_THRU_HOLES", 3),         # 绿：通孔 / 通槽
        ("03_POCKET_RECESS", 1),      # 红：盲槽 / 背面沉台
        ("04_DIM_ANNOTATIONS", 4),    # 青：标注与工艺说明
        ("05_REF_WIFI_KEEPOUT", 6),   # 紫：Wi-Fi 天线净空参考
    ]
    for name, color in layers:
        if name not in doc.layers:
            doc.layers.add(name, color=color)


def add_poly_to_dxf(msp, poly: Polygon, layer: str, ox: float = 0.0, oy: float = 0.0) -> None:
    geoms = poly.geoms if isinstance(poly, MultiPolygon) else [poly]
    for g in geoms:
        ext = [(x + ox, y + oy) for x, y in list(g.exterior.coords)[:-1]]
        if len(ext) >= 3:
            msp.add_lwpolyline(ext, close=True, dxfattribs={"layer": layer})
        for hole in g.interiors:
            pts = [(x + ox, y + oy) for x, y in list(hole.coords)[:-1]]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})


def add_slot_true_arc_dxf(msp, s: SlotFeat, ox: float = 0.0, oy: float = 0.0) -> None:
    """用带真圆弧 bulge=1.0 的闭合 LWPOLYLINE 绘制 CNC 跑道腰槽（CAM 识别最干净！）"""
    r = s.width / 2.0
    half_s = max(0.0, (s.length - s.width) / 2.0)
    if half_s < 1e-4:
        msp.add_circle((s.cx + ox, s.cy + oy), r, dxfattribs={"layer": s.layer})
        return
    ang = math.radians(s.angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)

    def xform(lx: float, ly: float) -> Tuple[float, float]:
        return (s.cx + ox + lx * ca - ly * sa, s.cy + oy + lx * sa + ly * ca)

    p1 = xform(-half_s, -r)
    p2 = xform(+half_s, -r)
    p3 = xform(+half_s, +r)
    p4 = xform(-half_s, +r)
    # bulge = 1.0 表示 180° CCW 半圆弧
    msp.add_lwpolyline(
        [(p1[0], p1[1], 0, 0, 0.0),
         (p2[0], p2[1], 0, 0, 1.0),
         (p3[0], p3[1], 0, 0, 0.0),
         (p4[0], p4[1], 0, 0, 1.0)],
        close=True,
        dxfattribs={"layer": s.layer},
    )


def add_rounded_rect_dxf(msp, rc: RectFeat, ox: float = 0.0, oy: float = 0.0) -> None:
    hw, hh = rc.w / 2.0, rc.h / 2.0
    r = max(0.0, min(rc.r, hw - 0.01, hh - 0.01))
    cx, cy = rc.cx + ox, rc.cy + oy
    if r < 1e-3:
        pts = [(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": rc.layer})
        return
    b = math.tan(math.pi / 8.0)  # 90° 圆弧 bulge
    pts = [
        (cx - hw + r, cy - hh, 0, 0, 0.0),
        (cx + hw - r, cy - hh, 0, 0, b),
        (cx + hw, cy - hh + r, 0, 0, 0.0),
        (cx + hw, cy + hh - r, 0, 0, b),
        (cx + hw - r, cy + hh, 0, 0, 0.0),
        (cx - hw + r, cy + hh, 0, 0, b),
        (cx - hw, cy + hh - r, 0, 0, 0.0),
        (cx - hw, cy - hh + r, 0, 0, b),
    ]
    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": rc.layer})


def draw_part_into_dxf(msp, part: CNCPart, ox: float = 0.0, oy: float = 0.0) -> Tuple[float, float, float, float]:
    outer = Polygon(part.outline_pts)
    if part.outline_fillet > 0:
        r = part.outline_fillet
        outer = outer.buffer(-r, join_style=2).buffer(r, quad_segs=10)
    add_poly_to_dxf(msp, outer, "01_OUTLINE_CUT", ox, oy)

    for c in part.thru_circles:
        msp.add_circle((c.cx + ox, c.cy + oy), c.r, dxfattribs={"layer": c.layer})
    for s in part.thru_slots:
        add_slot_true_arc_dxf(msp, s, ox, oy)
    for rc in part.thru_rects:
        add_rounded_rect_dxf(msp, rc, ox, oy)
    for p_poly, p_depth, p_note in part.pockets:
        add_poly_to_dxf(msp, p_poly, "03_POCKET_RECESS", ox, oy)

    minx, miny, maxx, maxy = outer.bounds
    # 标注文字 (放外框下方，不干扰刀路)
    label = f"{part.code} {part.name} | T={part.thickness:.1f}mm | {maxx-minx:.1f}x{maxy-miny:.1f}mm"
    msp.add_text(label, height=3.2, dxfattribs={"layer": "04_DIM_ANNOTATIONS"}).set_placement((minx + ox, miny + oy - 6.5))
    msp.add_text(f"MAT: {part.material}", height=2.5, dxfattribs={"layer": "04_DIM_ANNOTATIONS"}).set_placement((minx + ox, miny + oy - 11.0))

    # 如果是顶盖 CNC_03，额外标出 Wi-Fi 天线参考框
    if part.code == "CNC_03":
        wifi_pts = [
            (ANT_X_MIN_CAR + ox, ANT_Y_MIN_CAR + oy),
            (ANT_X_MAX_CAR + ox, ANT_Y_MIN_CAR + oy),
            (ANT_X_MAX_CAR + ox, ANT_Y_MAX_CAR + oy),
            (ANT_X_MIN_CAR + ox, ANT_Y_MAX_CAR + oy),
        ]
        msp.add_lwpolyline(wifi_pts, close=True, dxfattribs={"layer": "05_REF_WIFI_KEEPOUT"})
        msp.add_text("WIFI ANT", height=2.6, dxfattribs={"layer": "05_REF_WIFI_KEEPOUT"}).set_placement((ANT_X_MIN_CAR + ox + 1, ANT_Y_MIN_CAR + oy + 2))

    return (minx + ox, miny + oy, maxx + ox, maxy + oy)


def export_all_dxf(out_dir: Path, parts: List[CNCPart]) -> Tuple[List[Path], Path, Dict[str, Tuple[float, float]]]:
    parts_dxf_dir = out_dir / "parts_dxf"
    parts_dxf_dir.mkdir(parents=True, exist_ok=True)
    part_paths = []

    # 1. 独立零件 DXF
    for part in parts:
        doc = ezdxf.new("R2010")
        doc.units = enums.InsertUnits.Millimeters
        setup_cnc_dxf_layers(doc)
        draw_part_into_dxf(doc.modelspace(), part, 0.0, 0.0)
        p_path = parts_dxf_dir / f"{part.code}_{part.name}.dxf"
        doc.saveas(p_path)
        auditor = doc.audit()
        assert len(auditor.errors) == 0, f"{p_path.name} DXF audit errors: {auditor.errors}"
        part_paths.append(p_path)

    # 2. 2D 排料总图 DXF (3 行整齐排布)
    sheet_doc = ezdxf.new("R2010")
    sheet_doc.units = enums.InsertUnits.Millimeters
    setup_cnc_dxf_layers(sheet_doc)
    msp = sheet_doc.modelspace()

    # 排料坐标：(col, row) 精确布局，间距充足便于读图和分料
    layout_positions = {
        "CNC_01": (80.0,  260.0),
        "CNC_02": (235.0, 260.0),
        "CNC_03": (390.0, 260.0),
        "CNC_04": (65.0,  115.0),
        "CNC_05": (185.0, 115.0),
        "CNC_06": (305.0, 115.0),
        "CNC_07": (425.0, 115.0),
        "CNC_08": (100.0,  -5.0),
        "CNC_09": (180.0,  -5.0),
    }
    for part in parts:
        ox, oy = layout_positions[part.code]
        draw_part_into_dxf(msp, part, ox, oy)

    # 图纸总标题与图例
    msp.add_text(
        f"ESP32-S3 NEKO TANK v3.0B — 3-AXIS CNC MECHA CLEAR SHELL (TOOL <= D{P['cnc_tool_d']:.1f}mm, UNIT: mm)",
        height=5.5,
        dxfattribs={"layer": "04_DIM_ANNOTATIONS"},
    ).set_placement((15.0, 355.0))
    msp.add_text(
        "LAYERS: WHITE=OUTLINE CUT | GREEN=THRU HOLES/SLOTS | RED=POCKET RECESS (BACKSIDE) | CYAN=NOTES | MAGENTA=WIFI KEEPOUT",
        height=3.2,
        dxfattribs={"layer": "04_DIM_ANNOTATIONS"},
    ).set_placement((15.0, 345.0))

    sheet_path = out_dir / "ESP32猫娘战车v3_CNC加工2D排料总图.dxf"
    sheet_doc.saveas(sheet_path)
    auditor = sheet_doc.audit()
    assert len(auditor.errors) == 0, f"Sheet DXF audit errors: {auditor.errors}"
    return part_paths, sheet_path, layout_positions


def export_autocad_3d_assembly_dxf(
    out_dir: Path,
    part_world_meshes: List[Tuple[CNCPart, np.ndarray, np.ndarray]],
    hw_meshes: List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]],
) -> Path:
    """生成 AutoCAD 2026 分图层 3D 总装 DXF（支持开关 STEP0~STEP4 图层 & 3DORBIT 着色查看）"""
    doc = ezdxf.new("R2010")
    doc.units = enums.InsertUnits.Millimeters
    layer_colors = {
        "STEP0_CHASSIS_4WD": 8,
        "STEP1_POWER_PCA": 3,
        "STEP2_PCB_V3B": 2,
        "STEP3_CNC_BODY_FRAME": 4,
        "STEP3_CNC_CLEAR_ARMOR": 5,
        "STEP4_GIMBAL_HEAD": 6,
        "REF_WIFI_ANTENNA": 1,
    }
    for lname, lcol in layer_colors.items():
        if lname not in doc.layers:
            doc.layers.add(lname, color=lcol)
    msp = doc.modelspace()

    def add_mesh_3dfaces(v: np.ndarray, f: np.ndarray, layer: str) -> None:
        # AutoCAD 3DFACE 原生支持 VSCURRENT 概念着色，打开极快
        for tri in f:
            p0, p1, p2 = v[tri[0]], v[tri[1]], v[tri[2]]
            msp.add_3dface(
                [tuple(p0), tuple(p1), tuple(p2), tuple(p2)],
                dxfattribs={"layer": layer},
            )

    for layer, _, _, v, f in hw_meshes:
        add_mesh_3dfaces(v, f, layer)

    for part, v, f in part_world_meshes:
        if part.code in ("CNC_08", "CNC_09"):
            layer = "STEP4_GIMBAL_HEAD"
        elif part.code in ("CNC_01", "CNC_02"):
            layer = "STEP3_CNC_BODY_FRAME"
        else:
            layer = "STEP3_CNC_CLEAR_ARMOR"
        add_mesh_3dfaces(v, f, layer)

    out_path = out_dir / "ESP32猫娘战车v3_分图层总装_3D.dxf"
    doc.saveas(out_path)
    return out_path


# ==============================================================================
# ★ 八、2D 排料图 + 3D 机甲透明四视角预览 PNG + 离线 3D 交互 HTML 预览器
# ==============================================================================

def render_2d_cnc_preview(out_dir: Path, parts: List[CNCPart], layout_positions: Dict[str, Tuple[float, float]]) -> Path:
    fig, ax = plt.subplots(figsize=(16, 11), dpi=180)
    fig.patch.set_facecolor("#0f141d")
    ax.set_facecolor("#0f141d")

    for part in parts:
        ox, oy = layout_positions[part.code]
        outer = Polygon(part.outline_pts)
        if part.outline_fillet > 0:
            r = part.outline_fillet
            outer = outer.buffer(-r, join_style=2).buffer(r, quad_segs=10)
        xs, ys = outer.exterior.xy
        ax.plot([x + ox for x in xs], [y + oy for y in ys], color="#f8fafc", lw=1.4)
        ax.fill([x + ox for x in xs], [y + oy for y in ys], color="#1e293b", alpha=0.55)

        for c in part.thru_circles:
            ax.add_patch(MplCircle((c.cx + ox, c.cy + oy), c.r, fill=False, ec="#22c55e", lw=1.1))
        for s in part.thru_slots:
            sp = slot_poly(s)
            sx, sy = sp.exterior.xy
            ax.plot([x + ox for x in sx], [y + oy for y in sy], color="#22c55e", lw=1.1)
        for rc in part.thru_rects:
            rp = rounded_rect_poly(rc.cx, rc.cy, rc.w, rc.h, rc.r)
            rx, ry = rp.exterior.xy
            ax.plot([x + ox for x in rx], [y + oy for y in ry], color="#22c55e", lw=1.1)
        for p_poly, p_depth, _ in part.pockets:
            geoms = p_poly.geoms if isinstance(p_poly, MultiPolygon) else [p_poly]
            for g in geoms:
                px, py = g.exterior.xy
                ax.plot([x + ox for x in px], [y + oy for y in py], color="#f43f5e", lw=1.1, ls="--")
                for hole in g.interiors:
                    hx, hy = hole.xy
                    ax.plot([x + ox for x in hx], [y + oy for y in hy], color="#f43f5e", lw=1.0, ls="--")

        if part.code == "CNC_03":
            ax.plot(
                [ANT_X_MIN_CAR + ox, ANT_X_MAX_CAR + ox, ANT_X_MAX_CAR + ox, ANT_X_MIN_CAR + ox, ANT_X_MIN_CAR + ox],
                [ANT_Y_MIN_CAR + oy, ANT_Y_MIN_CAR + oy, ANT_Y_MAX_CAR + oy, ANT_Y_MAX_CAR + oy, ANT_Y_MIN_CAR + oy],
                color="#d946ef", lw=1.2, ls=":",
            )

        minx, miny, maxx, maxy = outer.bounds
        ax.text(minx + ox, miny + oy - 6.0, f"{part.code} ({maxx-minx:.0f}×{maxy-miny:.0f}×{part.thickness:.0f}mm)",
                color="#38bdf8", fontsize=8.5, fontweight="bold")
        ax.text(minx + ox, miny + oy - 13.0, part.name, color="#94a3b8", fontsize=7.5)

    ax.set_aspect("equal")
    ax.set_xlim(0, 485)
    ax.set_ylim(-70, 355)
    ax.grid(True, color="#1e293b", ls=":", lw=0.6)
    ax.set_xlabel("X (mm)", color="#cbd5e1")
    ax.set_ylabel("Y (mm)", color="#cbd5e1")
    ax.tick_params(colors="#94a3b8")
    ax.set_title(
        "ESP32-S3 Neko Tank v3.0B — 9-Part 3-Axis CNC 2.5D Cutting Sheet (White=Cut, Green=Thru, Red=Back Pocket, Magenta=WiFi)",
        color="#f1f5f9", fontsize=12, pad=12, fontweight="bold",
    )
    out_png = out_dir / "preview_2d_cnc_sheet_v3.png"
    fig.tight_layout()
    fig.savefig(out_png, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def render_3d_mecha_preview(
    out_dir: Path,
    part_world_meshes: List[Tuple[CNCPart, np.ndarray, np.ndarray]],
    hw_meshes: List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]],
) -> Path:
    fig = plt.figure(figsize=(16, 12), dpi=170)
    fig.patch.set_facecolor("#0b1018")

    views = [
        ("1. Front-Right 3/4 (Mecha Clear Shell)", 24, -55, False, 0.0),
        ("2. Rear-Left 3/4 (USB-C / V8 / Motor Terminals)", 26, 128, False, 0.0),
        ("3. Internal Hardware Only (L0+L1+L2+Head)", 28, -45, True, 0.0),
        ("4. Exploded Assembly View (All 9 CNC Parts)", 22, -48, False, 1.0),
    ]

    for idx, (title, elev, azim, hw_only, explode) in enumerate(views, 1):
        ax = fig.add_subplot(2, 2, idx, projection="3d")
        ax.set_facecolor("#0f172a")
        ax.xaxis.set_pane_color((0.08, 0.11, 0.18, 1.0))
        ax.yaxis.set_pane_color((0.08, 0.11, 0.18, 1.0))
        ax.zaxis.set_pane_color((0.06, 0.09, 0.15, 1.0))

        # 硬件实体
        for layer, label, rgba, v, f in hw_meshes:
            if layer == "REF_WIFI_ANTENNA":
                continue
            dz = 0.0
            if explode > 0:
                if layer == "STEP0_CHASSIS_4WD":
                    dz = -28.0
                elif layer == "STEP1_POWER_PCA":
                    dz = -6.0
                elif layer == "STEP2_PCB_V3B":
                    dz = +16.0
                elif layer == "STEP4_GIMBAL_HEAD":
                    dz = +52.0
            vv = v.copy()
            vv[:, 2] += dz
            tris = vv[f]
            coll = Poly3DCollection(tris, facecolors=[rgba], edgecolors="none")
            ax.add_collection3d(coll)

        # CNC 外壳零件
        if not hw_only:
            for part, v, f in part_world_meshes:
                vv = v.copy()
                if explode > 0:
                    if part.code == "CNC_01":
                        vv[:, 2] -= 14.0
                    elif part.code == "CNC_02":
                        vv[:, 2] += 10.0
                    elif part.code == "CNC_03":
                        vv[:, 2] += 36.0
                    elif part.code == "CNC_04":
                        vv[:, 1] -= 34.0
                        vv[:, 2] += 10.0
                    elif part.code == "CNC_05":
                        vv[:, 1] += 34.0
                        vv[:, 2] += 10.0
                    elif part.code == "CNC_06":
                        vv[:, 0] -= 34.0
                        vv[:, 2] += 10.0
                    elif part.code == "CNC_07":
                        vv[:, 0] += 34.0
                        vv[:, 2] += 10.0
                    elif part.code == "CNC_08":
                        vv[:, 1] -= 18.0
                        vv[:, 2] += 54.0
                    elif part.code == "CNC_09":
                        vv[:, 1] += 14.0
                        vv[:, 2] += 54.0
                tris = vv[f]
                r, g, b, a = part.color_rgba
                coll = Poly3DCollection(tris, facecolors=[(r, g, b, a)], edgecolors="none")
                ax.add_collection3d(coll)
                # 仅画清爽的真实外廓边线（无内部三角蜘蛛网！）
                outer_2d = Polygon(part.outline_pts)
                if part.outline_fillet > 0:
                    outer_2d = outer_2d.buffer(-part.outline_fillet, join_style=2).buffer(part.outline_fillet, quad_segs=8)
                ox_pts = np.array(outer_2d.exterior.coords)
                for z_side in (0.0, part.thickness):
                    ring_loc = np.column_stack([ox_pts[:, 0], ox_pts[:, 1], np.full(len(ox_pts), z_side)])
                    ring_w = transform_local_to_world(ring_loc, part.pose, part.pose_origin)
                    if explode > 0:
                        ring_w += (vv[0] - v[0])
                    ax.plot(ring_w[:, 0], ring_w[:, 1], ring_w[:, 2], color="#7dd3fc" if a < 0.8 else "#94a3b8", lw=0.85, alpha=0.85)

        span = 115 if explode > 0 else 95
        ax.set_xlim(-span, span)
        ax.set_ylim(-span, span)
        ax.set_zlim(-20 if explode > 0 else 0, 270 if explode > 0 else 225)
        ax.set_box_aspect((1, 1, 1.15))
        ax.view_init(elev=elev, azim=azim)
        ax.set_title(title, color="#f1f5f9", fontsize=11, pad=6, fontweight="bold")
        ax.set_xlabel("X (mm)", color="#94a3b8", fontsize=8)
        ax.set_ylabel("Y (+Rear / -Front)", color="#94a3b8", fontsize=8)
        ax.set_zlabel("Z (mm)", color="#94a3b8", fontsize=8)
        ax.tick_params(colors="#64748b", labelsize=7)

    out_png = out_dir / "preview_3d_mecha_tank_v3.png"
    fig.tight_layout()
    fig.savefig(out_png, dpi=170, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def export_offline_interactive_html(
    out_dir: Path,
    parts: List[CNCPart],
    part_world_meshes: List[Tuple[CNCPart, np.ndarray, np.ndarray]],
    hw_meshes: List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]],
    checks: List[str],
) -> Path:
    """导出纯离线单文件 HTML 3D 交互审查工具（零外网 CDN 依赖，直接浏览器拖转、爆炸、开关零件、查看尺寸表）"""
    # 为浏览器 2D Canvas 软件光栅化做轻量网格打包
    scene_objs = []
    explode_vecs = {
        "CNC_01": (0, 0, -16), "CNC_02": (0, 0, 10), "CNC_03": (0, 0, 38),
        "CNC_04": (0, -38, 10), "CNC_05": (0, 38, 10), "CNC_06": (-38, 0, 10), "CNC_07": (38, 0, 10),
        "CNC_08": (0, -18, 56), "CNC_09": (0, 14, 56),
    }
    hw_explode = {
        "STEP0_CHASSIS_4WD": (0, 0, -30),
        "STEP1_POWER_PCA": (0, 0, -6),
        "STEP2_PCB_V3B": (0, 0, 16),
        "STEP4_GIMBAL_HEAD": (0, 0, 52),
        "REF_WIFI_ANTENNA": (0, 0, 16),
    }

    for layer, label, rgba, v, f in hw_meshes:
        if layer == "REF_WIFI_ANTENNA":
            continue
        scene_objs.append({
            "id": label, "group": "HW", "layer": layer,
            "color": [int(rgba[0]*255), int(rgba[1]*255), int(rgba[2]*255), round(rgba[3], 2)],
            "explode": hw_explode.get(layer, (0, 0, 0)),
            "v": np.round(v, 1).tolist(),
            "f": f.tolist(),
        })
    for part, v, f in part_world_meshes:
        rgba = part.color_rgba
        scene_objs.append({
            "id": f"{part.code} {part.name}", "group": "CNC", "layer": part.code,
            "color": [int(rgba[0]*255), int(rgba[1]*255), int(rgba[2]*255), round(rgba[3], 2)],
            "explode": explode_vecs.get(part.code, (0, 0, 0)),
            "v": np.round(v, 1).tolist(),
            "f": f.tolist(),
        })

    bom_rows = []
    for part in parts:
        b = Polygon(part.outline_pts).bounds
        bom_rows.append({
            "code": part.code,
            "name": part.name,
            "size": f"{b[2]-b[0]:.1f} × {b[3]-b[1]:.1f} × {part.thickness:.1f} mm",
            "material": part.material,
            "notes": "；".join(part.notes),
        })

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>ESP32 猫娘战车 v3.0B — 3轴 CNC 机甲透明外壳 3D 交互审图器</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "Microsoft YaHei", system-ui, sans-serif; background: #0b1018; color: #e2e8f0; display: flex; height: 100vh; overflow: hidden; }}
  #canvas-wrap {{ flex: 1; position: relative; background: radial-gradient(circle at 50% 45%, #172033, #090d14); }}
  canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
  #hud {{ position: absolute; left: 16px; top: 14px; background: rgba(15,23,42,0.82); border: 1px solid #334155; border-radius: 10px; padding: 10px 14px; backdrop-filter: blur(6px); font-size: 13px; pointer-events: none; }}
  #hud h2 {{ margin: 0 0 4px 0; font-size: 15px; color: #38bdf8; }}
  #sidebar {{ width: 390px; background: #0f172a; border-left: 1px solid #1e293b; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 12px; }}
  .card h3 {{ margin: 0 0 8px 0; font-size: 14px; color: #7dd3fc; }}
  label {{ display: flex; align-items: center; justify-content: space-between; font-size: 13px; margin: 6px 0; }}
  input[type=range] {{ width: 190px; }}
  .btn-row {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  button {{ background: #2563eb; color: #fff; border: none; border-radius: 6px; padding: 6px 10px; cursor: pointer; font-size: 12px; }}
  button:hover {{ background: #1d4ed8; }}
  button.sec {{ background: #334155; }}
  button.sec:hover {{ background: #475569; }}
  .part-item {{ font-size: 12px; padding: 6px 8px; border-radius: 6px; background: #0f172a; margin-bottom: 6px; border: 1px solid #334155; }}
  .part-item b {{ color: #38bdf8; }}
  .ok {{ color: #4ade80; font-size: 12px; margin: 4px 0; }}
  .param-grid {{ display: grid; grid-template-columns: 1fr auto; gap: 4px 8px; font-size: 12px; }}
  .param-grid span:nth-child(even) {{ color: #fbbf24; font-family: Consolas, monospace; }}
</style>
</head>
<body>
<div id="canvas-wrap">
  <canvas id="cv"></canvas>
  <div id="hud">
    <h2>ESP32-S3 赛博四驱猫娘战车 v3.0B · 3轴 CNC 机甲透明外壳</h2>
    <div>左键拖动：360° 旋转 ｜ 滚轮：缩放 ｜ 右侧滑块：爆炸展开 & 透视开关</div>
  </div>
</div>
<div id="sidebar">
  <div class="card">
    <h3>🎮 视图控制</h3>
    <label><span>爆炸展开度</span><input id="explode" type="range" min="0" max="1" step="0.02" value="0" /></label>
    <label><span>透明亚克力不透明度</span><input id="alpha" type="range" min="0.1" max="1" step="0.05" value="0.45" /></label>
    <label><span>显示 CNC 外壳 (9 件)</span><input id="showCnc" type="checkbox" checked /></label>
    <label><span>显示内部硬件 (底盘/电池/PCB/云台)</span><input id="showHw" type="checkbox" checked /></label>
    <div class="btn-row" style="margin-top:8px;">
      <button onclick="setView(-0.85, 0.42)">前右 3/4</button>
      <button onclick="setView(2.2, 0.45)">后左 3/4</button>
      <button onclick="setView(0, 1.45)" class="sec">俯视透视</button>
      <button onclick="setView(-1.57, 0.15)" class="sec">左侧 USB</button>
      <button onclick="setView(1.57, 0.15)" class="sec">右侧 Wi-Fi</button>
    </div>
  </div>

  <div class="card">
    <h3>✅ 自动干涉与工艺校验</h3>
    {"".join(f'<div class="ok">{line}</div>' for line in checks)}
  </div>

  <div class="card">
    <h3>📏 当前估算参数（量准后改脚本顶部即重算）</h3>
    <div class="param-grid">
      <span>机身外廓 (CNC_01/03)</span><span>{BODY_W:.0f} × {BODY_L:.0f} mm</span>
      <span>底托板离地高度 (防蹭胎)</span><span>{Z_DECK1_BOT:.1f} mm (需 {EFFECTIVE_LIFT:.0f}mm 铜柱)</span>
      <span>L1 电池/PCA 净高</span><span>{P['layer1_clear_h']:.0f} mm (V8 估 {P['bat_v8_l']:.0f}×{P['bat_v8_w']:.1f}×{P['bat_v8_h']:.0f})</span>
      <span>L2 PCB 展示层净高</span><span>{P['layer2_clear_h']:.0f} mm (PCB 98×98 锁死)</span>
      <span>4WD 轮径 / 总轮距</span><span>Ø{P['wheel_diameter']:.0f} / {P['wheel_outer_span']:.0f} mm</span>
      <span>PCA9685 尺寸</span><span>{P['pca_l']:.1f} × {P['pca_w']:.1f} × {P['pca_h']:.0f} mm</span>
      <span>双舵机云台孔距</span><span>{P['gimbal_base_hole_dx']:.0f} × {P['gimbal_base_hole_dy']:.0f} mm (腰槽兼容)</span>
      <span>CNC 最小铣刀</span><span>Ø{P['cnc_tool_d']:.1f} mm (板厚 {T_PLATE:.1f}mm)</span>
    </div>
  </div>

  <div class="card">
    <h3>🧩 9 件 CNC 零件清单 (BOM)</h3>
    {"".join(f'<div class="part-item"><b>{r["code"]} {r["name"]}</b><br/>尺寸: {r["size"]} ｜ 材料: {r["material"]}<br/><span style="color:#94a3b8">{r["notes"]}</span></div>' for r in bom_rows)}
  </div>
</div>

<script>
const OBJS = {json.dumps(scene_objs, separators=(',', ':'))};
const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
let yaw = -0.82, pitch = 0.42, zoom = 2.65;
let dragging = false, lx = 0, ly = 0;

function resize() {{
  cv.width = cv.clientWidth * devicePixelRatio;
  cv.height = cv.clientHeight * devicePixelRatio;
  draw();
}}
window.addEventListener('resize', resize);

cv.addEventListener('mousedown', e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
window.addEventListener('mouseup', () => dragging = false);
window.addEventListener('mousemove', e => {{
  if (!dragging) return;
  yaw += (e.clientX - lx) * 0.008;
  pitch = Math.max(-1.45, Math.min(1.48, pitch + (e.clientY - ly) * 0.008));
  lx = e.clientX; ly = e.clientY;
  draw();
}});
cv.addEventListener('wheel', e => {{
  e.preventDefault();
  zoom = Math.max(0.8, Math.min(8.0, zoom * (e.deltaY > 0 ? 0.92 : 1.09)));
  draw();
}}, {{ passive: false }});

function setView(y, p) {{ yaw = y; pitch = p; draw(); }}
for (const id of ['explode','alpha','showCnc','showHw']) {{
  document.getElementById(id).addEventListener('input', draw);
}}

function draw() {{
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  const exp = parseFloat(document.getElementById('explode').value);
  const clearAlpha = parseFloat(document.getElementById('alpha').value);
  const showCnc = document.getElementById('showCnc').checked;
  const showHw = document.getElementById('showHw').checked;

  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const cx = W * 0.5, cy0 = H * 0.56;
  const scale = Math.min(W, H) * 0.00145 * zoom;
  const zCenter = 100.0;

  const tris = [];
  for (const obj of OBJS) {{
    if (obj.group === 'CNC' && !showCnc) continue;
    if (obj.group === 'HW' && !showHw) continue;
    const ex = obj.explode[0] * exp, ey = obj.explode[1] * exp, ez = obj.explode[2] * exp;
    const pts = obj.v.map(p => {{
      const x = p[0] + ex, y = p[1] + ey, z = p[2] + ez - zCenter;
      const x1 = x * cy - y * sy;
      const y1 = x * sy + y * cy;
      const y2 = y1 * cp - z * sp;
      const z2 = y1 * sp + z * cp;
      return [cx + x1 * scale, cy0 - z2 * scale, y2, x, y, z];
    }});
    const isClear = obj.group === 'CNC' && obj.color[3] < 0.8;
    const alpha = isClear ? clearAlpha : obj.color[3];
    for (const f of obj.f) {{
      const a = pts[f[0]], b = pts[f[1]], c = pts[f[2]];
      const depth = (a[2] + b[2] + c[2]) / 3;
      const ux = b[3]-a[3], uy = b[4]-a[4], uz = b[5]-a[5];
      const vx = c[3]-a[3], vy = c[4]-a[4], vz = c[5]-a[5];
      let nx = uy*vz - uz*vy, ny = uz*vx - ux*vz, nz = ux*vy - uy*vx;
      const nl = Math.hypot(nx, ny, nz) || 1;
      nx /= nl; ny /= nl; nz /= nl;
      const shade = 0.45 + 0.55 * Math.abs(nx*0.35 - ny*0.55 + nz*0.76);
      tris.push([depth, a[0], a[1], b[0], b[1], c[0], c[1],
        Math.min(255, (obj.color[0]*shade)|0),
        Math.min(255, (obj.color[1]*shade)|0),
        Math.min(255, (obj.color[2]*shade)|0),
        alpha, isClear]);
    }}
  }}
  tris.sort((p, q) => q[0] - p[0]);
  for (const t of tris) {{
    ctx.beginPath();
    ctx.moveTo(t[1], t[2]);
    ctx.lineTo(t[3], t[4]);
    ctx.lineTo(t[5], t[6]);
    ctx.closePath();
    ctx.fillStyle = `rgba(${{t[7]}},${{t[8]}},${{t[9]}},${{t[10]}})`;
    ctx.fill();
    if (t[11]) {{
      ctx.strokeStyle = `rgba(180,225,255,${{Math.min(0.10, t[10]*0.2)}})`;
      ctx.lineWidth = 0.25;
      ctx.stroke();
    }}
  }}
}}
resize();
</script>
</body>
</html>
"""
    out_html = out_dir / "ESP32猫娘战车v3_3D交互审图与爆炸预览.html"
    out_html.write_text(html, encoding="utf-8")
    return out_html


# ==============================================================================
# ★ 九、主入口
# ==============================================================================

def main() -> None:
    out_dir = Path(__file__).resolve().parent
    parts_stl_dir = out_dir / "parts_stl"
    parts_stl_dir.mkdir(parents=True, exist_ok=True)

    print("=== 1. 运行自动干涉与 3 轴 CNC 工艺检查 ===")
    checks = run_clearance_checks()
    for line in checks:
        print(" ", line)

    print("=== 2. 生成 9 个 CNC 零件 & 运行 2D 孔槽最小壁厚严格自检 ===")
    parts = create_cnc_parts()
    hole_checks = run_2d_hole_integrity_checks(parts)
    for line in hole_checks:
        print(" ", line)
    checks.extend(hole_checks)
    part_world_meshes: List[Tuple[CNCPart, np.ndarray, np.ndarray]] = []
    all_stl_meshes: List[Tuple[np.ndarray, np.ndarray]] = []

    for part in parts:
        v_loc, f_loc = build_part_3d_local_mesh(part)
        stl_path = parts_stl_dir / f"{part.code}_{part.name}.stl"
        tris = write_binary_stl(stl_path, [(v_loc, f_loc)], f"{part.code} {part.name}")
        v_w = transform_local_to_world(v_loc, part.pose, part.pose_origin)
        part_world_meshes.append((part, v_w, f_loc))
        all_stl_meshes.append((v_w, f_loc))
        print(f"  {part.code}_{part.name}: {tris} tris -> {stl_path.name}")

    print("=== 3. 构建内部硬件参考模型 & 导出整车完整 STL ===")
    hw_meshes = build_hardware_reference_meshes()
    full_stl_meshes = [(v, f) for layer, _, _, v, f in hw_meshes if layer != "REF_WIFI_ANTENNA"] + all_stl_meshes
    full_stl_path = out_dir / "ESP32猫娘战车v3_完整装配_3D.stl"
    total_tris = write_binary_stl(full_stl_path, full_stl_meshes, "ESP32 Neko Tank v3.0B Full Assembly")
    print(f"  Full assembly STL: {total_tris} tris -> {full_stl_path.name}")

    print("=== 4. 导出 2.5D CNC 排料总图、9 个独立 DXF 与 AutoCAD 3D 总装 DXF ===")
    part_dxfs, sheet_dxf, layout_positions = export_all_dxf(out_dir, parts)
    asm_3d_dxf = export_autocad_3d_assembly_dxf(out_dir, part_world_meshes, hw_meshes)
    print(f"  2D CNC Sheet DXF: {sheet_dxf.name} (audit 0 errors)")
    print(f"  3D AutoCAD DXF  : {asm_3d_dxf.name}")

    print("=== 5. 渲染 2D/3D 高清核验图 & 离线 3D 交互网页 ===")
    png_2d = render_2d_cnc_preview(out_dir, parts, layout_positions)
    png_3d = render_3d_mecha_preview(out_dir, part_world_meshes, hw_meshes)
    html_3d = export_offline_interactive_html(out_dir, parts, part_world_meshes, hw_meshes, checks)
    print(f"  2D Preview : {png_2d.name}")
    print(f"  3D Preview : {png_3d.name}")
    print(f"  3D HTML    : {html_3d.name}")
    print("=== ALL DONE! ===")


if __name__ == "__main__":
    main()
