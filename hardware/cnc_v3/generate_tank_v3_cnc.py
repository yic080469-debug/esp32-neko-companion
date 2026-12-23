"""
ESP32-S3 赛博四驱小猫娘战车 (PCB v3.0B) — 机甲透明展示风 3 轴 CNC 平板拼装 & 3D 打印图纸生成器 (v3.1)
========================================================================================================
v3.1 重大物理结构修正（严格对照 136 / 137 / 138 实拍走线）：
  1. 【下层 PCB 紧贴 4WD 底盘】：因为 4 路 8 根电机线从底盘顶板正中央小孔穿出且较短(6~8cm)，
     且 PCB v3.0B (98×98mm) 比底盘大一圈，故改为：
       - L0: 4WD 双层金属底盘 (顶面约齐平轮顶)
       - L1 (紧贴底盘仅垫 6mm 防蹭胎 + 3mm CNC_01 转接底托板 + 6mm 矮铜柱): 放置 PCB v3.0B (98×98mm)！
         CNC_01 正中央开 34×38mm 穿线大窗，8 根电机短线穿上来走 ~5cm 直接进后缘 8 孔绿端子，零拉扯零改线！
       - L2 (上方夹层 CNC_02 动力甲板): 放置 18650 V8 电池盒 + PCA9685 + 3020 喇叭 + 15~20cm 麦克风理线扎带孔；
         短一分二双 DC 弯头线与 PCA 10 根线直接向下 4~5cm 插进下层 PCB，换电池/拨开关/充电掀顶盖即达！
       - L3 (透明顶盖 CNC_03): 装成品双 MG90S 云台 + 麦克风前左收音孔 + 右前 EC11 伸指操作口；
       - L4 (猫耳头壳 CNC_08/09): 1.54" ST7789 屏幕 + 预留 ESP32-S3-CAM 镜头孔。
  2. 全部 9 件支持 Ø3.0mm 平底立铣刀 3 轴 2.5D 单面加工（零翻面），同步输出水密 STL 兼容 3D 打印。
  3. 顶部 `USER_MEASURED` 集中存放待实测尺寸，量准后改数字重跑 5 秒全量刷新并自动做干涉+壁厚校验。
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
from matplotlib.patches import Circle as MplCircle
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np
import shapely
from shapely.affinity import rotate as shp_rotate, translate as shp_translate
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import unary_union


# ==============================================================================
# ★ 一、待你后续用尺子实测微调的尺寸集中配置区（单位：mm）
# ==============================================================================
USER_MEASURED = {
    # 1. 4WD 双层金属底盘 [待实测]
    #    说明：按 136/137 实拍，底盘自带上下两层板，上层平顶板(约90x93或58x93)与车轮顶端几乎齐平
    "chassis_top_w": 70.0,          # 底盘上层金属顶板宽度 (左右 X)
    "chassis_top_l": 93.0,          # 底盘上层金属顶板长度 (前后 Y)
    "chassis_top_z": 42.0,          # 底盘上层顶板顶面离地高度 (约等于车轮直径)
    "chassis_mount_dx": 42.0,       # 底盘顶板可用螺丝/扎带孔左右距 (CNC_01 配腰槽+扎带孔双兼容)
    "chassis_mount_dy": 70.0,       # 底盘顶板可用螺丝/扎带孔前后距
    "wheel_diameter": 43.0,         # 4 个宽胎外径
    "wheel_width": 22.0,            # 单轮宽度
    "wheel_outer_span": 110.0,      # 左右轮最外侧总跨距
    "deck1_wheel_gap": 6.0,         # CNC_01 底托板相对底盘顶板垫高量 (6mm 矮铜柱/垫块 -> 绝对不蹭胎且电机线够长!)

    # 2. 18650 Battery Shield V8 双节电池扩展板 (装在 L2 上层动力甲板!) [待实测]
    "bat_v8_l": 99.0,               # 长度 (横向沿 X)
    "bat_v8_w": 44.5,               # 宽度 (沿 Y)
    "bat_v8_h": 24.0,               # 装两节 18650 后总高
    "bat_v8_hole_dx": 91.0,         # 四角安装孔左右距 (CNC_02 配腰槽微调)
    "bat_v8_hole_dy": 37.5,         # 四角安装孔前后距

    # 3. PCA9685 16路 PWM 驱动板 (装在 L2 上层动力甲板!) [待实测]
    "pca_l": 62.5,
    "pca_w": 25.4,
    "pca_h": 15.0,
    "pca_hole_dx": 56.0,
    "pca_hole_dy": 19.0,

    # 4. 3020 带腔体迷你喇叭 (装在 L2 上层右前，远离左前麦克风!) [待实测]
    "spk_l": 30.0,
    "spk_w": 20.0,
    "spk_h": 9.5,

    # 5. 成品黑色 2-DOF 双 MG90S 云台支架 [待实测]
    "gimbal_base_w": 30.0,
    "gimbal_base_l": 30.0,
    "gimbal_base_hole_dx": 22.0,    # 顶板配腰槽兼容 18~26mm
    "gimbal_base_hole_dy": 22.0,
    "gimbal_total_h": 58.0,
    "gimbal_top_hole_dx": 22.0,
    "gimbal_top_hole_dy": 22.0,

    # 6. 层高与 CNC 加工工艺参数 [按厂里板材与铣刀改]
    "pcb_standoff_h": 6.0,          # CNC_01 底托板 -> PCB v3.0B 的 M3 绝缘铜柱高度 (6mm 给底部8根电机线留走线缝)
    "layer1_clear_h": 30.0,         # L1 下层 PCB 主控舱净高 (6mm铜柱 + 1.6mmPCB + 22.4mm 顶空，藏 S3/TB6612/杜邦头)
    "layer2_clear_h": 28.0,         # L2 上层动力舱净高 (装 24mm V8 电池盒 + 4mm 顶部余量)
    "plate_t": 3.0,                 # 机身 CNC 平板厚度 (3.0mm 亚克力 / POM / 铝)
    "head_front_t": 4.0,            # 猫耳头壳前框厚度 (4.0mm，含两级沉台)
    "head_back_t": 3.0,             # 猫耳头壳后盖厚度
    "cnc_tool_d": 3.0,              # 3 轴 CNC 最小平底立铣刀直径
    "slot_clearance": 0.20,         # 榫槽单边装配间隙
}


# ==============================================================================
# ★ 二、已锁死硬件坐标（来自 build_easyeda_v3.py 与金逸晨 1.54" 工程图）
# ==============================================================================
MIL_TO_MM = 0.0254

PCB_W = 98.0
PCB_H = 98.0
PCB_T = 1.6
PCB_M3_MARGIN = 5.0
PCB_HOLE_DX = PCB_W - 2 * PCB_M3_MARGIN  # 88.0 mm
PCB_HOLE_DY = PCB_H - 2 * PCB_M3_MARGIN  # 88.0 mm

# 主板在内腔中微偏移 (+5, -5)mm -> 左侧留 16mm 给 J_DC_PWR 弯头 & 麦克风长线，后侧留 16mm 给 J_DC_MCU & 8 路电机线!
PCB_OX = +5.0
PCB_OY = -5.0

def pcb_mil_to_car(x_mil: float, y_mil: float) -> Tuple[float, float]:
    return (x_mil * MIL_TO_MM - PCB_W / 2.0 + PCB_OX,
            y_mil * MIL_TO_MM - PCB_H / 2.0 + PCB_OY)

EC11_CAR = pcb_mil_to_car(3120, 480)        # (+35.25, -41.81) 右前角高耸旋钮
SW1_CAR = pcb_mil_to_car(1220, 360)         # (-13.01, -44.86)
SW2_CAR = pcb_mil_to_car(1940, 360)         # (+5.28,  -44.86)
USB_C_CAR_Y = pcb_mil_to_car(0, 1800)[1]    # (-8.28) 左侧双 USB-C 中心 Y
MOTOR_TERM_CAR = pcb_mil_to_car(2720, 3600) # (+25.09, +37.44) 后侧 8 孔绿端子中心
ANT_X_MIN_CAR, ANT_Y_MIN_CAR = pcb_mil_to_car(3020, 1350)
ANT_X_MAX_CAR, ANT_Y_MAX_CAR = pcb_mil_to_car(3838, 2250)

# 金逸晨 1.54" ST7789 240×240 官方尺寸
LCD_PCB_W = 32.00
LCD_PCB_H = 43.70
LCD_HOLE_DX = 26.95
LCD_HOLE_DY = 38.65
LCD_BL_W = 31.52
LCD_BL_H = 31.87
LCD_AA_W = 27.72
LCD_AA_H = 27.72
LCD_AA_DY = -0.80
LCD_BL_DY = -1.425
LCD_HDR_W = 18.20

LED_RING_OD = 32.20
LED_RING_ID = 17.60
CAM_LENS_D = 10.50

# 机甲外廓与骨架参数
P = USER_MEASURED
T_PLATE = P["plate_t"]
R_CNC = P["cnc_tool_d"] / 2.0 + 0.15

BODY_W = 136.0
BODY_L = 136.0
BODY_CHAMFER = 12.0
WALL_CENTER = 61.5
WALL_INNER = WALL_CENTER - T_PLATE / 2.0    # 60.0 mm (内腔 120×120)
MAIN_POST_XY = 55.0                         # 四角主锁紧 M3 铜柱 (±55, ±55)
SIDE_PANEL_W = 98.0
TAB_W = 18.0
TAB_POS = (-28.0, +28.0)

# ★ Z 轴层高（下层 PCB 紧贴底盘 + 上层 V8 电池 & PCA9685！）
Z_WHEEL_CENTER = P["wheel_diameter"] / 2.0               # 21.5 mm
Z_CHASSIS_TOP = P["chassis_top_z"]                       # 42.0 mm (底盘自带上顶板顶面)
Z_DECK1_BOT = max(Z_CHASSIS_TOP + P["deck1_wheel_gap"], P["wheel_diameter"] + 4.0)  # 48.0 mm (高于轮顶 5mm 零蹭胎!)
EFFECTIVE_PAD_H = Z_DECK1_BOT - Z_CHASSIS_TOP            # 6.0 mm (底盘上顶板与 CNC_01 间仅垫 6mm!)
Z_DECK1_TOP = Z_DECK1_BOT + T_PLATE                      # 51.0 mm (CNC_01 顶面)

# L1: 下层 PCB 主控舱
Z_PCB_BOT = Z_DECK1_TOP + P["pcb_standoff_h"]            # 57.0 mm (PCB 底面，距底盘顶面仅 15mm -> 短电机线轻松够到!)
Z_PCB_TOP = Z_PCB_BOT + PCB_T                            # 58.6 mm (PCB 顶面)
Z_MID_BOT = Z_DECK1_TOP + P["layer1_clear_h"]            # 81.0 mm (CNC_02 底面)
Z_MID_TOP = Z_MID_BOT + T_PLATE                          # 84.0 mm (CNC_02 顶面 = L2 动力甲板)

# L2: 上层动力与扩展舱 (V8 电池 + PCA9685 + 喇叭)
Z_DECK3_BOT = Z_MID_TOP + P["layer2_clear_h"]            # 112.0 mm (CNC_03 透明顶盖底面)
Z_DECK3_TOP = Z_DECK3_BOT + T_PLATE                      # 115.0 mm (CNC_03 顶面)

SIDE_CLEAR_H = Z_DECK3_BOT - Z_DECK1_TOP                 # 61.0 mm
SIDE_TOTAL_H = SIDE_CLEAR_H + 2 * T_PLATE                # 67.0 mm

# L2 上层动力甲板 (CNC_02) 各模块水平排布 (全部避开右前 EC11 旋钮!)
BAT_POS = (0.0, +24.0)                                   # V8 电池盒居中偏后: X∈[-49.5, +49.5], Y∈[+1.75, +46.25]
PCA_POS = (-15.0, -24.0)                                 # PCA9685 放前左偏中: X∈[-46.25, +16.25], Y∈[-36.7, -11.3]
SPK_POS = (+37.0, -13.0)                                 # 3020 喇叭放右中偏前: X∈[+22, +52], Y∈[-23, -3] (避开 EC11 & 远离左前麦!)

# L3/L4 头部云台与猫耳头壳
GIMBAL_CENTER = (0.0, -6.0)
Z_GIMBAL_TOP = Z_DECK3_TOP + P["gimbal_total_h"]         # 173.0 mm
HEAD_W = 50.0
HEAD_H = 88.0
HEAD_CENTER_Z = Z_GIMBAL_TOP + 8.0                       # 181.0 mm
HEAD_Y_BACK = GIMBAL_CENTER[1] - 12.0


# ==============================================================================
# ★ 三、几何基元构造工具
# ==============================================================================

@dataclass
class CircleFeat:
    cx: float
    cy: float
    r: float
    layer: str = "02_THRU_HOLES"


@dataclass
class SlotFeat:
    cx: float
    cy: float
    length: float
    width: float
    angle_deg: float = 0.0
    layer: str = "02_THRU_HOLES"


@dataclass
class RectFeat:
    cx: float
    cy: float
    w: float
    h: float
    r: float = 0.0
    layer: str = "02_THRU_HOLES"


@dataclass
class CNCPart:
    code: str
    name: str
    material: str
    thickness: float
    outline_pts: List[Tuple[float, float]]
    outline_fillet: float
    thru_circles: List[CircleFeat]
    thru_slots: List[SlotFeat]
    thru_rects: List[RectFeat]
    pockets: List[Tuple[Polygon, float, str]]
    notes: List[str]
    color_rgba: Tuple[float, float, float, float]
    pose: str = "XY"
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
        return Polygon([(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)])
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
    base = shapely.LineString([Point(-straight / 2.0, 0.0), Point(+straight / 2.0, 0.0)]).buffer(r, quad_segs=segs)
    if abs(s.angle_deg) > 1e-4:
        base = shp_rotate(base, s.angle_deg, origin=(0, 0))
    return shp_translate(base, s.cx, s.cy)


def side_panel_with_tabs_pts(w: float, h_clear: float, t: float, tab_w: float, tab_xs: Sequence[float]) -> List[Tuple[float, float]]:
    hw = w / 2.0
    hy = h_clear / 2.0
    ht = tab_w / 2.0
    xs_sorted = sorted(tab_xs)
    pts: List[Tuple[float, float]] = [(-hw, -hy)]
    for tx in xs_sorted:
        pts.extend([(tx - ht, -hy), (tx - ht, -hy - t), (tx + ht, -hy - t), (tx + ht, -hy)])
    pts.extend([(hw, -hy), (hw, hy)])
    for tx in reversed(xs_sorted):
        pts.extend([(tx + ht, hy), (tx + ht, hy + t), (tx - ht, hy + t), (tx - ht, hy)])
    pts.append((-hw, hy))
    return pts


def neko_head_outline_pts(w: float, h: float) -> List[Tuple[float, float]]:
    hw = w / 2.0
    y_bot = -h / 2.0 + 4.0
    y_shoulder = h / 2.0 - 18.0
    y_ear_tip = h / 2.0
    y_valley = y_shoulder + 2.0
    c = 6.0
    return [
        (-hw + c, y_bot), (hw - c, y_bot), (hw, y_bot + c), (hw, y_shoulder),
        (hw - 4.0, y_ear_tip), (hw - 12.0, y_ear_tip), (hw - 17.5, y_valley),
        (-hw + 17.5, y_valley), (-hw + 12.0, y_ear_tip), (-hw + 4.0, y_ear_tip),
        (-hw, y_shoulder), (-hw, y_bot + c),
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
    res = outer.difference(unary_union(holes)) if holes else outer
    if isinstance(res, MultiPolygon):
        res = max(res.geoms, key=lambda g: g.area)
    return res


def polygon_to_mesh_prism(poly: Polygon, z0: float, z1: float) -> Tuple[np.ndarray, np.ndarray]:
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
        if g.area < 1e-6 or not poly.contains(g.representative_point()):
            continue
        coords = list(g.exterior.coords)[:3]
        if len(coords) < 3:
            continue
        (x0, y0), (x1, y1), (x2, y2) = coords[0][:2], coords[1][:2], coords[2][:2]
        if (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0) < 0:
            coords = [coords[0], coords[2], coords[1]]
        t0, t1, t2 = (add_v(c[0], c[1], z1) for c in coords)
        faces.append((t0, t1, t2))
        b0, b1, b2 = (add_v(c[0], c[1], z0) for c in coords)
        faces.append((b0, b2, b1))

    rings = [(list(poly.exterior.coords), True)] + [(list(r.coords), False) for r in poly.interiors]
    for ring, is_ext in rings:
        area2 = sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1))
        if (is_ext and area2 < 0) or (not is_ext and area2 > 0):
            ring = list(reversed(ring))
        for i in range(len(ring) - 1):
            ax, ay = ring[i][:2]
            bx, by = ring[i + 1][:2]
            if math.hypot(bx - ax, by - ay) < 1e-5:
                continue
            v_b0, v_b1 = add_v(ax, ay, z0), add_v(bx, by, z0)
            v_t1, v_t0 = add_v(bx, by, z1), add_v(ax, ay, z1)
            faces.append((v_b0, v_b1, v_t1))
            faces.append((v_b0, v_t1, v_t0))

    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int32)


def build_part_3d_local_mesh(part: CNCPart) -> Tuple[np.ndarray, np.ndarray]:
    base_2d = build_part_2d_solid(part)
    if not part.pockets:
        return polygon_to_mesh_prism(base_2d, 0.0, part.thickness)
    depths = sorted({0.0, part.thickness} | {min(part.thickness - 0.2, max(0.2, d)) for _, d, _ in part.pockets})
    all_v, all_f, v_offset = [], [], 0
    for i in range(len(depths) - 1):
        za, zb = depths[i], depths[i + 1]
        z_mid = (za + zb) / 2.0
        layer_poly = base_2d
        for p_poly, p_depth, _ in part.pockets:
            if z_mid < p_depth:
                layer_poly = layer_poly.difference(p_poly)
        if layer_poly.is_empty:
            continue
        for g in (layer_poly.geoms if isinstance(layer_poly, MultiPolygon) else [layer_poly]):
            if g.area < 1e-4:
                continue
            v, f = polygon_to_mesh_prism(g, za, zb)
            all_v.append(v)
            all_f.append(f + v_offset)
            v_offset += len(v)
    return np.vstack(all_v), np.vstack(all_f)


def transform_local_to_world(verts: np.ndarray, pose: str, origin: Tuple[float, float, float]) -> np.ndarray:
    ox, oy, oz = origin
    x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
    if pose == "XY":
        return np.column_stack([x + ox, y + oy, z + oz])
    if pose == "FRONT_XZ":
        return np.column_stack([x + ox, oy - z, y + oz])
    if pose == "REAR_XZ":
        return np.column_stack([-x + ox, oy + z, y + oz])
    if pose == "LEFT_YZ":
        return np.column_stack([ox - z, x + oy, y + oz])
    if pose == "RIGHT_YZ":
        return np.column_stack([ox + z, -x + oy, y + oz])
    if pose == "HEAD_FRONT_XZ":
        return np.column_stack([x + ox, oy - z, y + oz])
    if pose == "HEAD_BACK_XZ":
        return np.column_stack([x + ox, oy + z, y + oz])
    raise ValueError(pose)


def write_colored_glb(
    path: Path,
    named_meshes: Sequence[Tuple[str, Tuple[float, float, float, float], np.ndarray, np.ndarray]],
) -> int:
    """纯标准库导出 glTF 2.0 二进制 .glb（带独立可点击零件节点 + PBR 真实颜色 + 亚克力半透明材质）"""
    bin_chunks: List[bytes] = []
    buffer_views: List[dict] = []
    accessors: List[dict] = []
    materials: List[dict] = []
    meshes_gltf: List[dict] = []
    nodes: List[dict] = []

    def append_bytes(data: bytes) -> Tuple[int, int]:
        offset = sum(len(c) for c in bin_chunks)
        pad = (4 - (len(data) % 4)) % 4
        bin_chunks.append(data + (b"\x00" * pad))
        return offset, len(data)

    for idx, (name, rgba, verts, faces) in enumerate(named_meshes):
        # glTF 标准 Y-up，而我们 CAD 是 Z-up -> 映射 (x, y, z) -> (x, z, -y) 单位转米(或保持mm并缩放0.001)
        # 保持 mm 坐标数值与 STL 一致，但旋转至 Y-up 方便默认视角端正朝前
        v_yup = np.column_stack([verts[:, 0], verts[:, 2], -verts[:, 1]]).astype(np.float32)
        f_u32 = faces.astype(np.uint32).reshape(-1)

        # 计算逐面平滑法线（按顶点累计归一化）
        p0, p1, p2 = v_yup[faces[:, 0]], v_yup[faces[:, 1]], v_yup[faces[:, 2]]
        fn = np.cross(p1 - p0, p2 - p0)
        v_norm = np.zeros_like(v_yup)
        np.add.at(v_norm, faces[:, 0], fn)
        np.add.at(v_norm, faces[:, 1], fn)
        np.add.at(v_norm, faces[:, 2], fn)
        nl = np.linalg.norm(v_norm, axis=1, keepdims=True)
        v_norm = (v_norm / np.where(nl < 1e-9, 1.0, nl)).astype(np.float32)

        v_off, v_len = append_bytes(v_yup.tobytes())
        bv_pos = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": v_off, "byteLength": v_len, "target": 34962})
        acc_pos = len(accessors)
        accessors.append({
            "bufferView": bv_pos, "componentType": 5126, "count": len(v_yup), "type": "VEC3",
            "min": v_yup.min(axis=0).tolist(), "max": v_yup.max(axis=0).tolist(),
        })

        n_off, n_len = append_bytes(v_norm.tobytes())
        bv_norm = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": n_off, "byteLength": n_len, "target": 34962})
        acc_norm = len(accessors)
        accessors.append({"bufferView": bv_norm, "componentType": 5126, "count": len(v_norm), "type": "VEC3"})

        i_off, i_len = append_bytes(f_u32.tobytes())
        bv_idx = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": i_off, "byteLength": i_len, "target": 34963})
        acc_idx = len(accessors)
        accessors.append({"bufferView": bv_idx, "componentType": 5125, "count": len(f_u32), "type": "SCALAR"})

        r, g, b, a = rgba
        mat: dict = {
            "name": f"Mat_{name}",
            "pbrMetallicRoughness": {
                "baseColorFactor": [float(r), float(g), float(b), float(a)],
                "metallicFactor": 0.12 if a > 0.8 else 0.05,
                "roughnessFactor": 0.45 if a > 0.8 else 0.18,
            },
            "doubleSided": True,
        }
        if a < 0.95:
            mat["alphaMode"] = "BLEND"
        mat_idx = len(materials)
        materials.append(mat)

        mesh_idx = len(meshes_gltf)
        meshes_gltf.append({
            "name": name,
            "primitives": [{
                "attributes": {"POSITION": acc_pos, "NORMAL": acc_norm},
                "indices": acc_idx,
                "material": mat_idx,
            }],
        })
        nodes.append({"name": name, "mesh": mesh_idx})

    bin_blob = b"".join(bin_chunks)
    gltf = {
        "asset": {"version": "2.0", "generator": "ESP32 Neko Tank v3.1 Parametric CNC"},
        "scene": 0,
        "scenes": [{"name": "Neko_Tank_v3.1", "nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes_gltf,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_blob)}],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_pad = (4 - (len(json_bytes) % 4)) % 4
    json_bytes += b" " * json_pad

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    with path.open("wb") as fp:
        fp.write(struct.pack("<III", 0x46546C67, 2, total_len))
        fp.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        fp.write(json_bytes)
        fp.write(struct.pack("<II", len(bin_blob), 0x004E4942))
        fp.write(bin_blob)
    return len(nodes)


def write_binary_stl(path: Path, meshes: Sequence[Tuple[np.ndarray, np.ndarray]], header_text: str = "ESP32 Neko Tank v3.1 CNC") -> int:
    total_tris = sum(len(f) for _, f in meshes)
    header = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b"\x00")
    with path.open("wb") as fp:
        fp.write(header)
        fp.write(struct.pack("<I", total_tris))
        for v, f in meshes:
            p0, p1, p2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
            n = np.cross(p1 - p0, p2 - p0)
            norms = np.linalg.norm(n, axis=1, keepdims=True)
            n = n / np.where(norms < 1e-12, 1.0, norms)
            buf = np.zeros(len(f), dtype=[
                ("n", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3), ("attr", "<u2")
            ])
            buf["n"], buf["v0"], buf["v1"], buf["v2"] = n, p0, p1, p2
            fp.write(buf.tobytes())
    return total_tris


def make_box_mesh(cx: float, cy: float, cz: float, sx: float, sy: float, sz: float) -> Tuple[np.ndarray, np.ndarray]:
    return polygon_to_mesh_prism(rounded_rect_poly(cx, cy, sx, sy, 0.0), cz - sz / 2.0, cz + sz / 2.0)


def make_cyl_mesh(cx: float, cy: float, z0: float, z1: float, r: float, segs: int = 20) -> Tuple[np.ndarray, np.ndarray]:
    return polygon_to_mesh_prism(Point(cx, cy).buffer(r, quad_segs=segs // 4 + 2), z0, z1)


def make_wheel_mesh(cx: float, cy: float, cz: float, r: float, width: float, segs: int = 24) -> Tuple[np.ndarray, np.ndarray]:
    v_z, f = make_cyl_mesh(0.0, 0.0, -width / 2.0, +width / 2.0, r, segs=segs)
    return np.column_stack([v_z[:, 2] + cx, v_z[:, 0] + cy, v_z[:, 1] + cz]), f


# ==============================================================================
# ★ 四、定义全部 9 件 3 轴 CNC 机甲透明外壳零件（v3.1 下层PCB + 上层电池正确架构）
# ==============================================================================

def create_cnc_parts() -> List[CNCPart]:
    parts: List[CNCPart] = []
    tab_slot_w = T_PLATE + 2 * P["slot_clearance"]     # 3.4 mm
    tab_slot_l = TAB_W + 2 * P["slot_clearance"]       # 18.4 mm
    main_posts = [
        (-MAIN_POST_XY, -MAIN_POST_XY), (+MAIN_POST_XY, -MAIN_POST_XY),
        (-MAIN_POST_XY, +MAIN_POST_XY), (+MAIN_POST_XY, +MAIN_POST_XY),
    ]
    side_tab_slots = []
    for tx in TAB_POS:
        side_tab_slots.append(SlotFeat(tx, -WALL_CENTER, tab_slot_l, tab_slot_w, 0.0))
        side_tab_slots.append(SlotFeat(tx, +WALL_CENTER, tab_slot_l, tab_slot_w, 0.0))
        side_tab_slots.append(SlotFeat(-WALL_CENTER, tx, tab_slot_l, tab_slot_w, 90.0))
        side_tab_slots.append(SlotFeat(+WALL_CENTER, tx, tab_slot_l, tab_slot_w, 90.0))

    # ------------------------------------------------------------------
    # CNC_01: 底盘→PCB 转接托板 (136×136×3.0mm, 3mm 6061 铝 / 黑 POM)
    # ★ 解决“PCB v3.0B 比底盘大一圈”+“8 根电机短线从正中央直穿上来”！
    # ------------------------------------------------------------------
    c01_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # 中圈：精准对齐 PCB v3.0B (98×98, 偏移 +5, -5) 四角 M3 孔，拧 6mm 矮铜柱托起主板!
    for sx in (-1, 1):
        for sy in (-1, 1):
            c01_circles.append(CircleFeat(
                PCB_OX + sx * PCB_HOLE_DX / 2.0,
                PCB_OY + sy * PCB_HOLE_DY / 2.0,
                1.65,
            ))

    c01_slots = list(side_tab_slots)
    # 内圈：4 组底盘连接通用腰槽 (螺丝/扎带双兼容，把 CNC_01 牢牢锁在 4WD 底盘上顶板上)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c01_slots.append(SlotFeat(
                sx * P["chassis_mount_dx"] / 2.0,
                sy * (P["chassis_mount_dy"] / 2.0),
                length=14.0, width=3.4, angle_deg=90.0,
            ))
    # 左侧 15~20cm 麦克风长线束带理线槽 (2 个并排扎带口，位于主板左边 16mm 走廊)
    c01_slots.append(SlotFeat(-52.0, -14.0, length=10.0, width=3.2, angle_deg=90.0))
    c01_slots.append(SlotFeat(-52.0, +10.0, length=10.0, width=3.2, angle_deg=90.0))
    # 后侧电机线从 PCB 底下绕上绿端子的辅助过线槽
    c01_slots.append(SlotFeat(+16.0, +48.5, length=46.0, width=7.0, angle_deg=0.0))

    c01_rects = [
        # ★ 正中央 34×38mm 大圆角穿线窗：精准对准 4WD 底盘中央小孔，8 根电机线畅通直穿上来!
        RectFeat(0.0, 0.0, 34.0, 38.0, r=6.0),
    ]

    parts.append(CNCPart(
        code="CNC_01",
        name="Chassis_To_PCB_Deck",
        material="3mm 黑 POM / 6061 铝 (贴底盘垫 6mm)",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(BODY_W, BODY_L, BODY_CHAMFER),
        outline_fillet=0.0,
        thru_circles=c01_circles,
        thru_slots=c01_slots,
        thru_rects=c01_rects,
        pockets=[],
        notes=[
            "136x136x3mm 转接托板：内圈锁 4WD 底盘，中圈 6mm 矮铜柱托住大一圈的 PCB v3.0B",
            "正中央 34x38mm 大窗直通底盘中央出线孔，8根电机短线走 ~5cm 直接进后缘绿端子",
            "左侧留 16mm 走线廊 + 双扎带孔收纳 15~20cm 麦克风长线",
        ],
        color_rgba=(0.24, 0.28, 0.35, 0.96),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_DECK1_BOT),
    ))

    # ------------------------------------------------------------------
    # CNC_02: L2 上层动力甲板 (119×119×3.0mm, 3mm 透明亚克力 / 黑 POM)
    # ★ 放 V8 18650 电池盒 + PCA9685 + 3020 喇叭 + EC11 大让位圆孔！
    # ------------------------------------------------------------------
    c02_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # 右前角 Ø29mm 大圆孔：让下层 PCB 的高耸 EC11 旋钮直接向上探出穿过 CNC_02！
    c02_circles.append(CircleFeat(EC11_CAR[0], EC11_CAR[1], 14.5))
    # PCA9685 四角 M3 固定孔 (位于前左偏中)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c02_circles.append(CircleFeat(
                PCA_POS[0] + sx * P["pca_hole_dx"] / 2.0,
                PCA_POS[1] + sy * P["pca_hole_dy"] / 2.0,
                1.60,
            ))
    # 3020 喇叭固定/绑带孔 (右中偏前，位于 V8 前、EC11 后)
    c02_circles.append(CircleFeat(SPK_POS[0] - 13.0, SPK_POS[1], 1.65))
    c02_circles.append(CircleFeat(SPK_POS[0] + 13.0, SPK_POS[1], 1.65))

    c02_slots = []
    # V8 电池盒四角安装腰槽 (位于中后部，兼容孔距误差 ±4mm)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c02_slots.append(SlotFeat(
                BAT_POS[0] + sx * P["bat_v8_hole_dx"] / 2.0,
                BAT_POS[1] + sy * P["bat_v8_hole_dy"] / 2.0,
                length=9.0, width=3.4, angle_deg=0.0,
            ))
    # 后侧大穿线槽：短一分二双 DC 弯头线向下直插 PCB 的 J_DC_MCU & 8 孔绿端子散热
    c02_slots.append(SlotFeat(0.0, +52.5, length=56.0, width=7.5, angle_deg=0.0))
    # 左侧穿线与麦克风 15~20cm 线向上通往顶盖的穿线槽 (Y∈[-38, -4]，避开 V8 左下腰槽 Y=5.2!)
    c02_slots.append(SlotFeat(-53.0, -21.0, length=34.0, width=6.5, angle_deg=90.0))
    # 右后侧穿线槽：PCA9685 10 根线向下直插 PCB 右上 J_TB_IN / J_I2C_PCA (Y∈[+13, +35]，避开 V8 上下腰槽!)
    c02_slots.append(SlotFeat(+53.0, +24.0, length=22.0, width=6.0, angle_deg=90.0))
    # 前中穿线槽：8 根屏幕硅胶线 + 舵机线从下层 PCB 向上直穿至顶盖云台!
    c02_slots.append(SlotFeat(-8.0, -47.0, length=40.0, width=8.0, angle_deg=0.0))
    # 3020 喇叭底部辅助出音槽
    c02_slots.append(SlotFeat(SPK_POS[0], SPK_POS[1], length=18.0, width=8.0, angle_deg=0.0))

    parts.append(CNCPart(
        code="CNC_02",
        name="Upper_Power_PCA_Deck",
        material="3mm 透明亚克力 / 黑 POM",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(119.0, 119.0, 0.0),
        outline_fillet=3.0,
        thru_circles=c02_circles,
        thru_slots=c02_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            "119x119x3mm L2上层动力甲板：承载 18650 V8 电池盒 + PCA9685 + 3020 喇叭",
            "右前 Ø29mm 大圆孔让下层高耸 EC11 旋钮直接向上探出；四周穿线槽直通下层 PCB",
            "电池放上层后拆顶盖即可秒换电池/拨开关，重心正压四驱轮中心不翘头",
        ],
        color_rgba=(0.38, 0.70, 0.92, 0.45),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_MID_BOT),
    ))

    # ------------------------------------------------------------------
    # CNC_03: 机甲透明顶盖云台板 (136×136×3.0mm, 3mm 透明亚克力)
    # ------------------------------------------------------------------
    c03_circles = [CircleFeat(x, y, 1.65) for x, y in main_posts]
    # 右前角 Ø30mm 伸指操作口（手指直接伸入拧动/按压探出 L2 的 EC11 旋钮!）
    c03_circles.append(CircleFeat(EC11_CAR[0], EC11_CAR[1], 15.0))
    # 云台中央穿线大孔 (8根屏幕硅胶线 + 2根舵机线 + 预留摄像头线)
    c03_circles.append(CircleFeat(GIMBAL_CENTER[0], GIMBAL_CENTER[1], 7.0))
    # 前左 INMP441 麦克风收音孔 + 两侧 M3/扎带固定孔 (离右中 3020 喇叭跨对角线 84mm 防回声!)
    c03_circles.append(CircleFeat(-40.0, -40.0, 2.5))
    c03_circles.append(CircleFeat(-40.0, -33.0, 1.65))
    c03_circles.append(CircleFeat(-40.0, -47.0, 1.65))

    c03_slots = list(side_tab_slots)
    # 成品双 MG90S 云台底座 4 孔腰槽 (兼容 18~26mm 不同孔距支架)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c03_slots.append(SlotFeat(
                GIMBAL_CENTER[0] + sx * P["gimbal_base_hole_dx"] / 2.0,
                GIMBAL_CENTER[1] + sy * P["gimbal_base_hole_dy"] / 2.0,
                length=8.0, width=3.3, angle_deg=0.0,
            ))
    # 后部 V8 电池上方散热与观察格栅
    for y_vent in (24.0, 32.0, 40.0):
        c03_slots.append(SlotFeat(-18.0, y_vent, length=32.0, width=3.8, angle_deg=0.0))
        c03_slots.append(SlotFeat(+20.0, y_vent, length=32.0, width=3.8, angle_deg=0.0))
    # 右侧喇叭上方出音散热槽 (对应 SPK_POS = (+37, -13))
    c03_slots.append(SlotFeat(+37.0, -13.0, length=24.0, width=4.0, angle_deg=0.0))
    c03_slots.append(SlotFeat(+37.0, -6.0, length=24.0, width=4.0, angle_deg=0.0))

    parts.append(CNCPart(
        code="CNC_03",
        name="Top_Gimbal_Deck_Clear",
        material="3mm 透明亚克力 (俯视透视 + Wi-Fi 透波)",
        thickness=T_PLATE,
        outline_pts=chamfered_rect_pts(BODY_W, BODY_L, BODY_CHAMFER),
        outline_fillet=0.0,
        thru_circles=c03_circles,
        thru_slots=c03_slots,
        thru_rects=[],
        pockets=[],
        notes=[
            "136x136x3mm 透明顶盖：拧4颗螺丝即可掀盖换 18650 电池",
            "中央双舵机云台4孔腰槽 + 前左 INMP441 收音孔 + 右前 Ø30mm EC11 操作口",
        ],
        color_rgba=(0.75, 0.92, 1.0, 0.34),
        pose="XY",
        pose_origin=(0.0, 0.0, Z_DECK3_BOT),
    ))

    # 侧板局部坐标：X∈[-49, +49]，Y=0 对应 z_side_mid = (51 + 112) / 2 = 81.5mm
    # 即：局部 Y < 0 对应下层 L1 (PCB v3.0B)，局部 Y > 0 对应上层 L2 (V8 电池 + PCA9685)！
    z_side_mid = (Z_DECK1_TOP + Z_DECK3_BOT) / 2.0  # 81.5 mm
    side_pts = side_panel_with_tabs_pts(SIDE_PANEL_W, SIDE_CLEAR_H, T_PLATE, TAB_W, TAB_POS)

    # ------------------------------------------------------------------
    # CNC_04: 前面板灯环装甲 (98×67×3.0mm, 3mm 磨砂亚克力!)
    # ------------------------------------------------------------------
    led_cy = +2.0  # 居中偏上正胸口 (世界 Z=83.5mm)
    led_pocket_ring = Point(0.0, led_cy).buffer(LED_RING_OD / 2.0 + 0.4, quad_segs=32).difference(
        Point(0.0, led_cy).buffer(LED_RING_ID / 2.0 - 0.3, quad_segs=24)
    )
    c04_circles = [CircleFeat(0.0, led_cy, 7.0)]
    c04_slots = []
    # 左右对称赛博格栅 (下层透视 PCB 前缘按键，上层散热与出音)
    for dy in (-21.0, -15.0):
        c04_slots.append(SlotFeat(-32.0, dy, length=20.0, width=3.4, angle_deg=0.0))
        c04_slots.append(SlotFeat(+32.0, dy, length=20.0, width=3.4, angle_deg=0.0))
    c04_slots.append(SlotFeat(-32.0, +16.0, length=20.0, width=4.0, angle_deg=-22.0))
    c04_slots.append(SlotFeat(+32.0, +16.0, length=20.0, width=4.0, angle_deg=+22.0))

    parts.append(CNCPart(
        code="CNC_04",
        name="Front_LED_Armor_Frosted",
        material="3mm 磨砂亚克力 (灯环匀光胸甲)",
        thickness=T_PLATE,
        outline_pts=side_pts,
        outline_fillet=0.0,
        thru_circles=c04_circles,
        thru_slots=c04_slots,
        thru_rects=[],
        pockets=[(led_pocket_ring, 1.5, "9珠WS2812B灯环背面沉槽 深1.5mm")],
        notes=[
            "车头胸甲：背面铣 Ø33/17mm 深1.5mm 环形盲槽嵌 9珠 WS2812B 灯环",
            "中央 Ø14mm 孔让第9珠直出，磨砂亚克力匀光柔化炫目灯珠",
        ],
        color_rgba=(0.90, 0.96, 1.0, 0.48),
        pose="FRONT_XZ",
        pose_origin=(0.0, -WALL_INNER, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_05: 后背动力与绿端子检修板 (98×67×3.0mm, 3mm 透明亚克力)
    # ★ v3.1 同步对调上下窗：下层=电机8孔绿端子 & 主控DC口，上层=V8电池开关与充电口！
    # ------------------------------------------------------------------
    c05_rects = [
        # 下层 (L1 PCB): 8孔绿色电机端子 & J_DC_MCU 检修窗 (世界 Z=60..74 -> 局部 y=-21.5..-7.5)
        RectFeat(0.0, -15.0, 62.0, 14.0, r=3.0),
        # 上层 (L2 V8 电池): 开关 / 充电 / 散热大检修窗 (世界 Z=89..107 -> 局部 y=+7.5..+25.5)
        RectFeat(0.0, +15.0, 70.0, 18.0, r=3.0),
    ]
    c05_slots = [
        SlotFeat(-39.0, -15.0, length=14.0, width=4.0, angle_deg=90.0),
        SlotFeat(+39.0, -15.0, length=14.0, width=4.0, angle_deg=90.0),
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
            "车尾后背板：下层窗直对 PCB 8 孔绿端子与主控 DC 口，方便螺丝刀拧线",
            "上层大窗直对 L2 V8 电池盒开关与充电口，免拆壳随手开关机",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.34),
        pose="REAR_XZ",
        pose_origin=(0.0, +WALL_INNER, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_06: 左侧 USB-C 调试装甲板 (98×67×3.0mm, 3mm 透明亚克力)
    # ★ v3.1 下移 USB-C 调试窗至下层 L1，精准对齐 ESP32-S3 双 Type-C!
    # ------------------------------------------------------------------
    usb_local_x = USB_C_CAR_Y
    usb_local_y = (Z_PCB_TOP + 11.5) - z_side_mid  # (58.6+11.5)-81.5 = -11.4mm (下层 L1!)
    c06_slots = [
        # 下层 (L1): 精准对齐 ESP32-S3 双 Type-C 30×12mm 调试窗
        SlotFeat(usb_local_x, usb_local_y, length=30.0, width=12.0, angle_deg=0.0),
        # 下层左后: J_DC_PWR 弯头插头散热/观察窗
        SlotFeat(+28.0, -12.0, length=22.0, width=10.0, angle_deg=0.0),
        # 上层左后 (L2 V8 侧边): 拨动开关 / USB-A 短分线 / 充电口长窗 (对应 BAT_POS Y=+24)
        SlotFeat(+22.0, +16.0, length=38.0, width=15.0, angle_deg=0.0),
        # 上层左前 (L2 PCA9685 侧): 散热与排线检修槽
        SlotFeat(-22.0, +16.0, length=28.0, width=10.0, angle_deg=0.0),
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
            f"左侧装甲：下层精准对齐 L1 ESP32-S3 双 Type-C (Y={usb_local_x:.1f}mm) 开 30x12 调试窗",
            "上层开窗直达 L2 V8 电池盒侧边短一分二 USB-DC 口与充电口",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.34),
        pose="LEFT_YZ",
        pose_origin=(-WALL_INNER, 0.0, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_07: 右侧 Wi-Fi 透波全景展示板 (98×67×3.0mm, 严禁金属!)
    # ------------------------------------------------------------------
    # RIGHT_YZ: 局部 +x -> 世界 -Y (前)，局部 -x -> 世界 +Y (后)
    c07_slots = [
        # 上层右前: 3020 喇叭出音格栅槽 (对应 SPK_POS Y=-13 -> 局部 x=+13, y=+12)
        SlotFeat(+14.0, +16.0, length=28.0, width=5.0, angle_deg=0.0),
        SlotFeat(+14.0, +8.0, length=28.0, width=5.0, angle_deg=0.0),
        # 上层右后: V8 电池侧边散热/辅助拔插窗
        SlotFeat(-24.0, +14.0, length=32.0, width=14.0, angle_deg=0.0),
        # 下层: 全景透视 ESP32-S3 天线、红板 TB6612 与右侧 EC11 旋钮 + 散热槽
        SlotFeat(-20.0, -14.0, length=26.0, width=8.0, angle_deg=0.0),
        SlotFeat(+22.0, -14.0, length=26.0, width=8.0, angle_deg=0.0),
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
            "右侧展示板：紧贴下层 ESP32-S3 Wi-Fi 天线，必须用非金属亚克力/POM!",
            "上层前部为 3020 喇叭侧向出音槽，下层全景秀出红板 TB6612 与 EC11",
        ],
        color_rgba=(0.70, 0.88, 1.0, 0.34),
        pose="RIGHT_YZ",
        pose_origin=(+WALL_INNER, 0.0, z_side_mid),
    ))

    # ------------------------------------------------------------------
    # CNC_08 & CNC_09: 猫耳机甲头壳前框 & 后盖 (50×88×4/3mm)
    # ------------------------------------------------------------------
    lcd_cy = -7.5
    head_pts = neko_head_outline_pts(HEAD_W, HEAD_H)
    c08_circles = [CircleFeat(0.0, +20.5, CAM_LENS_D / 2.0)]
    for sx in (-1, 1):
        for sy in (-1, 1):
            c08_circles.append(CircleFeat(sx * LCD_HOLE_DX / 2.0, lcd_cy + sy * LCD_HOLE_DY / 2.0, 1.60))
    c08_rects = [RectFeat(0.0, lcd_cy + LCD_AA_DY, LCD_AA_W + 0.68, LCD_AA_H + 0.68, r=R_CNC)]

    pcb_pocket = rounded_rect_poly(0.0, lcd_cy, LCD_PCB_W + 0.6, LCD_PCB_H + 0.6, r=0.5)
    for sx in (-1, 1):
        for sy in (-1, 1):
            pcb_pocket = pcb_pocket.union(Point(sx * (LCD_PCB_W / 2.0 + 0.1), lcd_cy + sy * (LCD_PCB_H / 2.0 + 0.1)).buffer(1.65, quad_segs=12))
    glass_pocket = rounded_rect_poly(0.0, lcd_cy + LCD_BL_DY, LCD_BL_W + 0.6, LCD_BL_H + 0.6, r=R_CNC)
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
            "50x84x4mm 猫耳前框：严丝合缝嵌金逸晨 1.54\" ST7789 + 预留 Ø10.5 摄像头孔",
        ],
        color_rgba=(0.18, 0.21, 0.27, 0.96),
        pose="HEAD_FRONT_XZ",
        pose_origin=(GIMBAL_CENTER[0], HEAD_Y_BACK - 2.0, HEAD_CENTER_Z),
    ))

    c09_circles = [
        CircleFeat(sx * LCD_HOLE_DX / 2.0, lcd_cy + sy * LCD_HOLE_DY / 2.0, 1.65)
        for sx in (-1, 1) for sy in (-1, 1)
    ]
    c09_slots = [SlotFeat(0.0, lcd_cy - 25.0, length=16.0, width=6.0, angle_deg=0.0)]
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
            "50x84x3mm 猫耳后盖：4颗M3对穿锁屏 + 4腰槽对接成品双舵机云台顶板",
        ],
        color_rgba=(0.68, 0.85, 0.98, 0.48),
        pose="HEAD_BACK_XZ",
        pose_origin=(GIMBAL_CENTER[0], HEAD_Y_BACK, HEAD_CENTER_Z),
    ))

    return parts


# ==============================================================================
# ★ 五、硬件占坑模型（v3.1：L0双层底盘 → L1 PCB → L2 电池+PCA → L4 头部）
# ==============================================================================

def build_hardware_reference_meshes() -> List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]]:
    items = []

    # STEP0: 4WD 双层金属底盘 (下板+4轮+自带上顶板+6mm垫高铜柱)
    v, f = make_box_mesh(0.0, 0.0, 17.5, 58.0, P["chassis_top_l"], 2.0)
    items.append(("STEP0_CHASSIS_4WD", "4WD_Bottom_Steel", (0.68, 0.72, 0.76, 0.95), v, f))
    v, f = make_box_mesh(0.0, 0.0, Z_CHASSIS_TOP - 1.0, P["chassis_top_w"], P["chassis_top_l"], 2.0)
    items.append(("STEP0_CHASSIS_4WD", "4WD_Top_Deck_Taped", (0.78, 0.80, 0.82, 0.95), v, f))
    wx_off = P["wheel_outer_span"] / 2.0 - P["wheel_width"] / 2.0
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_wheel_mesh(sx * wx_off, sy * 26.0, Z_WHEEL_CENTER, P["wheel_diameter"] / 2.0, P["wheel_width"])
            items.append(("STEP0_CHASSIS_4WD", f"Wheel_{sx}_{sy}", (0.14, 0.14, 0.16, 0.98), v, f))
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_cyl_mesh(sx * P["chassis_mount_dx"] / 2.0, sy * P["chassis_mount_dy"] / 2.0,
                                 Z_CHASSIS_TOP, Z_DECK1_BOT, 3.0)
            items.append(("STEP0_CHASSIS_4WD", "Chassis_Spacer_6mm", (0.85, 0.68, 0.25, 1.0), v, f))

    # STEP1: L1 下层主控舱 (PCB v3.0B 98×98 + 6mm 矮铜柱 + ESP32-S3 + TB6612 + 8孔绿端子 + EC11 + 9珠灯环)
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_cyl_mesh(PCB_OX + sx * PCB_HOLE_DX / 2.0, PCB_OY + sy * PCB_HOLE_DY / 2.0,
                                 Z_DECK1_TOP, Z_PCB_BOT, 2.8)
            items.append(("STEP1_PCB_V3B", "PCB_Standoff_6mm", (0.85, 0.68, 0.25, 1.0), v, f))
    v, f = make_box_mesh(PCB_OX, PCB_OY, (Z_PCB_BOT + Z_PCB_TOP) / 2.0, PCB_W, PCB_H, PCB_T)
    items.append(("STEP1_PCB_V3B", "PCB_v3.0B_98x98", (0.10, 0.50, 0.22, 0.98), v, f))
    s3_cx, s3_cy = pcb_mil_to_car(1900, 1800)
    v, f = make_box_mesh(s3_cx, s3_cy, Z_PCB_TOP + 9.0, 56.0, 28.0, 18.0)
    items.append(("STEP1_PCB_V3B", "ESP32_S3_N16R8", (0.12, 0.12, 0.15, 0.98), v, f))
    tb_cx, tb_cy = pcb_mil_to_car(2980, 2960)
    v, f = make_box_mesh(tb_cx, tb_cy, Z_PCB_TOP + 8.0, 20.5, 20.5, 16.0)
    items.append(("STEP1_PCB_V3B", "TB6612FNG_Red", (0.84, 0.18, 0.18, 0.98), v, f))
    v, f = make_box_mesh(MOTOR_TERM_CAR[0], MOTOR_TERM_CAR[1], Z_PCB_TOP + 6.5, 41.0, 8.0, 13.0)
    items.append(("STEP1_PCB_V3B", "Motor_Terminals_8P", (0.35, 0.72, 0.28, 0.98), v, f))
    # EC11 高耸旋钮 (从 L1 向上穿过 CNC_02 圆孔探出!)
    v, f = make_cyl_mesh(EC11_CAR[0], EC11_CAR[1], Z_PCB_TOP, Z_PCB_TOP + 16.0, 12.5)
    items.append(("STEP1_PCB_V3B", "EC11_Base", (0.12, 0.45, 0.78, 0.98), v, f))
    v, f = make_cyl_mesh(EC11_CAR[0], EC11_CAR[1], Z_PCB_TOP + 16.0, Z_PCB_TOP + 35.0, 8.5)
    items.append(("STEP1_PCB_V3B", "EC11_Knob", (0.15, 0.62, 0.98, 0.98), v, f))
    # 9 珠 WS2812B 圆形灯环
    led_2d = Point(0, 0).buffer(LED_RING_OD / 2.0, quad_segs=24).difference(Point(0, 0).buffer(LED_RING_ID / 2.0, quad_segs=18))
    lv, lf = polygon_to_mesh_prism(led_2d, 0.0, 3.0)
    lv_w = transform_local_to_world(lv, "FRONT_XZ", (0.0, -WALL_INNER + 1.5, (Z_DECK1_TOP + Z_DECK3_BOT) / 2.0 + 2.0))
    items.append(("STEP1_PCB_V3B", "WS2812B_9LED_Ring", (1.0, 0.35, 0.78, 0.95), lv_w, lf))
    # Wi-Fi 天线净空参考
    v, f = make_box_mesh((ANT_X_MIN_CAR + ANT_X_MAX_CAR) / 2.0, (ANT_Y_MIN_CAR + ANT_Y_MAX_CAR) / 2.0,
                         Z_PCB_TOP + 10.0, ANT_X_MAX_CAR - ANT_X_MIN_CAR, ANT_Y_MAX_CAR - ANT_Y_MIN_CAR, 20.0)
    items.append(("REF_WIFI_ANTENNA", "WiFi_Antenna_Keepout", (0.85, 0.20, 0.90, 0.25), v, f))

    # STEP2: L2 上层动力舱 (V8 18650 电池盒 + PCA9685 + 3020 喇叭 + 四角外框主铜柱)
    v, f = make_box_mesh(BAT_POS[0], BAT_POS[1], Z_MID_TOP + P["bat_v8_h"] / 2.0,
                         P["bat_v8_l"], P["bat_v8_w"], P["bat_v8_h"])
    items.append(("STEP2_POWER_PCA", "Battery_V8_18650", (0.20, 0.68, 0.44, 0.96), v, f))
    v, f = make_box_mesh(PCA_POS[0], PCA_POS[1], Z_MID_TOP + P["pca_h"] / 2.0,
                         P["pca_l"], P["pca_w"], P["pca_h"])
    items.append(("STEP2_POWER_PCA", "PCA9685_Board", (0.12, 0.35, 0.78, 0.96), v, f))
    v, f = make_box_mesh(SPK_POS[0], SPK_POS[1], Z_MID_TOP + P["spk_h"] / 2.0,
                         P["spk_l"], P["spk_w"], P["spk_h"])
    items.append(("STEP2_POWER_PCA", "Speaker_3020", (0.18, 0.18, 0.22, 0.98), v, f))
    for sx in (-1, 1):
        for sy in (-1, 1):
            v, f = make_cyl_mesh(sx * MAIN_POST_XY, sy * MAIN_POST_XY, Z_DECK1_TOP, Z_DECK3_BOT, 3.0)
            items.append(("STEP2_POWER_PCA", "Main_Standoff_M3", (0.85, 0.68, 0.25, 1.0), v, f))

    # STEP4: 头部双舵机云台 + ST7789 屏幕
    v, f = make_box_mesh(GIMBAL_CENTER[0], GIMBAL_CENTER[1], Z_DECK3_TOP + P["gimbal_total_h"] / 2.0,
                         P["gimbal_base_w"], P["gimbal_base_l"], P["gimbal_total_h"])
    items.append(("STEP4_GIMBAL_HEAD", "Dual_MG90S_Gimbal", (0.15, 0.16, 0.18, 0.92), v, f))
    v, f = make_box_mesh(GIMBAL_CENTER[0], HEAD_Y_BACK - 1.0, HEAD_CENTER_Z - 7.5, LCD_PCB_W, 2.6, LCD_PCB_H)
    items.append(("STEP4_GIMBAL_HEAD", "ST7789_1.54_LCD", (0.10, 0.35, 0.85, 0.98), v, f))

    return items


# ==============================================================================
# ★ 六、自动几何干涉、电机短线可达性 & CNC 最小壁厚校验
# ==============================================================================

def run_clearance_checks() -> List[str]:
    report = []
    # 1. 车轮不蹭底托板 + 电机线长度验算
    wheel_gap = Z_DECK1_BOT - P["wheel_diameter"]
    assert wheel_gap >= 3.0, f"底托板蹭胎! gap={wheel_gap:.1f}mm"
    # 8 根电机线从底盘顶面中央 (0,0,Z_CHASSIS_TOP) -> 经中央孔 -> 绕到绿端子中心
    motor_wire_dist = math.hypot(math.hypot(MOTOR_TERM_CAR[0], MOTOR_TERM_CAR[1]), (Z_PCB_TOP + 6.0) - Z_CHASSIS_TOP)
    assert motor_wire_dist <= 60.0, f"电机线过长够不到! dist={motor_wire_dist:.1f}mm"
    report.append(f"[OK] 下层 PCB 贴底盘: 离车轮顶 +{wheel_gap:.1f}mm 零蹭胎; 底盘中央孔→绿端子直线仅 {motor_wire_dist:.1f}mm (实拍短线轻松够到!)")

    # 2. L1 下层 PCB 净空检查
    left_gap = (PCB_OX - PCB_W / 2.0) - (-WALL_INNER)
    rear_gap = WALL_INNER - (PCB_OY + PCB_H / 2.0)
    right_gap = WALL_INNER - (PCB_OX + PCB_W / 2.0)
    front_gap = (PCB_OY - PCB_H / 2.0) - (-WALL_INNER)
    pcb_headroom = Z_MID_BOT - Z_PCB_TOP
    assert left_gap >= 14.0 and rear_gap >= 14.0 and pcb_headroom >= 20.0
    min_post_dist = min(
        math.hypot((PCB_OX + sx * PCB_HOLE_DX / 2.0) - px, (PCB_OY + sy * PCB_HOLE_DY / 2.0) - py)
        for sx in (-1, 1) for sy in (-1, 1)
        for px in (-MAIN_POST_XY, MAIN_POST_XY) for py in (-MAIN_POST_XY, MAIN_POST_XY)
    )
    assert min_post_dist >= 8.0
    report.append(f"[OK] L1 主控层零干涉: 左(DC/麦线)={left_gap:.0f}mm / 后(DC/电机)={rear_gap:.0f}mm / 顶空={pcb_headroom:.1f}mm; 最近铜柱={min_post_dist:.2f}mm")

    # 3. L2 上层动力舱 (V8 + PCA9685 + 喇叭 + EC11 圆孔) 零碰撞检查
    bat_box = rounded_rect_poly(BAT_POS[0], BAT_POS[1], P["bat_v8_l"], P["bat_v8_w"], 0)
    pca_box = rounded_rect_poly(PCA_POS[0], PCA_POS[1], P["pca_l"], P["pca_w"], 0)
    spk_box = rounded_rect_poly(SPK_POS[0], SPK_POS[1], P["spk_l"], P["spk_w"], 0)
    ec11_hole = Point(EC11_CAR[0], EC11_CAR[1]).buffer(14.5)
    cavity = rounded_rect_poly(0, 0, WALL_INNER * 2, WALL_INNER * 2, 0)
    assert cavity.contains(bat_box) and cavity.contains(pca_box) and cavity.contains(spk_box)
    for n1, g1, n2, g2 in [
        ("V8", bat_box, "PCA9685", pca_box), ("V8", bat_box, "喇叭", spk_box),
        ("PCA9685", pca_box, "喇叭", spk_box), ("PCA9685", pca_box, "EC11孔", ec11_hole),
        ("喇叭", spk_box, "EC11孔", ec11_hole), ("V8", bat_box, "EC11孔", ec11_hole),
    ]:
        assert not g1.intersects(g2), f"L2 碰撞: {n1} 与 {n2} 重叠!"
    bat_h_margin = P["layer2_clear_h"] - P["bat_v8_h"]
    assert bat_h_margin >= 3.5
    report.append(f"[OK] L2 上层动力舱零干涉: V8顶余量 +{bat_h_margin:.1f}mm, V8↔PCA={bat_box.distance(pca_box):.1f}mm, PCA↔EC11孔={pca_box.distance(ec11_hole):.1f}mm, 喇叭↔EC11孔={spk_box.distance(ec11_hole):.1f}mm")

    # 4. 顶盖云台底座与 EC11 操作孔不冲突
    gimbal_box = rounded_rect_poly(GIMBAL_CENTER[0], GIMBAL_CENTER[1], P["gimbal_base_w"], P["gimbal_base_l"], 0)
    ec11_top = Point(EC11_CAR[0], EC11_CAR[1]).buffer(15.0)
    assert not gimbal_box.intersects(ec11_top)
    report.append(f"[OK] L3 顶盖零干涉: 云台底座↔EC11操作口净距 {gimbal_box.distance(ec11_top):.1f}mm; 麦克风↔喇叭跨距 {math.hypot(-40-SPK_POS[0], -40-SPK_POS[1]):.1f}mm")
    return report


def run_2d_hole_integrity_checks(parts: List[CNCPart]) -> List[str]:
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

        min_edge, min_pair = 999.0, 999.0
        for name, poly in feats:
            assert outer.contains(poly), f"{part.code} 特征 {name} 突破外轮廓!"
            d_edge = outer.exterior.distance(poly)
            min_edge = min(min_edge, d_edge)
            assert d_edge >= 1.4, f"{part.code} 特征 {name} 距外边过近 ({d_edge:.2f}mm)!"
        for i in range(len(feats)):
            for j in range(i + 1, len(feats)):
                d = feats[i][1].distance(feats[j][1])
                min_pair = min(min_pair, d)
                assert d >= 1.2, f"{part.code} 特征 {feats[i][0]} 与 {feats[j][0]} 交叉/壁厚过薄 ({d:.2f}mm)!"
        msgs.append(f"[OK] {part.code} 孔槽壁厚自检通过 (最小边距={min_edge:.2f}mm, 最小孔距={min_pair:.2f}mm)")
    return msgs


# ==============================================================================
# ★ 七、2.5D CNC DXF & AutoCAD 3D 总装导出
# ==============================================================================

def setup_cnc_dxf_layers(doc: ezdxf.document.Drawing) -> None:
    for name, color in [
        ("01_OUTLINE_CUT", 7), ("02_THRU_HOLES", 3), ("03_POCKET_RECESS", 1),
        ("04_DIM_ANNOTATIONS", 4), ("05_REF_WIFI_KEEPOUT", 6),
    ]:
        if name not in doc.layers:
            doc.layers.add(name, color=color)


def add_poly_to_dxf(msp, poly: Polygon, layer: str, ox: float = 0.0, oy: float = 0.0) -> None:
    for g in (poly.geoms if isinstance(poly, MultiPolygon) else [poly]):
        ext = [(x + ox, y + oy) for x, y in list(g.exterior.coords)[:-1]]
        if len(ext) >= 3:
            msp.add_lwpolyline(ext, close=True, dxfattribs={"layer": layer})
        for hole in g.interiors:
            pts = [(x + ox, y + oy) for x, y in list(hole.coords)[:-1]]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})


def add_slot_true_arc_dxf(msp, s: SlotFeat, ox: float = 0.0, oy: float = 0.0) -> None:
    r = s.width / 2.0
    half_s = max(0.0, (s.length - s.width) / 2.0)
    if half_s < 1e-4:
        msp.add_circle((s.cx + ox, s.cy + oy), r, dxfattribs={"layer": s.layer})
        return
    ang = math.radians(s.angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    xf = lambda lx, ly: (s.cx + ox + lx * ca - ly * sa, s.cy + oy + lx * sa + ly * ca)
    p1, p2, p3, p4 = xf(-half_s, -r), xf(+half_s, -r), xf(+half_s, +r), xf(-half_s, +r)
    msp.add_lwpolyline(
        [(p1[0], p1[1], 0, 0, 0.0), (p2[0], p2[1], 0, 0, 1.0),
         (p3[0], p3[1], 0, 0, 0.0), (p4[0], p4[1], 0, 0, 1.0)],
        close=True, dxfattribs={"layer": s.layer},
    )


def add_rounded_rect_dxf(msp, rc: RectFeat, ox: float = 0.0, oy: float = 0.0) -> None:
    hw, hh = rc.w / 2.0, rc.h / 2.0
    r = max(0.0, min(rc.r, hw - 0.01, hh - 0.01))
    cx, cy = rc.cx + ox, rc.cy + oy
    if r < 1e-3:
        msp.add_lwpolyline([(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)],
                           close=True, dxfattribs={"layer": rc.layer})
        return
    b = math.tan(math.pi / 8.0)
    msp.add_lwpolyline([
        (cx - hw + r, cy - hh, 0, 0, 0.0), (cx + hw - r, cy - hh, 0, 0, b),
        (cx + hw, cy - hh + r, 0, 0, 0.0), (cx + hw, cy + hh - r, 0, 0, b),
        (cx + hw - r, cy + hh, 0, 0, 0.0), (cx - hw + r, cy + hh, 0, 0, b),
        (cx - hw, cy + hh - r, 0, 0, 0.0), (cx - hw, cy - hh + r, 0, 0, b),
    ], close=True, dxfattribs={"layer": rc.layer})


def draw_part_into_dxf(msp, part: CNCPart, ox: float = 0.0, oy: float = 0.0) -> None:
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
    for p_poly, _, _ in part.pockets:
        add_poly_to_dxf(msp, p_poly, "03_POCKET_RECESS", ox, oy)
    minx, miny, maxx, maxy = outer.bounds
    msp.add_text(f"{part.code} {part.name} | T={part.thickness:.1f}mm | {maxx-minx:.1f}x{maxy-miny:.1f}mm",
                 height=3.2, dxfattribs={"layer": "04_DIM_ANNOTATIONS"}).set_placement((minx + ox, miny + oy - 6.5))
    msp.add_text(f"MAT: {part.material}", height=2.5, dxfattribs={"layer": "04_DIM_ANNOTATIONS"}).set_placement((minx + ox, miny + oy - 11.0))
    if part.code == "CNC_01":
        msp.add_lwpolyline([
            (ANT_X_MIN_CAR + ox, ANT_Y_MIN_CAR + oy), (ANT_X_MAX_CAR + ox, ANT_Y_MIN_CAR + oy),
            (ANT_X_MAX_CAR + ox, ANT_Y_MAX_CAR + oy), (ANT_X_MIN_CAR + ox, ANT_Y_MAX_CAR + oy),
        ], close=True, dxfattribs={"layer": "05_REF_WIFI_KEEPOUT"})


def export_all_dxf(out_dir: Path, parts: List[CNCPart]) -> Tuple[List[Path], Path, Dict[str, Tuple[float, float]]]:
    parts_dxf_dir = out_dir / "parts_dxf"
    parts_dxf_dir.mkdir(parents=True, exist_ok=True)
    # 清理可能遗留的旧文件名
    for old in parts_dxf_dir.glob("*.dxf"):
        old.unlink()
    part_paths = []
    for part in parts:
        doc = ezdxf.new("R2010")
        doc.units = enums.InsertUnits.Millimeters
        setup_cnc_dxf_layers(doc)
        draw_part_into_dxf(doc.modelspace(), part, 0.0, 0.0)
        p_path = parts_dxf_dir / f"{part.code}_{part.name}.dxf"
        doc.saveas(p_path)
        assert len(doc.audit().errors) == 0
        part_paths.append(p_path)

    sheet_doc = ezdxf.new("R2010")
    sheet_doc.units = enums.InsertUnits.Millimeters
    setup_cnc_dxf_layers(sheet_doc)
    msp = sheet_doc.modelspace()
    layout_positions = {
        "CNC_01": (80.0, 260.0), "CNC_02": (235.0, 260.0), "CNC_03": (390.0, 260.0),
        "CNC_04": (65.0, 115.0), "CNC_05": (185.0, 115.0), "CNC_06": (305.0, 115.0), "CNC_07": (425.0, 115.0),
        "CNC_08": (100.0, -5.0), "CNC_09": (180.0, -5.0),
    }
    for part in parts:
        draw_part_into_dxf(msp, part, *layout_positions[part.code])
    msp.add_text(
        f"ESP32-S3 NEKO TANK v3.1 (L1 PCB ON CHASSIS + L2 V8/PCA) — 3-AXIS CNC SHEET (TOOL <= D{P['cnc_tool_d']:.1f}mm)",
        height=5.2, dxfattribs={"layer": "04_DIM_ANNOTATIONS"},
    ).set_placement((15.0, 355.0))
    sheet_path = out_dir / "ESP32猫娘战车v3_CNC加工2D排料总图.dxf"
    sheet_doc.saveas(sheet_path)
    assert len(sheet_doc.audit().errors) == 0
    return part_paths, sheet_path, layout_positions


def export_autocad_3d_assembly_dxf(
    out_dir: Path,
    part_world_meshes: List[Tuple[CNCPart, np.ndarray, np.ndarray]],
    hw_meshes: List[Tuple[str, str, Tuple[float, float, float, float], np.ndarray, np.ndarray]],
) -> Path:
    doc = ezdxf.new("R2010")
    doc.units = enums.InsertUnits.Millimeters
    for lname, lcol in [
        ("STEP0_CHASSIS_4WD", 8), ("STEP1_PCB_V3B", 3), ("STEP2_POWER_PCA", 2),
        ("STEP3_CNC_BODY_FRAME", 4), ("STEP3_CNC_CLEAR_ARMOR", 5), ("STEP4_GIMBAL_HEAD", 6), ("REF_WIFI_ANTENNA", 1),
    ]:
        if lname not in doc.layers:
            doc.layers.add(lname, color=lcol)
    msp = doc.modelspace()

    def add_faces(v, f, layer):
        for tri in f:
            p0, p1, p2 = v[tri[0]], v[tri[1]], v[tri[2]]
            msp.add_3dface([tuple(p0), tuple(p1), tuple(p2), tuple(p2)], dxfattribs={"layer": layer})

    for layer, _, _, v, f in hw_meshes:
        add_faces(v, f, layer)
    for part, v, f in part_world_meshes:
        layer = "STEP4_GIMBAL_HEAD" if part.code in ("CNC_08", "CNC_09") else (
            "STEP3_CNC_BODY_FRAME" if part.code in ("CNC_01", "CNC_02") else "STEP3_CNC_CLEAR_ARMOR"
        )
        add_faces(v, f, layer)
    out_path = out_dir / "ESP32猫娘战车v3_分图层总装_3D.dxf"
    doc.saveas(out_path)
    return out_path


# ==============================================================================
# ★ 八、2D 排料核验图 + 3D 透明机甲四视角 PNG + 离线 3D 交互 HTML
# ==============================================================================

def render_2d_cnc_preview(out_dir: Path, parts: List[CNCPart], layout_positions: Dict[str, Tuple[float, float]]) -> Path:
    fig, ax = plt.subplots(figsize=(16, 11), dpi=180)
    fig.patch.set_facecolor("#0f141d")
    ax.set_facecolor("#0f141d")
    for part in parts:
        ox, oy = layout_positions[part.code]
        outer = Polygon(part.outline_pts)
        if part.outline_fillet > 0:
            outer = outer.buffer(-part.outline_fillet, join_style=2).buffer(part.outline_fillet, quad_segs=10)
        xs, ys = outer.exterior.xy
        ax.plot([x + ox for x in xs], [y + oy for y in ys], color="#f8fafc", lw=1.4)
        ax.fill([x + ox for x in xs], [y + oy for y in ys], color="#1e293b", alpha=0.55)
        for c in part.thru_circles:
            ax.add_patch(MplCircle((c.cx + ox, c.cy + oy), c.r, fill=False, ec="#22c55e", lw=1.1))
        for s in part.thru_slots:
            sx, sy = slot_poly(s).exterior.xy
            ax.plot([x + ox for x in sx], [y + oy for y in sy], color="#22c55e", lw=1.1)
        for rc in part.thru_rects:
            rx, ry = rounded_rect_poly(rc.cx, rc.cy, rc.w, rc.h, rc.r).exterior.xy
            ax.plot([x + ox for x in rx], [y + oy for y in ry], color="#22c55e", lw=1.1)
        for p_poly, _, _ in part.pockets:
            for g in (p_poly.geoms if isinstance(p_poly, MultiPolygon) else [p_poly]):
                px, py = g.exterior.xy
                ax.plot([x + ox for x in px], [y + oy for y in py], color="#f43f5e", lw=1.1, ls="--")
                for hole in g.interiors:
                    hx, hy = hole.xy
                    ax.plot([x + ox for x in hx], [y + oy for y in hy], color="#f43f5e", lw=1.0, ls="--")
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
        "ESP32-S3 Neko Tank v3.1 (L1 PCB on Chassis + L2 V8/PCA) — 9-Part 3-Axis CNC Cutting Sheet",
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
        ("1. Front-Right 3/4 (L1 PCB Bottom + L2 Battery Top)", 24, -55, False, 0.0),
        ("2. Rear-Left 3/4 (L1 USB-C/Terminals + L2 V8 Access)", 26, 128, False, 0.0),
        ("3. Internal Hardware Stack (4WD -> PCB -> V8/PCA -> Head)", 26, -45, True, 0.0),
        ("4. Exploded Assembly View (All 9 CNC Parts)", 22, -48, False, 1.0),
    ]
    for idx, (title, elev, azim, hw_only, explode) in enumerate(views, 1):
        ax = fig.add_subplot(2, 2, idx, projection="3d")
        ax.set_facecolor("#0f172a")
        ax.xaxis.set_pane_color((0.08, 0.11, 0.18, 1.0))
        ax.yaxis.set_pane_color((0.08, 0.11, 0.18, 1.0))
        ax.zaxis.set_pane_color((0.06, 0.09, 0.15, 1.0))

        for layer, _, rgba, v, f in hw_meshes:
            if layer == "REF_WIFI_ANTENNA":
                continue
            dz = 0.0
            if explode > 0:
                dz = {"STEP0_CHASSIS_4WD": -26.0, "STEP1_PCB_V3B": -2.0, "STEP2_POWER_PCA": +22.0, "STEP4_GIMBAL_HEAD": +54.0}.get(layer, 0.0)
            vv = v.copy()
            vv[:, 2] += dz
            ax.add_collection3d(Poly3DCollection(vv[f], facecolors=[rgba], edgecolors="none"))

        if not hw_only:
            for part, v, f in part_world_meshes:
                vv = v.copy()
                dx, dy, dz = 0.0, 0.0, 0.0
                if explode > 0:
                    dx, dy, dz = {
                        "CNC_01": (0, 0, -12), "CNC_02": (0, 0, +16), "CNC_03": (0, 0, +40),
                        "CNC_04": (0, -34, +12), "CNC_05": (0, +34, +12), "CNC_06": (-34, 0, +12), "CNC_07": (+34, 0, +12),
                        "CNC_08": (0, -18, +56), "CNC_09": (0, +14, +56),
                    }.get(part.code, (0, 0, 0))
                    vv[:, 0] += dx
                    vv[:, 1] += dy
                    vv[:, 2] += dz
                r, g, b, a = part.color_rgba
                ax.add_collection3d(Poly3DCollection(vv[f], facecolors=[(r, g, b, a)], edgecolors="none"))
                outer_2d = Polygon(part.outline_pts)
                if part.outline_fillet > 0:
                    outer_2d = outer_2d.buffer(-part.outline_fillet, join_style=2).buffer(part.outline_fillet, quad_segs=8)
                ox_pts = np.array(outer_2d.exterior.coords)
                for z_side in (0.0, part.thickness):
                    ring_w = transform_local_to_world(
                        np.column_stack([ox_pts[:, 0], ox_pts[:, 1], np.full(len(ox_pts), z_side)]),
                        part.pose, part.pose_origin,
                    )
                    ring_w[:, 0] += dx
                    ring_w[:, 1] += dy
                    ring_w[:, 2] += dz
                    ax.plot(ring_w[:, 0], ring_w[:, 1], ring_w[:, 2], color="#7dd3fc" if a < 0.8 else "#94a3b8", lw=0.85, alpha=0.85)

        span = 115 if explode > 0 else 95
        ax.set_xlim(-span, span)
        ax.set_ylim(-span, span)
        ax.set_zlim(-20 if explode > 0 else 0, 275 if explode > 0 else 230)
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
    scene_objs = []
    explode_vecs = {
        "CNC_01": (0, 0, -14), "CNC_02": (0, 0, +16), "CNC_03": (0, 0, +42),
        "CNC_04": (0, -38, +12), "CNC_05": (0, +38, +12), "CNC_06": (-38, 0, +12), "CNC_07": (+38, 0, +12),
        "CNC_08": (0, -18, +58), "CNC_09": (0, +14, +58),
    }
    hw_explode = {
        "STEP0_CHASSIS_4WD": (0, 0, -28), "STEP1_PCB_V3B": (0, 0, -2),
        "STEP2_POWER_PCA": (0, 0, +24), "STEP4_GIMBAL_HEAD": (0, 0, +56),
    }
    for layer, label, rgba, v, f in hw_meshes:
        if layer == "REF_WIFI_ANTENNA":
            continue
        scene_objs.append({
            "id": label, "group": "HW", "layer": layer,
            "color": [int(rgba[0]*255), int(rgba[1]*255), int(rgba[2]*255), round(rgba[3], 2)],
            "explode": hw_explode.get(layer, (0, 0, 0)),
            "v": np.round(v, 1).tolist(), "f": f.tolist(),
        })
    for part, v, f in part_world_meshes:
        rgba = part.color_rgba
        scene_objs.append({
            "id": f"{part.code} {part.name}", "group": "CNC", "layer": part.code,
            "color": [int(rgba[0]*255), int(rgba[1]*255), int(rgba[2]*255), round(rgba[3], 2)],
            "explode": explode_vecs.get(part.code, (0, 0, 0)),
            "v": np.round(v, 1).tolist(), "f": f.tolist(),
        })

    bom_rows = []
    for part in parts:
        b = Polygon(part.outline_pts).bounds
        bom_rows.append({
            "code": part.code, "name": part.name,
            "size": f"{b[2]-b[0]:.1f} × {b[3]-b[1]:.1f} × {part.thickness:.1f} mm",
            "material": part.material, "notes": "；".join(part.notes),
        })

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>ESP32 猫娘战车 v3.1 — 下层PCB贴底盘 + 上层电池 3轴CNC机甲审图器</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "Microsoft YaHei", system-ui, sans-serif; background: #0b1018; color: #e2e8f0; display: flex; height: 100vh; overflow: hidden; }}
  #canvas-wrap {{ flex: 1; position: relative; background: radial-gradient(circle at 50% 45%, #172033, #090d14); }}
  canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
  #hud {{ position: absolute; left: 16px; top: 14px; background: rgba(15,23,42,0.84); border: 1px solid #334155; border-radius: 10px; padding: 10px 14px; font-size: 13px; pointer-events: none; }}
  #hud h2 {{ margin: 0 0 4px 0; font-size: 15px; color: #38bdf8; }}
  #sidebar {{ width: 400px; background: #0f172a; border-left: 1px solid #1e293b; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 12px; }}
  .card h3 {{ margin: 0 0 8px 0; font-size: 14px; color: #7dd3fc; }}
  label {{ display: flex; align-items: center; justify-content: space-between; font-size: 13px; margin: 6px 0; }}
  input[type=range] {{ width: 190px; }}
  .btn-row {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  button {{ background: #2563eb; color: #fff; border: none; border-radius: 6px; padding: 6px 10px; cursor: pointer; font-size: 12px; }}
  button:hover {{ background: #1d4ed8; }}
  button.sec {{ background: #334155; }}
  .part-item {{ font-size: 12px; padding: 6px 8px; border-radius: 6px; background: #0f172a; margin-bottom: 6px; border: 1px solid #334155; }}
  .part-item b {{ color: #38bdf8; }}
  .ok {{ color: #4ade80; font-size: 12px; margin: 4px 0; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 8px; font-size: 12px; margin-top: 6px; }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 4px; vertical-align: middle; }}
</style>
</head>
<body>
<div id="canvas-wrap">
  <canvas id="cv"></canvas>
  <div id="hud">
    <h2>ESP32-S3 猫娘战车 v3.1 · 下层PCB贴底盘 + 上层V8电池/PCA9685</h2>
    <div>左键拖动旋转 ｜ 滚轮缩放 ｜ 拖动「爆炸展开度」一键看清每层！</div>
    <div class="legend">
      <span><i class="dot" style="background:#198038"></i>绿色=PCB v3.0B (下层L1)</span>
      <span><i class="dot" style="background:#33ad70"></i>浅绿=V8电池 (上层L2)</span>
      <span><i class="dot" style="background:#1f59c7"></i>深蓝=PCA9685 (上层L2)</span>
      <span><i class="dot" style="background:#d62e2e"></i>红=TB6612</span>
      <span><i class="dot" style="background:#3d4759"></i>深灰=CNC_01底托</span>
    </div>
  </div>
</div>
<div id="sidebar">
  <div class="card">
    <h3>🎮 视图控制</h3>
    <label><span>爆炸展开度</span><input id="explode" type="range" min="0" max="1" step="0.02" value="0.25" /></label>
    <label><span>透明亚克力不透明度</span><input id="alpha" type="range" min="0.1" max="1" step="0.05" value="0.38" /></label>
    <label><span>显示 CNC 外壳 (9 件)</span><input id="showCnc" type="checkbox" checked /></label>
    <label><span>显示内部硬件 (底盘/PCB/电池/云台)</span><input id="showHw" type="checkbox" checked /></label>
    <div class="btn-row" style="margin-top:8px;">
      <button onclick="setView(-0.85, 0.42)">前右 3/4</button>
      <button onclick="setView(2.2, 0.45)">后左 3/4</button>
      <button onclick="setView(0, 1.45)" class="sec">俯视透视</button>
      <button onclick="setView(-1.57, 0.15)" class="sec">左侧 USB</button>
      <button onclick="setView(1.57, 0.15)" class="sec">右侧 Wi-Fi</button>
    </div>
  </div>
  <div class="card">
    <h3>✅ 自动干涉、短电机线与壁厚自检</h3>
    {"".join(f'<div class="ok">{line}</div>' for line in checks)}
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
let yaw = -0.82, pitch = 0.42, zoom = 2.6;
let dragging = false, lx = 0, ly = 0;
function resize() {{ cv.width = cv.clientWidth * devicePixelRatio; cv.height = cv.clientHeight * devicePixelRatio; draw(); }}
window.addEventListener('resize', resize);
cv.addEventListener('mousedown', e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
window.addEventListener('mouseup', () => dragging = false);
window.addEventListener('mousemove', e => {{
  if (!dragging) return;
  yaw += (e.clientX - lx) * 0.008;
  pitch = Math.max(-1.45, Math.min(1.48, pitch + (e.clientY - ly) * 0.008));
  lx = e.clientX; ly = e.clientY; draw();
}});
cv.addEventListener('wheel', e => {{
  e.preventDefault();
  zoom = Math.max(0.8, Math.min(8.0, zoom * (e.deltaY > 0 ? 0.92 : 1.09)));
  draw();
}}, {{ passive: false }});
function setView(y, p) {{ yaw = y; pitch = p; draw(); }}
for (const id of ['explode','alpha','showCnc','showHw']) document.getElementById(id).addEventListener('input', draw);
function draw() {{
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  const exp = parseFloat(document.getElementById('explode').value);
  const clearAlpha = parseFloat(document.getElementById('alpha').value);
  const showCnc = document.getElementById('showCnc').checked;
  const showHw = document.getElementById('showHw').checked;
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
  const cx = W * 0.5, cy0 = H * 0.56, scale = Math.min(W, H) * 0.00145 * zoom, zCenter = 100.0;
  const tris = [];
  for (const obj of OBJS) {{
    if (obj.group === 'CNC' && !showCnc) continue;
    if (obj.group === 'HW' && !showHw) continue;
    const ex = obj.explode[0] * exp, ey = obj.explode[1] * exp, ez = obj.explode[2] * exp;
    const pts = obj.v.map(p => {{
      const x = p[0] + ex, y = p[1] + ey, z = p[2] + ez - zCenter;
      const x1 = x * cy - y * sy, y1 = x * sy + y * cy;
      const y2 = y1 * cp - z * sp, z2 = y1 * sp + z * cp;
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
      const shade = 0.45 + 0.55 * Math.abs((nx/nl)*0.35 - (ny/nl)*0.55 + (nz/nl)*0.76);
      tris.push([depth, a[0], a[1], b[0], b[1], c[0], c[1],
        Math.min(255, (obj.color[0]*shade)|0), Math.min(255, (obj.color[1]*shade)|0), Math.min(255, (obj.color[2]*shade)|0), alpha]);
    }}
  }}
  tris.sort((p, q) => q[0] - p[0]);
  for (const t of tris) {{
    ctx.beginPath(); ctx.moveTo(t[1], t[2]); ctx.lineTo(t[3], t[4]); ctx.lineTo(t[5], t[6]); ctx.closePath();
    ctx.fillStyle = `rgba(${{t[7]}},${{t[8]}},${{t[9]}},${{t[10]}})`;
    ctx.fill();
  }}
}}
resize();
</script>
</body>
</html>"""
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
    for old in parts_stl_dir.glob("*.stl"):
        old.unlink()

    print("=== 1. 运行自动干涉、短电机线可达性与 CNC 工艺检查 (v3.1) ===")
    checks = run_clearance_checks()
    for line in checks:
        print(" ", line)

    print("=== 2. 生成 9 件 CNC 零件 & 运行 2D 孔槽壁厚严格自检 ===")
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
        print(f"  {part.code}_{part.name}: {tris} tris")

    hw_meshes = build_hardware_reference_meshes()
    full_stl_meshes = [(v, f) for layer, _, _, v, f in hw_meshes if layer != "REF_WIFI_ANTENNA"] + all_stl_meshes
    full_stl_path = out_dir / "ESP32猫娘战车v3_完整装配_3D.stl"
    write_binary_stl(full_stl_path, full_stl_meshes, "ESP32 Neko Tank v3.1 Full Assembly")

    # 导出彩色半透明多零件 .GLB (供 CAD Viewport 直接分颜色、半透明、按零件树开关审图!)
    glb_items: List[Tuple[str, Tuple[float, float, float, float], np.ndarray, np.ndarray]] = []
    for layer, label, rgba, v, f in hw_meshes:
        if layer == "REF_WIFI_ANTENNA":
            continue
        glb_items.append((label, rgba, v, f))
    for part, v, f in part_world_meshes:
        glb_items.append((f"{part.code}_{part.name}", part.color_rgba, v, f))
    glb_path = out_dir / "ESP32猫娘战车v3_彩色半透明总装.glb"
    glb_nodes = write_colored_glb(glb_path, glb_items)
    print(f"  Colored Transparent GLB: {glb_nodes} named parts -> {glb_path.name}")

    _, sheet_dxf, layout_positions = export_all_dxf(out_dir, parts)
    export_autocad_3d_assembly_dxf(out_dir, part_world_meshes, hw_meshes)
    render_2d_cnc_preview(out_dir, parts, layout_positions)
    render_3d_mecha_preview(out_dir, part_world_meshes, hw_meshes)
    export_offline_interactive_html(out_dir, parts, part_world_meshes, hw_meshes, checks)
    print(f"=== ALL v3.1 OUTPUTS READY: {sheet_dxf.name} ===")


if __name__ == "__main__":
    main()
