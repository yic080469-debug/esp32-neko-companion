"""
ESP32-S3 桌面 AI 语音伴侣 — 参数化 3D 分步装配 & 3 轴 CNC 图纸生成器
====================================================================
依赖（纯本地零网络依赖，已在 D:\\python3.11 就绪）：
  - ezdxf >= 1.4
  - shapely >= 2.1 (使用 constrained_delaunay_triangles 生成水密 3D 网格)
  - numpy, matplotlib

产出清单（输出到本脚本同级目录）：
  1. ESP32猫娘伴侣_第1至4步分图层总装_3D.dxf  (AutoCAD 2026 可直接开关 STEP1~STEP4 图层查看)
  2. ESP32猫娘伴侣_CNC加工2D排料总图.dxf        (含真圆弧 LWPOLYLINE 与 CIRCLE，供 CAM 编程)
  3. parts_dxf/CNC_01..07_*.dxf               (7 个独立 CNC 零件 2.5D 分层图)
  4. parts_stl/CNC_01..07_*.stl + 完整成品.stl (水密二进制 STL 实体，可供切片/渲染/查看)
  5. preview_2d_cnc_sheet.png & preview_3d_steps.png (2D 排料与 4 步 3D 预览图)
"""

from __future__ import annotations

import math
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

import ezdxf
from ezdxf import enums, path as ezdxf_path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle as MplCircle
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import unary_union


# ============================================================================
# 一、全局锁死与可调尺寸参数（单位：mm）
# ============================================================================

# 1. 主板 PCB v2.0（严格来自 build_easyeda_v2.py）
PCB_W = 90.00
PCB_H = 75.00
PCB_T = 1.60
PCB_HOLE_DX = 80.00           # 四角 M3 中心距
PCB_HOLE_DY = 65.00
PCB_HOLE_D = 3.20

# 接口相对 PCB 中心 (0, 0) 的精确坐标
USB_C_Y = -0.67               # 左板边 X = -45.0
DC005_Y = +19.90              # 左板边 X = -45.0
ANT_X_MIN = 24.60             # 右侧 Wi-Fi 天线净空区
ANT_X_MAX = 45.00
ANT_Y_MIN = -12.60
ANT_Y_MAX = +11.30
SW1_POS = (-6.39, -27.85)
SW2_POS = (+8.85, -27.85)
EC11_POS = (+25.10, -29.37)

# 2. 1.54" ST7789 240x240 彩屏（严格来自金逸晨电子官方图纸）
LCD_PCB_W = 32.00
LCD_PCB_H = 43.70
LCD_PCB_T = 1.50
LCD_HOLE_DX = 26.95
LCD_HOLE_DY = 38.65
LCD_HOLE_D = 3.54             # 4-R1.77
LCD_BL_W = 31.52
LCD_BL_H = 31.87
LCD_GLASS_T = 1.08            # 总厚 2.58 - 1.50
LCD_AA_W = 27.72              # 有效显示区
LCD_AA_H = 27.72
LCD_AA_DY = -0.80             # A.A 中心相对 PCB 中心下偏 0.80mm
LCD_BL_DY = -1.425            # BL 中心相对 PCB 中心下偏（顶边距 1.45 / 底边距 2.70）
LCD_HDR_W = 17.85             # 顶部 8P 排针宽度

# 3. 外设与运动机构参数
LED_RING_OD = 32.00           # 9 位圆形 WS2812B 灯环
LED_RING_ID = 18.00
LED_RING_H = 3.20

BAT_L = 77.00                 # 2S 18650 串联电池盒
BAT_W = 41.00
BAT_H = 21.50

WHEEL_D = 34.00               # N20 + 34x12mm 软胶轮
WHEEL_W = 12.00
WHEEL_TRACK = 96.00           # 两轮最外侧跨距 (< 底盘 108mm)
CASTER_H = 35.00              # 轮轴底隙总高

SERVO_SLOT_L = 23.20          # MG90S 180° 舵机本体槽
SERVO_SLOT_W = 12.60
SERVO_MOUNT_SPAN = 27.50

CAM_LENS_D = 10.00            # 第 4 步 ESP32-S3-CAM (OV2640) 镜头孔
CAM_MOD_SIZE = 16.00

# 4. CNC 机体与加工约束（默认按 Ø3.0mm 平底立铣刀，R_min >= 1.6mm）
TOOL_D = 3.00
INNER_FILLET_R = 1.60         # >= TOOL_D / 2
DOGBONE_D = 3.20              # 内直角清角钻/铣直径

CHASSIS_W = 108.00            # 外廓 108 x 94 mm（确保角部 M3 壁厚 >= 1.85mm）
CHASSIS_D = 94.00
CHASSIS_CORNER_R = 7.00
CAVITY_W = 94.00              # 中框内腔（给 90x75 PCB 留 2~2.5mm 装配余量）
CAVITY_D = 80.00
CAVITY_CORNER_R = 4.00
OUTER_HOLE_DX = 99.00         # 四角外壳 M3 锁紧孔 (±49.5, ±42.5)
OUTER_HOLE_DY = 85.00
M3_THRU_D = 3.20
M3_TAP_D = 2.50

T_PLATE = 3.00                # 底板 / 前面板 / 后盖 / 顶板 / 头壳后盖默认板厚
T_MIDFRAME = 20.00            # 三明治中框厚度
T_HEAD_BEZEL = 4.00           # 猫耳头壳前框厚度（含两级沉台）

# 5. Z 轴总装基准（以底盘底板顶面 Z = 0.0 为零点）
Z_BOT_BOT = -T_PLATE          # -3.0
Z_BOT_TOP = 0.0               # 0.0
Z_STANDOFF_LOW = 25.0         # 下层 M3 铜柱高度 (Z = 0..25, 容纳 21.5mm 电池盒)
Z_PCB_BOT = 25.0
Z_PCB_TOP = Z_PCB_BOT + PCB_T # 26.6
Z_MID_TOP = 45.0              # 中框上沿 (25..45, 刚好包住 PCB 左/右接口)
Z_STANDOFF_HIGH = 36.0        # 上层 M3 铜柱高度 (12+12+12=36mm, 给舵机下沉留足空间)
Z_TOPDECK_BOT = Z_PCB_TOP + Z_STANDOFF_HIGH   # 62.6
Z_TOPDECK_TOP = Z_TOPDECK_BOT + T_PLATE       # 65.6

# 前/后垂直盖板高度（覆盖 Z = -3.0 .. 65.6 -> 68.6mm）
PANEL_H = Z_TOPDECK_TOP - Z_BOT_BOT           # 68.60 mm
PANEL_Z_CENTER = (Z_TOPDECK_TOP + Z_BOT_BOT) / 2.0  # 31.30 mm

# 头壳尺寸（基于 32.0 x 43.7 屏幕 + 上方 OV2640 镜头）
HEAD_W = 46.00
HEAD_BODY_H = 66.00           # 主框 Y ∈ [-32.0, +34.0]
HEAD_Y_MIN = -32.00
HEAD_Y_MAX = +34.00
HEAD_TOTAL_H = 78.00          # 含猫耳顶
HEAD_CORNER_R = 6.00
HEAD_SCREW_X = 19.50          # 头壳前后合盖 4x M3 螺丝
HEAD_SCREW_Y_BOT = -27.50
HEAD_SCREW_Y_TOP = +28.50
LCD_CENTER_Y_IN_HEAD = -4.00  # 屏幕 PCB 中心相对头壳框中心下偏 4mm
CAM_Y_IN_HEAD = +25.50        # OV2640 镜头中心

# 3D 装配中头部中心空间位置
HEAD_WORLD_Y = +12.00         # 与 TopDeck Pan 舵机中心对齐
HEAD_WORLD_Z = 104.00         # 底缘 104 - 32 = 72mm，距 TopDeck (65.6mm) 留 6.4mm 俯仰摆动间隙


# ============================================================================
# 二、几何干涉与工艺约束自动校验
# ============================================================================

def verify_design_constraints() -> None:
    """开机即校验关键装配间隙与 CNC 刀具约束，不通过直接抛出 AssertionError。"""
    # 1. PCB 进中框内腔间隙
    assert CAVITY_W - PCB_W >= 3.0, "中框内腔 X 间隙不足"
    assert CAVITY_D - PCB_H >= 3.0, "中框内腔 Y 间隙不足"

    # 2. 2S 18650 电池盒与四角 M3 铜柱 (40, 32.5) 间隙
    bat_half_y = BAT_W / 2.0
    standoff_r = 3.0
    clearance_bat = (PCB_HOLE_DY / 2.0 - standoff_r) - bat_half_y
    assert clearance_bat >= 8.0, f"电池盒与铜柱间隙过小: {clearance_bat:.2f} mm"
    assert BAT_H + 1.0 < Z_STANDOFF_LOW, "下层铜柱高度不足以容纳电池盒"

    # 3. 隐藏轮宽度必须小于底盘外宽
    assert WHEEL_TRACK < CHASSIS_W - 6.0, "轮距未隐藏在底盘宽度内"

    # 4. 舵机下沉不碰 ESP32-S3 模组（PCB 顶面 26.6 + 模组约 15mm = 41.6mm）
    servo_bottom_z = Z_TOPDECK_TOP - 18.0
    assert servo_bottom_z > Z_PCB_TOP + 18.0, f"MG90S 底部过高/碰撞风险: {servo_bottom_z:.2f}"

    # 5. 四角外壳 M3 孔壁厚校核
    cx_out = CHASSIS_W / 2.0 - CHASSIS_CORNER_R
    cy_out = CHASSIS_D / 2.0 - CHASSIS_CORNER_R
    hx, hy = OUTER_HOLE_DX / 2.0, OUTER_HOLE_DY / 2.0
    outer_wall = CHASSIS_CORNER_R - math.hypot(hx - cx_out, hy - cy_out) - M3_THRU_D / 2.0
    assert outer_wall >= 1.5, f"外壳角孔外壁厚不足: {outer_wall:.2f} mm"

    # 6. 屏幕可视窗必须完整包容 A.A 显示区，且内圆角适配 3mm 刀
    win_w, win_h = 28.20, 28.20
    assert win_w > LCD_AA_W and win_h > LCD_AA_H
    assert INNER_FILLET_R >= TOOL_D / 2.0

    # 7. 头壳前框摄像头孔不与屏幕 PCB、不与顶边干涉
    cam_bottom = CAM_Y_IN_HEAD - CAM_LENS_D / 2.0
    lcd_top = LCD_CENTER_Y_IN_HEAD + LCD_PCB_H / 2.0
    assert cam_bottom - lcd_top >= 2.0, f"镜头与屏幕 PCB 间距过小: {cam_bottom - lcd_top:.2f}"
    assert HEAD_Y_MAX - (CAM_Y_IN_HEAD + CAM_LENS_D / 2.0) >= 3.0, "镜头顶部壁厚不足"

    # 8. 头部底缘不撞 TopDeck
    assert HEAD_WORLD_Z + HEAD_Y_MIN > Z_TOPDECK_TOP + 5.0, "头壳底缘与顶板间距不足"


# ============================================================================
# 三、2D 真圆弧 DXF 绘图 & Shapely 3D 水密拉伸引擎
# ============================================================================

def rounded_rect_poly(cx: float, cy: float, w: float, h: float, r: float, res: int = 12) -> Polygon:
    """生成 Shapely 圆角矩形（逆时针），用于 3D 拉伸与布尔减法。"""
    hw, hh = w / 2.0, h / 2.0
    r = min(r, hw - 1e-4, hh - 1e-4)
    if r <= 1e-4:
        return Polygon([(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)])
    pts = []
    corners = [
        (cx + hw - r, cy - hh + r, -math.pi / 2, 0.0),
        (cx + hw - r, cy + hh - r, 0.0, math.pi / 2),
        (cx - hw + r, cy + hh - r, math.pi / 2, math.pi),
        (cx - hw + r, cy - hh + r, math.pi, 3 * math.pi / 2),
    ]
    for acx, acy, a0, a1 in corners:
        for i in range(res + 1):
            ang = a0 + (a1 - a0) * (i / res)
            pts.append((acx + r * math.cos(ang), acy + r * math.sin(ang)))
    return Polygon(pts).buffer(0)


def circle_poly(cx: float, cy: float, d: float, res: int = 32) -> Polygon:
    return Point(cx, cy).buffer(d / 2.0, resolution=res)


def cat_head_outer_poly(res: int = 16) -> Polygon:
    """生成带圆润猫耳的对称头壳外轮廓（适合 Ø3mm 立铣刀顺滑一刀铣出）。"""
    # 主矩形体 + 两侧大圆角耳廓 + 温和内圆角平滑衔接
    body = rounded_rect_poly(0.0, (HEAD_Y_MIN + HEAD_Y_MAX) / 2.0, HEAD_W, HEAD_BODY_H, HEAD_CORNER_R, res=res)
    ear_l = Polygon([(-22.5, 22.0), (-21.0, 40.5), (-14.5, 45.0), (-7.0, 32.0)]).buffer(2.8, resolution=res)
    ear_r = Polygon([(22.5, 22.0), (21.0, 40.5), (14.5, 45.0), (7.0, 32.0)]).buffer(2.8, resolution=res)
    # 合并并做微小圆角过渡保证内谷平滑（R >= 2.0mm）
    merged = unary_union([body, ear_l, ear_r]).buffer(1.8, resolution=res).buffer(-1.8, resolution=res)
    assert isinstance(merged, Polygon) and merged.is_valid
    return merged


def add_dxf_rounded_rect(msp, layer: str, cx: float, cy: float, w: float, h: float, r: float) -> None:
    """在 DXF 中写入带真实 bulge 圆弧的闭合 LWPOLYLINE（零折线近似，供 CAM 直接选线）。"""
    hw, hh = w / 2.0, h / 2.0
    r = max(0.0, min(r, hw - 1e-4, hh - 1e-4))
    if r <= 1e-4:
        pts = [(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
        return
    b = math.tan(math.pi / 8.0)  # 90° CCW 圆弧 bulge = tan(45°/2) = sqrt(2)-1
    pts = [
        (cx - hw + r, cy - hh, 0.0, 0.0, 0.0),
        (cx + hw - r, cy - hh, 0.0, 0.0, b),
        (cx + hw, cy - hh + r, 0.0, 0.0, 0.0),
        (cx + hw, cy + hh - r, 0.0, 0.0, b),
        (cx + hw - r, cy + hh, 0.0, 0.0, 0.0),
        (cx - hw + r, cy + hh, 0.0, 0.0, b),
        (cx - hw, cy + hh - r, 0.0, 0.0, 0.0),
        (cx - hw, cy - hh + r, 0.0, 0.0, b),
    ]
    msp.add_lwpolyline(pts, format="xyseb", close=True, dxfattribs={"layer": layer})


def add_dxf_poly_outline(msp, layer: str, poly: Polygon) -> None:
    """将任意 Shapely 多边形的外环与内环写入 DXF 闭合多段线。"""
    ext = list(poly.exterior.coords)[:-1]
    msp.add_lwpolyline(ext, close=True, dxfattribs={"layer": layer})
    for interior in poly.interiors:
        hole = list(interior.coords)[:-1]
        msp.add_lwpolyline(hole, close=True, dxfattribs={"layer": layer})


def add_dxf_rect_with_dogbones(msp, layer: str, cx: float, cy: float, w: float, h: float, dog_d: float) -> None:
    """在 DXF 中绘制方角矩形 + 四角 45° 狗骨头清角（实线外轮廓供 CAM 铣削）。"""
    # 用 Shapely 合并方槽与四角狗骨头圆，输出精准单环轮廓
    r_dog = dog_d / 2.0
    offset = r_dog / math.sqrt(2.0) * 0.72
    rect = Polygon([(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                    (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)])
    dogs = [
        Point(cx + sx * (w / 2 - offset), cy + sy * (h / 2 - offset)).buffer(r_dog, resolution=12)
        for sx in (-1, 1) for sy in (-1, 1)
    ]
    combined = unary_union([rect, *dogs])
    add_dxf_poly_outline(msp, layer, combined)


# ============================================================================
# 四、水密三角网格与 STL / DXF 3D MESH 导出器
# ============================================================================

@dataclass
class TriMesh:
    vertices: np.ndarray   # (N, 3) float64
    faces: np.ndarray      # (M, 3) int32

    def transformed(self, mat4: np.ndarray) -> "TriMesh":
        ones = np.ones((len(self.vertices), 1), dtype=np.float64)
        v_h = np.hstack([self.vertices, ones]) @ mat4.T
        return TriMesh(vertices=v_h[:, :3], faces=self.faces.copy())

    def signed_volume(self) -> float:
        v0 = self.vertices[self.faces[:, 0]]
        v1 = self.vertices[self.faces[:, 1]]
        v2 = self.vertices[self.faces[:, 2]]
        return float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)


def merge_meshes(meshes: Sequence[TriMesh]) -> TriMesh:
    verts = []
    faces = []
    offset = 0
    for m in meshes:
        if len(m.faces) == 0:
            continue
        verts.append(m.vertices)
        faces.append(m.faces + offset)
        offset += len(m.vertices)
    if not verts:
        return TriMesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32))
    return TriMesh(np.vstack(verts), np.vstack(faces))


def extrude_2d_to_mesh(geom: Polygon | MultiPolygon, z0: float, z1: float) -> TriMesh:
    """使用 Shapely 受限 Delaunay 三角剖分将带孔 2D 截面拉伸为严格水密 3D 三角网格。"""
    if isinstance(geom, MultiPolygon):
        return merge_meshes([extrude_2d_to_mesh(g, z0, z1) for g in geom.geoms])
    poly = geom.buffer(0)
    if poly.is_empty or poly.area < 1e-6:
        return TriMesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32))
    if isinstance(poly, MultiPolygon):
        return merge_meshes([extrude_2d_to_mesh(g, z0, z1) for g in poly.geoms])

    # 标准化绕向：外环 CCW，内环 CW
    poly = shapely.geometry.polygon.orient(poly, sign=1.0)
    tris_gc = shapely.constrained_delaunay_triangles(poly)

    v_map = {}
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int]] = []

    def get_vid(x: float, y: float, z: float) -> int:
        key = (round(float(x), 5), round(float(y), 5), round(float(z), 5))
        idx = v_map.get(key)
        if idx is None:
            idx = len(verts)
            verts.append((float(x), float(y), float(z)))
            v_map[key] = idx
        return idx

    # 顶面 (+Z) & 底面 (-Z)
    for t in tris_gc.geoms:
        coords = list(t.exterior.coords)[:3]
        if len(coords) < 3:
            continue
        (x0, y0), (x1, y1), (x2, y2) = coords
        area2 = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area2) < 1e-9:
            continue
        if area2 < 0:
            (x1, y1), (x2, y2) = (x2, y2), (x1, y1)
        # Top cap (CCW looking from +Z)
        faces.append((get_vid(x0, y0, z1), get_vid(x1, y1, z1), get_vid(x2, y2, z1)))
        # Bottom cap (CW looking from +Z, i.e., normal -Z)
        faces.append((get_vid(x0, y0, z0), get_vid(x2, y2, z0), get_vid(x1, y1, z0)))

    # 侧壁（外环 CCW -> 法线朝外；内环 CW -> 法线朝孔内）
    rings = [list(poly.exterior.coords)] + [list(r.coords) for r in poly.interiors]
    for ring in rings:
        for i in range(len(ring) - 1):
            ax, ay = ring[i]
            bx, by = ring[i + 1]
            if math.hypot(bx - ax, by - ay) < 1e-6:
                continue
            b0 = get_vid(ax, ay, z0)
            b1 = get_vid(bx, by, z0)
            t1 = get_vid(bx, by, z1)
            t0 = get_vid(ax, ay, z1)
            faces.append((b0, b1, t1))
            faces.append((b0, t1, t0))

    mesh = TriMesh(np.array(verts, dtype=np.float64), np.array(faces, dtype=np.int32))
    vol = mesh.signed_volume()
    assert vol > 0.0, f"网格非封闭或法线反转: signed_volume={vol:.4f}"
    return mesh


def mat_translate(dx: float, dy: float, dz: float) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    m[:3, 3] = [dx, dy, dz]
    return m


def mat_rotate_x(deg: float) -> np.ndarray:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return np.array([
        [1, 0, 0, 0],
        [0, c, -s, 0],
        [0, s, c, 0],
        [0, 0, 0, 1],
    ], dtype=np.float64)


def mat_rotate_z(deg: float) -> np.ndarray:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return np.array([
        [c, -s, 0, 0],
        [s, c, 0, 0],
        [0, 0, 1, 0],
        [0, 0, 0, 1],
    ], dtype=np.float64)


def write_binary_stl(path: Path, mesh: TriMesh, header_text: str = "ESP32-S3 Neko Companion CNC") -> None:
    """导出二进制 STL，并对每片计算法线向量。"""
    v = mesh.vertices
    f = mesh.faces
    v0 = v[f[:, 0]]
    v1 = v[f[:, 1]]
    v2 = v[f[:, 2]]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    norms = np.where(norms < 1e-12, 1.0, norms)
    normals = normals / norms

    hdr = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    with open(path, "wb") as fp:
        fp.write(hdr)
        fp.write(struct.pack("<I", len(f)))
        for i in range(len(f)):
            fp.write(struct.pack(
                "<12fH",
                float(normals[i, 0]), float(normals[i, 1]), float(normals[i, 2]),
                float(v0[i, 0]), float(v0[i, 1]), float(v0[i, 2]),
                float(v1[i, 0]), float(v1[i, 1]), float(v1[i, 2]),
                float(v2[i, 0]), float(v2[i, 1]), float(v2[i, 2]),
                0,
            ))


def add_mesh_to_dxf(msp, layer: str, mesh: TriMesh, color: Optional[int] = None) -> None:
    """将 TriMesh 作为真正 3D MESH 实体写入 DXF（AutoCAD 2026 支持着色/概念视图）。"""
    attribs = {"layer": layer}
    if color is not None:
        attribs["color"] = color
    dxf_mesh = msp.add_mesh(dxfattribs=attribs)
    with dxf_mesh.edit_data() as mesh_data:
        mesh_data.vertices = [tuple(map(float, pt)) for pt in mesh.vertices]
        mesh_data.faces = [tuple(map(int, tri)) for tri in mesh.faces]


# ============================================================================
# 五、7 个 CNC 零件参数化定义（同时生成 2D 工程特征 + 3D 实体网格）
# ============================================================================

@dataclass
class Part2DSpec:
    code: str
    title: str
    material: str
    thickness: float
    outline_bbox: Tuple[float, float]       # (w, h) 用于排料居中
    mesh_local: TriMesh                     # 零件局部坐标（Z ∈ [0, thickness]）
    draw_dxf_fn: callable                   # 接受 (msp, ox, oy) 在偏移 (ox, oy) 处绘制 2D 分层几何
    notes: str


def build_part_01_bottom_plate() -> Part2DSpec:
    """CNC_01: 底盘底板 (108 x 94 x 3mm)"""
    base = rounded_rect_poly(0, 0, CHASSIS_W, CHASSIS_D, CHASSIS_CORNER_R)
    holes = []
    # 四角外壳 M3 通孔 (99 x 85)
    for sx in (-1, 1):
        for sy in (-1, 1):
            holes.append(circle_poly(sx * OUTER_HOLE_DX / 2, sy * OUTER_HOLE_DY / 2, M3_THRU_D))
            # 四角 PCB 铜柱 M3 通孔 (80 x 65)
            holes.append(circle_poly(sx * PCB_HOLE_DX / 2, sy * PCB_HOLE_DY / 2, M3_THRU_D))
    # N20 电机支架安装槽孔（左右对称 X=±36, Y=±8）
    n20_mounts = [(-36.0, -9.0), (-36.0, +9.0), (+36.0, -9.0), (+36.0, +9.0)]
    for mx, my in n20_mounts:
        holes.append(circle_poly(mx, my, 2.5))
    # 前后万向球轮安装孔 (X=±8, Y=±36)
    caster_holes = [(-8.0, -36.0), (+8.0, -36.0), (-8.0, +36.0), (+8.0, +36.0)]
    for cx, cy in caster_holes:
        holes.append(circle_poly(cx, cy, 3.2))
    # 中央走线圆孔 + 左右电机引线槽
    holes.append(circle_poly(0.0, 0.0, 12.0))
    holes.append(rounded_rect_poly(-26.0, 0.0, 6.0, 14.0, 1.6))
    holes.append(rounded_rect_poly(+26.0, 0.0, 6.0, 14.0, 1.6))

    solid_2d = base.difference(unary_union(holes))
    mesh = extrude_2d_to_mesh(solid_2d, 0.0, T_PLATE)

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_rounded_rect(msp, "01_OUTLINE_CUT", ox, oy, CHASSIS_W, CHASSIS_D, CHASSIS_CORNER_R)
        for sx in (-1, 1):
            for sy in (-1, 1):
                msp.add_circle((ox + sx * OUTER_HOLE_DX / 2, oy + sy * OUTER_HOLE_DY / 2), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
                msp.add_circle((ox + sx * PCB_HOLE_DX / 2, oy + sy * PCB_HOLE_DY / 2), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        for mx, my in n20_mounts:
            msp.add_circle((ox + mx, oy + my), 1.25, dxfattribs={"layer": "02_THRU_HOLES"})
        for cx, cy in caster_holes:
            msp.add_circle((ox + cx, oy + cy), 1.60, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox, oy), 6.0, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox - 26.0, oy, 6.0, 14.0, 1.6)
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox + 26.0, oy, 6.0, 14.0, 1.6)

    return Part2DSpec("CNC_01", "底盘底板 BottomPlate", "6061铝 / POM", T_PLATE, (CHASSIS_W, CHASSIS_D), mesh, draw_2d,
                      "通孔Ø3.2(8x M3)+N20支架孔Ø2.5(4x)+万向轮Ø3.2(4x)+过线孔")


def build_part_02_midframe() -> Part2DSpec:
    """CNC_02: 三明治中框 (108 x 94 x 20mm)，含左侧 USB-C/DC 避让槽与右侧 Wi-Fi 天线开放缺口"""
    outer = rounded_rect_poly(0, 0, CHASSIS_W, CHASSIS_D, CHASSIS_CORNER_R)
    inner = rounded_rect_poly(0, 0, CAVITY_W, CAVITY_D, CAVITY_CORNER_R)
    frame = outer.difference(inner)

    cuts = []
    # 左侧 (-X) USB-C 与 DC-005 避让口（直接切穿中框左壁，也可局部铣半深槽；此处做全穿通 U 槽，2.5D 单面一次铣完）
    usbc_slot = rounded_rect_poly(-50.5, USB_C_Y, 12.0, 13.0, 1.6)
    dc005_slot = rounded_rect_poly(-50.5, DC005_Y, 12.0, 13.0, 1.6)
    # 右侧 (+X) Wi-Fi 天线开放缺口（Y ∈ [-15, +14]，X ∈ [+45, +56]）
    wifi_gap = rounded_rect_poly(+50.5, -0.5, 12.0, 29.0, 1.6)
    cuts.extend([usbc_slot, dc005_slot, wifi_gap])

    # 四角 M3 通孔 (99 x 85)
    for sx in (-1, 1):
        for sy in (-1, 1):
            cuts.append(circle_poly(sx * OUTER_HOLE_DX / 2, sy * OUTER_HOLE_DY / 2, M3_THRU_D))

    solid_2d = frame.difference(unary_union(cuts))
    mesh = extrude_2d_to_mesh(solid_2d, 0.0, T_MIDFRAME)

    def draw_2d(msp, ox: float, oy: float) -> None:
        # 外轮廓因包含左/右 U 型缺口，直接输出精确合并外环 + 内腔环
        outer_with_slots = outer.difference(unary_union([usbc_slot, dc005_slot, wifi_gap]))
        add_dxf_poly_outline(msp, "01_OUTLINE_CUT", shapely.affinity.translate(outer_with_slots, ox, oy))
        add_dxf_rounded_rect(msp, "01_OUTLINE_CUT", ox, oy, CAVITY_W, CAVITY_D, CAVITY_CORNER_R)
        for sx in (-1, 1):
            for sy in (-1, 1):
                msp.add_circle((ox + sx * OUTER_HOLE_DX / 2, oy + sy * OUTER_HOLE_DY / 2), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        # 标注 Wi-Fi 天线保护区域（参考层）
        add_dxf_rounded_rect(msp, "05_REF_KEEP_OUT", ox + (ANT_X_MIN + ANT_X_MAX) / 2, oy + (ANT_Y_MIN + ANT_Y_MAX) / 2,
                             ANT_X_MAX - ANT_X_MIN, ANT_Y_MAX - ANT_Y_MIN, 1.0)

    return Part2DSpec("CNC_02", "三明治中框 MidFrame", "6061铝 / POM", T_MIDFRAME, (CHASSIS_W, CHASSIS_D), mesh, draw_2d,
                      "左开USB-C/DC005槽+右开29mm天线口(R1.6适配Ø3刀); 另于前后端面X=±42/Z=10攻4xM3顶丝")


def build_part_03_front_panel() -> Part2DSpec:
    """CNC_03: 胸前交互面板 (108 x 68.6 x 3mm)，嵌入 9 位圆形 WS2812B 灯环与声学出音槽"""
    w, h = CHASSIS_W, PANEL_H
    base = rounded_rect_poly(0, 0, w, h, 5.0)

    # 螺丝孔：对应中框及底座支撑
    screw_pts = [(-42.0, -24.0), (+42.0, -24.0), (-42.0, +24.0), (+42.0, +24.0)]
    thru_holes = [circle_poly(sx, sy, M3_THRU_D) for sx, sy in screw_pts]

    # 下方 3020 喇叭出音长槽（3 条平行跑道槽，Y = -20, -25）
    acoustics = [
        rounded_rect_poly(0.0, -20.0, 32.0, 3.2, 1.6),
        rounded_rect_poly(0.0, -26.0, 24.0, 3.2, 1.6),
        # 顶部偏左 INMP441 麦克风收音孔
        circle_poly(-30.0, +22.0, 3.5),
    ]
    # 9 位圆形 WS2812 灯环（居中 X=0, Y=+4.0）：背面 1.5mm 深环槽 (OD32.5, ID17.5) + 正面透光内环窗口 (OD28.0, ID20.0? 磨砂亚克力可仅铣背面沉台不清穿，若用POM则开6段或整圈Window；此处给背沉台1.5mm + 中心Ø16mm装饰透声窗)
    ring_center_y = +4.0
    ring_pocket = circle_poly(0.0, ring_center_y, 32.5).difference(circle_poly(0.0, ring_center_y, 17.5))
    center_port = circle_poly(0.0, ring_center_y, 14.0)

    layer_front = base.difference(unary_union(thru_holes + acoustics + [center_port]))
    layer_back_cut = layer_front.difference(ring_pocket)

    # 3D 组合：前面完整透光层 1.5mm + 背面带灯环沉槽层 1.5mm
    mesh = merge_meshes([
        extrude_2d_to_mesh(layer_back_cut, 0.0, 1.5),
        extrude_2d_to_mesh(layer_front, 1.5, T_PLATE),
    ])

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_rounded_rect(msp, "01_OUTLINE_CUT", ox, oy, w, h, 5.0)
        for sx, sy in screw_pts:
            msp.add_circle((ox + sx, oy + sy), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox, oy - 20.0, 32.0, 3.2, 1.6)
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox, oy - 26.0, 24.0, 3.2, 1.6)
        msp.add_circle((ox - 30.0, oy + 22.0), 1.75, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox, oy + ring_center_y), 7.0, dxfattribs={"layer": "02_THRU_HOLES"})
        # 背面 9 位灯环沉槽（深度 1.5mm）
        msp.add_circle((ox, oy + ring_center_y), 32.5 / 2, dxfattribs={"layer": "03_POCKET_RECESS"})
        msp.add_circle((ox, oy + ring_center_y), 17.5 / 2, dxfattribs={"layer": "03_POCKET_RECESS"})

    return Part2DSpec("CNC_03", "前面板 FrontPanel", "3mm磨砂亚克力(推荐)", T_PLATE, (w, h), mesh, draw_2d,
                      "背铣Ø32.5/17.5深1.5mm灯环沉槽(透光不漏灯珠)+中孔Ø14+出音槽+麦克风孔Ø3.5")


def build_part_04_back_plate() -> Part2DSpec:
    """CNC_04: 后盖非金属透波板 (108 x 68.6 x 3mm)，含散热百叶槽与 KCD11 船型开关孔"""
    w, h = CHASSIS_W, PANEL_H
    base = rounded_rect_poly(0, 0, w, h, 5.0)
    screw_pts = [(-42.0, -24.0), (+42.0, -24.0), (-42.0, +24.0), (+42.0, +24.0)]
    holes = [circle_poly(sx, sy, M3_THRU_D) for sx, sy in screw_pts]

    # KCD11 船型电源总开关 (15.2 x 10.2 mm, R1.55) 位于右下方便手按
    kcd_pos = (+24.0, -18.0)
    holes.append(rounded_rect_poly(kcd_pos[0], kcd_pos[1], 15.2, 10.2, 1.55))

    # 5 条散热百叶槽
    vent_xs = [-24.0, -14.0, -4.0, +6.0, +16.0]
    for vx in vent_xs:
        holes.append(rounded_rect_poly(vx, +6.0, 3.4, 28.0, 1.6))

    solid_2d = base.difference(unary_union(holes))
    mesh = extrude_2d_to_mesh(solid_2d, 0.0, T_PLATE)

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_rounded_rect(msp, "01_OUTLINE_CUT", ox, oy, w, h, 5.0)
        for sx, sy in screw_pts:
            msp.add_circle((ox + sx, oy + sy), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox + kcd_pos[0], oy + kcd_pos[1], 15.2, 10.2, 1.55)
        for vx in vent_xs:
            add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox + vx, oy + 6.0, 3.4, 28.0, 1.6)

    return Part2DSpec("CNC_04", "后盖透波板 BackPlate", "3mm POM/亚克力(严禁金属)", T_PLATE, (w, h), mesh, draw_2d,
                      "非金属防屏蔽Wi-Fi+5条散热槽+右下KCD11船型开关(15.2x10.2mm)")


def build_part_05_top_deck() -> Part2DSpec:
    """CNC_05: 顶层云台托板 (108 x 94 x 3mm)，右开 Wi-Fi 天线避让缺口 + MG90S 舵机槽 + EC11/SW1/2 孔"""
    base = rounded_rect_poly(0, 0, CHASSIS_W, CHASSIS_D, CHASSIS_CORNER_R)
    # 右侧天线正上方切空 (X ∈ [24.6, 56.0], Y ∈ [-14.0, +14.0])
    wifi_notch = rounded_rect_poly(+40.5, 0.0, 31.8, 28.0, 2.0)
    deck_outer = base.difference(wifi_notch)

    holes = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            holes.append(circle_poly(sx * OUTER_HOLE_DX / 2, sy * OUTER_HOLE_DY / 2, M3_THRU_D))
            holes.append(circle_poly(sx * PCB_HOLE_DX / 2, sy * PCB_HOLE_DY / 2, M3_THRU_D))

    # MG90S 水平云台舵机槽 (位于 (0, +12.0)，与过线孔保持 >=5mm 实体桥接)
    servo_y = +12.0
    holes.append(rounded_rect_poly(0.0, servo_y, SERVO_SLOT_W, SERVO_SLOT_L, 1.6))
    holes.append(circle_poly(0.0, servo_y - SERVO_MOUNT_SPAN / 2, 2.2))
    holes.append(circle_poly(0.0, servo_y + SERVO_MOUNT_SPAN / 2, 2.2))

    # 云台硅胶线穿线过孔 (0, -12.0)
    holes.append(circle_poly(0.0, -12.0, 10.0))

    # EC11 轴孔与 SW1/SW2 延长帽孔（与 PCB v2.0 精确对齐）
    holes.append(circle_poly(EC11_POS[0], EC11_POS[1], 7.5))
    holes.append(circle_poly(SW1_POS[0], SW1_POS[1], 8.0))
    holes.append(circle_poly(SW2_POS[0], SW2_POS[1], 8.0))

    solid_2d = deck_outer.difference(unary_union(holes))
    mesh = extrude_2d_to_mesh(solid_2d, 0.0, T_PLATE)

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_poly_outline(msp, "01_OUTLINE_CUT", shapely.affinity.translate(deck_outer, ox, oy))
        for sx in (-1, 1):
            for sy in (-1, 1):
                msp.add_circle((ox + sx * OUTER_HOLE_DX / 2, oy + sy * OUTER_HOLE_DY / 2), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
                msp.add_circle((ox + sx * PCB_HOLE_DX / 2, oy + sy * PCB_HOLE_DY / 2), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox, oy + servo_y, SERVO_SLOT_W, SERVO_SLOT_L, 1.6)
        msp.add_circle((ox, oy + servo_y - SERVO_MOUNT_SPAN / 2), 1.1, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox, oy + servo_y + SERVO_MOUNT_SPAN / 2), 1.1, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox, oy - 12.0), 5.0, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox + EC11_POS[0], oy + EC11_POS[1]), 3.75, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox + SW1_POS[0], oy + SW1_POS[1]), 4.0, dxfattribs={"layer": "02_THRU_HOLES"})
        msp.add_circle((ox + SW2_POS[0], oy + SW2_POS[1]), 4.0, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "05_REF_KEEP_OUT", ox + (ANT_X_MIN + ANT_X_MAX) / 2, oy + (ANT_Y_MIN + ANT_Y_MAX) / 2,
                             ANT_X_MAX - ANT_X_MIN, ANT_Y_MAX - ANT_Y_MIN, 1.0)

    return Part2DSpec("CNC_05", "顶层云台托板 TopDeck", "3mm POM / 6061铝", T_PLATE, (CHASSIS_W, CHASSIS_D), mesh, draw_2d,
                      "右开Wi-Fi天窗+MG90S水平舵机槽(12.6x23.2)+28AWG走线孔Ø10+EC11/SW1/SW2精确对齐孔")


def build_part_06_head_bezel() -> Part2DSpec:
    """CNC_06: 猫耳头壳前框 (4mm)，完美匹配上传的 1.54" ST7789 官方图纸 + 第 4 步 OV2640 镜头孔"""
    outer = cat_head_outer_poly()

    # 通孔特征：4x 外合盖螺丝 + 4x 屏幕 M3 定位孔 + 正面 A.A 可视窗 + 上方 OV2640 镜头窗
    shell_screws = [
        (-HEAD_SCREW_X, HEAD_SCREW_Y_BOT), (+HEAD_SCREW_X, HEAD_SCREW_Y_BOT),
        (-HEAD_SCREW_X, HEAD_SCREW_Y_TOP), (+HEAD_SCREW_X, HEAD_SCREW_Y_TOP),
    ]
    lcd_screws = [
        (-LCD_HOLE_DX / 2, LCD_CENTER_Y_IN_HEAD - LCD_HOLE_DY / 2),
        (+LCD_HOLE_DX / 2, LCD_CENTER_Y_IN_HEAD - LCD_HOLE_DY / 2),
        (-LCD_HOLE_DX / 2, LCD_CENTER_Y_IN_HEAD + LCD_HOLE_DY / 2),
        (+LCD_HOLE_DX / 2, LCD_CENTER_Y_IN_HEAD + LCD_HOLE_DY / 2),
    ]
    aa_win = rounded_rect_poly(0.0, LCD_CENTER_Y_IN_HEAD + LCD_AA_DY, 28.20, 28.20, 1.60)
    cam_win = circle_poly(0.0, CAM_Y_IN_HEAD, CAM_LENS_D)

    thru_list = (
        [circle_poly(x, y, M3_THRU_D) for x, y in shell_screws]
        + [circle_poly(x, y, 2.5) for x, y in lcd_screws]   # M3 攻牙底孔 Ø2.5
        + [aa_win, cam_win]
    )
    thru_union = unary_union(thru_list)

    # 背面沉台 1：PCB 槽 (32.50 x 44.20，深 1.60mm，Z ∈ [0, 1.60]) + 四角狗骨头清角 + 顶部排针避让槽
    r_dog = DOGBONE_D / 2.0
    dog_off = r_dog / math.sqrt(2.0) * 0.72
    pcb_rect = Polygon([
        (-32.50 / 2, LCD_CENTER_Y_IN_HEAD - 44.20 / 2),
        (+32.50 / 2, LCD_CENTER_Y_IN_HEAD - 44.20 / 2),
        (+32.50 / 2, LCD_CENTER_Y_IN_HEAD + 44.20 / 2),
        (-32.50 / 2, LCD_CENTER_Y_IN_HEAD + 44.20 / 2),
    ])
    dogs = [
        Point(sx * (32.50 / 2 - dog_off), LCD_CENTER_Y_IN_HEAD + sy * (44.20 / 2 - dog_off)).buffer(r_dog, resolution=12)
        for sx in (-1, 1) for sy in (-1, 1)
    ]
    hdr_slot = rounded_rect_poly(0.0, LCD_CENTER_Y_IN_HEAD + 18.80, 20.0, 4.5, 1.6)
    pcb_pocket = unary_union([pcb_rect, *dogs, hdr_slot])

    # 背面沉台 2：LCD 玻璃/BL 槽 (32.00 x 32.40，总深 2.70mm，Z ∈ [0, 2.70])
    glass_pocket = rounded_rect_poly(0.0, LCD_CENTER_Y_IN_HEAD + LCD_BL_DY, 32.00, 32.40, 1.60)

    layer_z0_16 = outer.difference(unary_union([thru_union, pcb_pocket, glass_pocket]))
    layer_z16_27 = outer.difference(unary_union([thru_union, glass_pocket]))
    layer_z27_40 = outer.difference(thru_union)

    mesh = merge_meshes([
        extrude_2d_to_mesh(layer_z0_16, 0.0, 1.60),
        extrude_2d_to_mesh(layer_z16_27, 1.60, 2.70),
        extrude_2d_to_mesh(layer_z27_40, 2.70, T_HEAD_BEZEL),
    ])

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_poly_outline(msp, "01_OUTLINE_CUT", shapely.affinity.translate(outer, ox, oy))
        # 正面可视窗 & 镜头孔 & 螺丝孔
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox, oy + LCD_CENTER_Y_IN_HEAD + LCD_AA_DY, 28.20, 28.20, 1.60)
        msp.add_circle((ox, oy + CAM_Y_IN_HEAD), CAM_LENS_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        for sx, sy in shell_screws:
            msp.add_circle((ox + sx, oy + sy), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        for lx, ly in lcd_screws:
            msp.add_circle((ox + lx, oy + ly), 1.25, dxfattribs={"layer": "02_THRU_HOLES"})
        # 背面两级沉槽 + 狗骨头清角
        add_dxf_rect_with_dogbones(msp, "03_POCKET_RECESS", ox, oy + LCD_CENTER_Y_IN_HEAD, 32.50, 44.20, DOGBONE_D)
        add_dxf_rounded_rect(msp, "03_POCKET_RECESS", ox, oy + LCD_CENTER_Y_IN_HEAD + LCD_BL_DY, 32.00, 32.40, 1.60)
        add_dxf_rounded_rect(msp, "03_POCKET_RECESS", ox, oy + LCD_CENTER_Y_IN_HEAD + 18.80, 20.0, 4.5, 1.6)

    return Part2DSpec("CNC_06", "猫耳头壳前框 HeadBezel", "4mm POM(白/黑)", T_HEAD_BEZEL, (HEAD_W + 4.0, HEAD_TOTAL_H), mesh, draw_2d,
                      "1.54寸屏28.2x28.2可视窗+背两级沉槽(1.6/2.7mm)+Ø3.2狗骨头清角+26.95x38.65四孔+Ø10镜头窗")


def build_part_07_head_back() -> Part2DSpec:
    """CNC_07: 猫耳头壳后盖 (3mm)，与前框同外廓与 4 孔对齐，背面带云台支架孔与 28AWG 走线槽"""
    outer = cat_head_outer_poly()
    shell_screws = [
        (-HEAD_SCREW_X, HEAD_SCREW_Y_BOT), (+HEAD_SCREW_X, HEAD_SCREW_Y_BOT),
        (-HEAD_SCREW_X, HEAD_SCREW_Y_TOP), (+HEAD_SCREW_X, HEAD_SCREW_Y_TOP),
    ]
    # 云台 Tilt 舵盘/支架 4x Ø2.2 螺丝孔（20 x 12 mm）
    gimbal_holes = [(-10.0, -10.0), (+10.0, -10.0), (-10.0, +2.0), (+10.0, +2.0)]
    holes = (
        [circle_poly(x, y, M3_THRU_D) for x, y in shell_screws]
        + [circle_poly(x, y, 2.2) for x, y in gimbal_holes]
        + [rounded_rect_poly(0.0, -24.0, 14.0, 6.0, 2.5)]  # 28AWG 硅胶线出线口
    )
    # 内部避让沉槽：给 OV2640 模组 & 屏幕背面排针留 1.5mm 深度
    cam_pocket = rounded_rect_poly(0.0, CAM_Y_IN_HEAD, 18.0, 18.0, 1.6)
    lcd_back_pocket = rounded_rect_poly(0.0, LCD_CENTER_Y_IN_HEAD, 30.0, 40.0, 1.6)

    layer_thru = outer.difference(unary_union(holes))
    layer_pocket = layer_thru.difference(unary_union([cam_pocket, lcd_back_pocket]))

    mesh = merge_meshes([
        extrude_2d_to_mesh(layer_thru, 0.0, 1.50),
        extrude_2d_to_mesh(layer_pocket, 1.50, T_PLATE),
    ])

    def draw_2d(msp, ox: float, oy: float) -> None:
        add_dxf_poly_outline(msp, "01_OUTLINE_CUT", shapely.affinity.translate(outer, ox, oy))
        for sx, sy in shell_screws:
            msp.add_circle((ox + sx, oy + sy), M3_THRU_D / 2, dxfattribs={"layer": "02_THRU_HOLES"})
        for gx, gy in gimbal_holes:
            msp.add_circle((ox + gx, oy + gy), 1.1, dxfattribs={"layer": "02_THRU_HOLES"})
        add_dxf_rounded_rect(msp, "02_THRU_HOLES", ox, oy - 24.0, 14.0, 6.0, 2.5)
        add_dxf_rounded_rect(msp, "03_POCKET_RECESS", ox, oy + CAM_Y_IN_HEAD, 18.0, 18.0, 1.6)
        add_dxf_rounded_rect(msp, "03_POCKET_RECESS", ox, oy + LCD_CENTER_Y_IN_HEAD, 30.0, 40.0, 1.6)

    return Part2DSpec("CNC_07", "猫耳头壳后盖 HeadBack", "3mm POM / 亚克力", T_PLATE, (HEAD_W + 4.0, HEAD_TOTAL_H), mesh, draw_2d,
                      "同轮廓4xM3对齐+云台安装孔(20x12mm)+28AWG出线口(14x6)+内避让沉槽深1.5mm")


# ============================================================================
# 六、第 1～4 步演进模型实体构造（用于 3D 分步装配 DXF + 完整 STL + 预览渲染）
# ============================================================================

def build_cylinder_mesh(cx: float, cy: float, z0: float, z1: float, d: float, res: int = 20) -> TriMesh:
    return extrude_2d_to_mesh(circle_poly(cx, cy, d, res=res), z0, z1)


def build_box_mesh(cx: float, cy: float, z0: float, z1: float, w: float, d: float, r: float = 0.0) -> TriMesh:
    return extrude_2d_to_mesh(rounded_rect_poly(cx, cy, w, d, r), z0, z1)


def build_assembly_meshes(parts: Sequence[Part2DSpec]) -> dict:
    """返回分步骤着色条目列表，每项为 (mesh_world, color_hex, dxf_aci_color, label)。"""
    p_by_code = {p.code: p for p in parts}

    # --- STEP 1: 核心电子模块 (主控板本体模块/屏/麦/功放/喇叭/EC11/灯环) ---
    step1 = []
    # ESP32-S3-N16R8 开发板 (横向放置于 J_S3_L/R 之间: 69.0 x 27.9 mm, 中心 X=+4.0, Y=-0.67)
    esp32_pcb = build_box_mesh(+4.0, -0.67, Z_PCB_TOP + 5.0, Z_PCB_TOP + 6.6, 69.0, 27.9, 1.2)
    esp32_shield = build_box_mesh(+16.0, -0.67, Z_PCB_TOP + 6.6, Z_PCB_TOP + 9.8, 25.5, 18.0, 0.5)
    esp32_ant = build_box_mesh(+34.5, -0.67, Z_PCB_TOP + 6.6, Z_PCB_TOP + 7.6, 8.0, 18.0, 0.3)  # 右端板载天线区
    # INMP441 麦克风 + MAX98357A + 3020 喇叭 + EC11 + SW1/SW2 + 9位灯环
    mic = build_cylinder_mesh(-14.0, +20.7, Z_PCB_TOP + 3.0, Z_PCB_TOP + 5.0, 14.0)
    amp = build_box_mesh(-26.2, -18.7, Z_PCB_TOP + 3.0, Z_PCB_TOP + 6.0, 18.0, 18.0, 1.0)
    spk = build_box_mesh(-26.0, -30.0, Z_BOT_TOP + 1.0, Z_BOT_TOP + 11.0, 30.0, 20.0, 2.0)
    ec11 = build_box_mesh(EC11_POS[0], EC11_POS[1], Z_PCB_TOP, Z_PCB_TOP + 7.0, 12.0, 12.0, 0.5)
    ec11_knob = build_cylinder_mesh(EC11_POS[0], EC11_POS[1], Z_PCB_TOP + 7.0, Z_TOPDECK_TOP + 10.0, 14.0)
    sw1 = build_box_mesh(SW1_POS[0], SW1_POS[1], Z_PCB_TOP, Z_PCB_TOP + 12.0, 7.0, 7.0, 0.5)
    sw2 = build_box_mesh(SW2_POS[0], SW2_POS[1], Z_PCB_TOP, Z_PCB_TOP + 12.0, 7.0, 7.0, 0.5)

    # 9位 WS2812B 圆形灯环（装在胸前 FrontPanel 背面沉槽内 Y = -46.0 .. -49.2）
    ring_2d = circle_poly(0.0, 0.0, LED_RING_OD).difference(circle_poly(0.0, 0.0, LED_RING_ID))
    ring_local = extrude_2d_to_mesh(ring_2d, 0.0, LED_RING_H)
    ring_world = ring_local.transformed(
        mat_translate(0.0, -CHASSIS_D / 2.0 + 1.5, PANEL_Z_CENTER + 4.0) @ mat_rotate_x(90.0)
    )

    # 1.54" ST7789 彩屏（精确按照金逸晨官方图纸尺寸，置于头部居中位置）
    lcd_pcb_2d = rounded_rect_poly(0.0, LCD_CENTER_Y_IN_HEAD, LCD_PCB_W, LCD_PCB_H, 0.5)
    lcd_pcb_local = extrude_2d_to_mesh(lcd_pcb_2d, 0.0, LCD_PCB_T)
    lcd_glass_local = build_box_mesh(0.0, LCD_CENTER_Y_IN_HEAD + LCD_BL_DY, LCD_PCB_T, LCD_PCB_T + LCD_GLASS_T, LCD_BL_W, LCD_BL_H, 0.2)
    lcd_aa_local = build_box_mesh(0.0, LCD_CENTER_Y_IN_HEAD + LCD_AA_DY, LCD_PCB_T + LCD_GLASS_T, LCD_PCB_T + LCD_GLASS_T + 0.3, LCD_AA_W, LCD_AA_H, 0.1)
    # 头部竖直姿态变换（屏幕面向 -Y）
    head_front_tf = mat_translate(0.0, HEAD_WORLD_Y - 3.5, HEAD_WORLD_Z) @ mat_rotate_x(90.0)
    lcd_pcb_world = lcd_pcb_local.transformed(head_front_tf)
    lcd_glass_world = lcd_glass_local.transformed(head_front_tf)
    lcd_aa_world = lcd_aa_local.transformed(head_front_tf)

    step1.extend([
        (esp32_pcb, "#2f5f98", 5, "ESP32-S3-N16R8"),
        (esp32_shield, "#aeb7c2", 9, "S3 Shield"),
        (esp32_ant, "#38b2ac", 4, "S3 Antenna Area"),
        (mic, "#5a67d8", 5, "INMP441 Mic"),
        (amp, "#9f7aea", 6, "MAX98357A Amp"),
        (spk, "#3d4452", 8, "3020 Speaker"),
        (ec11, "#2b6cb0", 5, "EC11 Encoder"),
        (ec11_knob, "#e2e8f0", 7, "EC11 Knob"),
        (sw1, "#f6ad55", 2, "SW1 Key"),
        (sw2, "#f6ad55", 2, "SW2 Key"),
        (ring_world, "#ff6ec7", 6, "9-LED WS2812B Ring"),
        (lcd_pcb_world, "#22543d", 3, "1.54 ST7789 PCB"),
        (lcd_glass_world, "#1a202c", 8, "1.54 LCD Glass"),
        (lcd_aa_world, "#63b3ed", 4, "1.54 Active Display 27.72x27.72"),
    ])

    # --- STEP 2: PCB v2.0 + 四角 M3 铜柱桌搭成品 ---
    step2 = []
    pcb_base = rounded_rect_poly(0.0, 0.0, PCB_W, PCB_H, 1.5)
    pcb_holes = unary_union([
        circle_poly(sx * PCB_HOLE_DX / 2, sy * PCB_HOLE_DY / 2, PCB_HOLE_D)
        for sx in (-1, 1) for sy in (-1, 1)
    ])
    pcb_mesh = extrude_2d_to_mesh(pcb_base.difference(pcb_holes), Z_PCB_BOT, Z_PCB_TOP)
    step2.append((pcb_mesh, "#1f8a4c", 3, "PCB v2.0 (90x75mm)"))

    # 上下 4 组 M3 铜柱 (下层 25mm + 上层 36mm)
    for sx in (-1, 1):
        for sy in (-1, 1):
            px, py = sx * PCB_HOLE_DX / 2, sy * PCB_HOLE_DY / 2
            step2.append((build_cylinder_mesh(px, py, Z_BOT_TOP, Z_PCB_BOT, 5.5, res=6), "#d69e2e", 2, "M3 Lower Standoff"))
            step2.append((build_cylinder_mesh(px, py, Z_PCB_TOP, Z_TOPDECK_BOT, 5.5, res=6), "#d69e2e", 2, "M3 Upper Standoff"))
    # 左边 USB-C & DC-005 实体占位
    step2.append((build_box_mesh(-41.0, USB_C_Y, Z_PCB_TOP, Z_PCB_TOP + 3.4, 8.0, 9.0, 0.5), "#cbd5e0", 9, "USB-C"))
    step2.append((build_box_mesh(-37.0, DC005_Y, Z_PCB_TOP, Z_PCB_TOP + 10.5, 14.0, 9.0, 0.5), "#2d3748", 8, "DC-005 Jack"))

    # --- STEP 3: 隐藏轮移动底盘 + 2S 18650 电池 + 双 MG90S 舵机云台 ---
    step3 = []
    # CNC_01 底盘底板 (Z = -3 .. 0) & CNC_05 顶层云台托板 (Z = 62.6 .. 65.6)
    step3.append((p_by_code["CNC_01"].mesh_local.transformed(mat_translate(0, 0, Z_BOT_BOT)), "#64748b", 9, "CNC_01 BottomPlate"))
    step3.append((p_by_code["CNC_05"].mesh_local.transformed(mat_translate(0, 0, Z_TOPDECK_BOT)), "#94a3b8", 9, "CNC_05 TopDeck"))

    # 2S 18650 电池组 (77 x 41 x 21.5mm，放 Z = 0.5 .. 22.0)
    step3.append((build_box_mesh(0.0, 0.0, 0.5, 0.5 + BAT_H, BAT_L, BAT_W, 2.0), "#2b6cb0", 5, "2S 18650 Battery Pack"))
    # PCA9685 + TB6612 驱动板 (在电池旁)
    step3.append((build_box_mesh(0.0, +30.0, 1.0, 5.0, 62.0, 16.0, 1.0), "#3182ce", 4, "PCA9685+TB6612"))

    # 2x N20 电机 + Ø34x12mm 软胶轮（轮心 Z = -18.0，底缘 Z = -35.0，轮外侧 X = ±48mm < 54mm）
    wheel_local = build_cylinder_mesh(0.0, 0.0, -WHEEL_W / 2, WHEEL_W / 2, WHEEL_D, res=24)
    wheel_rot = np.array([[0, 0, 1, 0], [0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 0, 1]], dtype=np.float64)
    for sx in (-1, 1):
        wx = sx * (WHEEL_TRACK / 2.0 - WHEEL_W / 2.0)  # ±42mm
        step3.append((wheel_local.transformed(mat_translate(wx, 0.0, -18.0) @ wheel_rot), "#1a202c", 8, "N20 Rubber Wheel"))
        step3.append((build_box_mesh(sx * 24.0, 0.0, -24.0, -12.0, 24.0, 12.0, 0.5), "#ecc94b", 2, "N20 Gear Motor"))
    # 前后静音万向球轮 (Y = ±36, Z = -35 .. -3)
    for sy in (-1, 1):
        step3.append((build_cylinder_mesh(0.0, sy * 36.0, -23.0, Z_BOT_BOT, 18.0), "#a0aec0", 9, "Caster Housing"))
        step3.append((build_cylinder_mesh(0.0, sy * 36.0, -35.0, -23.0, 12.0), "#e2e8f0", 7, "Caster Ball"))

    # 双 MG90S 180° 云台（Pan 舵机在 TopDeck 上，Tilt 舵机托起头壳）
    step3.append((build_box_mesh(0.0, HEAD_WORLD_Y, Z_TOPDECK_TOP - 18.0, Z_TOPDECK_TOP + 5.0, SERVO_SLOT_W - 0.4, SERVO_SLOT_L - 0.4, 0.5), "#ed8936", 30, "MG90S Pan Servo"))
    step3.append((build_box_mesh(0.0, HEAD_WORLD_Y, Z_TOPDECK_TOP + 5.0, Z_TOPDECK_TOP + 24.0, 26.0, 22.0, 1.0), "#4a5568", 8, "2-DOF Gimbal U-Bracket"))
    step3.append((build_box_mesh(0.0, HEAD_WORLD_Y + 4.0, Z_TOPDECK_TOP + 18.0, Z_TOPDECK_TOP + 30.0, 22.8, 12.2, 0.5), "#ed8936", 30, "MG90S Tilt Servo"))

    # --- STEP 4: 全 CNC 外壳 + 猫耳头壳 + OV2640 离线视觉板 ---
    step4 = []
    # CNC_02 三明治中框 (Z = 25 .. 45)
    step4.append((p_by_code["CNC_02"].mesh_local.transformed(mat_translate(0, 0, Z_PCB_BOT)), "#cbd5e1", 7, "CNC_02 MidFrame"))
    # CNC_03 胸前前面板 (垂直贴齐中框前缘 Y = -50 .. -47)
    front_tf = mat_translate(0.0, -CHASSIS_D / 2.0, PANEL_Z_CENTER) @ mat_rotate_x(90.0)
    step4.append((p_by_code["CNC_03"].mesh_local.transformed(front_tf), "#e0f2fe", 4, "CNC_03 FrontPanel (Acrylic)"))
    # CNC_04 后盖透波板 (垂直贴齐中框后缘 Y = +47 .. +50)
    back_tf = mat_translate(0.0, +CHASSIS_D / 2.0 + T_PLATE, PANEL_Z_CENTER) @ mat_rotate_x(90.0)
    step4.append((p_by_code["CNC_04"].mesh_local.transformed(back_tf), "#2d3748", 8, "CNC_04 BackPlate (POM)"))

    # CNC_06 猫耳头壳前框 + CNC_07 后盖（合抱 1.54" 彩屏）
    bezel_tf = mat_translate(0.0, HEAD_WORLD_Y - 3.5, HEAD_WORLD_Z) @ mat_rotate_x(90.0)
    hback_tf = mat_translate(0.0, HEAD_WORLD_Y + 0.5, HEAD_WORLD_Z) @ mat_rotate_x(90.0)
    step4.append((p_by_code["CNC_06"].mesh_local.transformed(bezel_tf), "#f8fafc", 7, "CNC_06 CatEar HeadBezel"))
    step4.append((p_by_code["CNC_07"].mesh_local.transformed(hback_tf), "#cbd5e1", 9, "CNC_07 CatEar HeadBack"))

    # OV2640 摄像头模组（处于头壳前额镜头孔后方）
    cam_local = build_box_mesh(0.0, CAM_Y_IN_HEAD, -1.0, 3.0, CAM_MOD_SIZE, CAM_MOD_SIZE, 0.5)
    lens_local = build_cylinder_mesh(0.0, CAM_Y_IN_HEAD, 2.0, 5.2, 8.5)
    step4.append((cam_local.transformed(bezel_tf), "#1e293b", 8, "ESP32-S3-CAM Module"))
    step4.append((lens_local.transformed(bezel_tf), "#0f172a", 1, "OV2640 Lens"))

    return {
        "STEP1": step1,
        "STEP2": step2,
        "STEP3": step3,
        "STEP4": step4,
    }


# ============================================================================
# 七、DXF 与视觉预览导出函数
# ============================================================================

def setup_dxf_styles_and_layers(doc, layer_defs: Sequence[Tuple[str, int]]) -> None:
    """配置 DXF 中文字体样式（防 AutoCAD 中文乱码）并初始化图层。"""
    if "CN_STYLE" not in doc.styles:
        doc.styles.add("CN_STYLE", font="msyh.ttc")
    for name, color in layer_defs:
        if name not in doc.layers:
            doc.layers.add(name, color=color)
        else:
            doc.layers.get(name).color = color


def export_3d_layered_dxf(out_path: Path, asm: dict) -> None:
    """导出 AutoCAD 2026 可直接分图层开关查看的 3D 总装 DXF。"""
    doc = ezdxf.new("R2010", setup=True)
    doc.units = enums.InsertUnits.Millimeters
    setup_dxf_styles_and_layers(doc, [
        ("STEP1_CORE_MODULES", 5),
        ("STEP2_PCB_STANDOFF_DESK", 3),
        ("STEP3_MOBILE_CHASSIS_GIMBAL", 2),
        ("STEP4_CNC_SHELL_AND_CAM", 7),
        ("REF_WIFI_ANTENNA_KEEPOUT", 1),
        ("DIM_LABELS", 4),
    ])
    msp = doc.modelspace()

    layer_map = {
        "STEP1": "STEP1_CORE_MODULES",
        "STEP2": "STEP2_PCB_STANDOFF_DESK",
        "STEP3": "STEP3_MOBILE_CHASSIS_GIMBAL",
        "STEP4": "STEP4_CNC_SHELL_AND_CAM",
    }
    for key, items in asm.items():
        layer = layer_map[key]
        for mesh, _hex, aci, _label in items:
            add_mesh_to_dxf(msp, layer, mesh, color=aci)

    # 添加 Wi-Fi 天线净空区参考框（位于 PCB 顶面）
    ant_box = build_box_mesh(
        (ANT_X_MIN + ANT_X_MAX) / 2, (ANT_Y_MIN + ANT_Y_MAX) / 2,
        Z_PCB_TOP, Z_PCB_TOP + 22.0,
        ANT_X_MAX - ANT_X_MIN, ANT_Y_MAX - ANT_Y_MIN, 0.5
    )
    add_mesh_to_dxf(msp, "REF_WIFI_ANTENNA_KEEPOUT", ant_box, color=1)

    # 地面参考网格线与中文图例
    add_dxf_rounded_rect(msp, "DIM_LABELS", 0, 0, 140.0, 140.0, 2.0)
    msp.add_text(
        "ESP32-S3 猫娘机器人 第1~4步分图层 3D 总装 (单位:mm | 开关STEP1~4图层即可预览各阶段成品)",
        height=3.8,
        dxfattribs={"layer": "DIM_LABELS", "style": "CN_STYLE", "insert": (-70.0, -82.0, 0.0)},
    )
    doc.saveas(out_path)


def export_2d_cnc_dxfs(root_dir: Path, parts: Sequence[Part2DSpec]) -> None:
    """导出 7 个单件 CNC DXF 及合并总排料图 DXF。"""
    cnc_layers = [
        ("01_OUTLINE_CUT", 7),      # 白色：外形通切
        ("02_THRU_HOLES", 3),       # 绿色：内部通孔与通槽
        ("03_POCKET_RECESS", 1),    # 红色：盲槽/沉台/狗骨头清角
        ("04_DIM_ANNOTATIONS", 4),  # 青色：中文注释与尺寸工艺参数
        ("05_REF_KEEP_OUT", 6),     # 洋红：Wi-Fi天线净空等参考线（不加工）
    ]

    # 1. 单个零件 DXF
    parts_dir = root_dir / "parts_dxf"
    for p in parts:
        doc = ezdxf.new("R2010", setup=True)
        doc.units = enums.InsertUnits.Millimeters
        setup_dxf_styles_and_layers(doc, cnc_layers)
        msp = doc.modelspace()
        p.draw_dxf_fn(msp, 0.0, 0.0)
        msp.add_text(
            f"{p.code} {p.title} | 材料:{p.material} | 厚:{p.thickness}mm | 刀径<=Ø{TOOL_D}mm",
            height=2.6,
            dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (-p.outline_bbox[0] / 2, -p.outline_bbox[1] / 2 - 7.0)},
        )
        msp.add_text(
            p.notes,
            height=2.1,
            dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (-p.outline_bbox[0] / 2, -p.outline_bbox[1] / 2 - 11.5)},
        )
        safe_name = f"{p.code}_{p.title.split()[-1]}_{p.thickness:.0f}mm.dxf"
        doc.saveas(parts_dir / safe_name)

    # 2. 合并排料总图 (4 列 x 2 行网格，保证间距充裕零重叠)
    sheet_doc = ezdxf.new("R2010", setup=True)
    sheet_doc.units = enums.InsertUnits.Millimeters
    setup_dxf_styles_and_layers(sheet_doc, cnc_layers)
    smsp = sheet_doc.modelspace()

    cell_w, cell_h = 158.0, 128.0
    cols = 4
    for idx, p in enumerate(parts):
        col = idx % cols
        row = idx // cols
        ox = col * cell_w + cell_w / 2.0
        oy = (1 - row) * cell_h + cell_h / 2.0 + 14.0
        p.draw_dxf_fn(smsp, ox, oy)
        smsp.add_text(
            f"{p.code} {p.title} ({p.material}, T={p.thickness:.1f}mm)",
            height=2.5,
            dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (ox - 62.0, oy - 54.0)},
        )
        # 自动折行短备注，防止相邻列文字交叉
        note_line1 = p.notes[:34]
        note_line2 = p.notes[34:]
        smsp.add_text(
            note_line1,
            height=1.9,
            dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (ox - 62.0, oy - 58.2)},
        )
        if note_line2:
            smsp.add_text(
                note_line2,
                height=1.9,
                dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (ox - 62.0, oy - 61.5)},
            )

    # 外框图签
    add_dxf_rounded_rect(smsp, "04_DIM_ANNOTATIONS", cols * cell_w / 2.0, cell_h + 5.0, cols * cell_w + 10.0, 2 * cell_h + 24.0, 2.0)
    smsp.add_text(
        "ESP32-S3 猫娘伴侣 CNC 2.5D 排料总图 | 单位:mm | 推荐最小平底刀:Ø3.0mm | 绿=通孔/槽 红=盲槽沉台 白=外切 紫=参考线(勿切)",
        height=3.5,
        dxfattribs={"layer": "04_DIM_ANNOTATIONS", "style": "CN_STYLE", "insert": (8.0, 2 * cell_h + 10.0)},
    )
    sheet_doc.saveas(root_dir / "ESP32猫娘伴侣_CNC加工2D排料总图.dxf")


def render_2d_preview(sheet_dxf_path: Path, png_path: Path) -> None:
    """读取生成的 2D 排料总图 DXF 并渲染为高清晰核验 PNG。"""
    doc = ezdxf.readfile(sheet_dxf_path)
    msp = doc.modelspace()

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    fig, ax = plt.subplots(figsize=(15, 9), dpi=160)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")

    color_map = {
        "01_OUTLINE_CUT": ("#f8fafc", 1.5, "-"),
        "02_THRU_HOLES": ("#4ade80", 1.2, "-"),
        "03_POCKET_RECESS": ("#fb7185", 1.2, "--"),
        "04_DIM_ANNOTATIONS": ("#38bdf8", 0.9, ":"),
        "05_REF_KEEP_OUT": ("#e879f9", 1.0, "-."),
    }

    for ent in msp:
        layer = ent.dxf.layer
        col, lw, ls = color_map.get(layer, ("#94a3b8", 1.0, "-"))
        dxftype = ent.dxftype()
        if dxftype == "LWPOLYLINE":
            pts = list(ezdxf_path.make_path(ent).flattening(0.15))
            if len(pts) >= 2:
                xs = [p.x for p in pts] + ([pts[0].x] if ent.closed else [])
                ys = [p.y for p in pts] + ([pts[0].y] if ent.closed else [])
                ax.plot(xs, ys, color=col, linewidth=lw, linestyle=ls)
        elif dxftype == "CIRCLE":
            c = ent.dxf.center
            ax.add_patch(MplCircle((c.x, c.y), ent.dxf.radius, fill=False, edgecolor=col, linewidth=lw, linestyle=ls))
        elif dxftype == "TEXT":
            ins = ent.dxf.insert
            txt = ent.dxf.text
            fsz = 7.5 if ent.dxf.height >= 3.0 else (6.3 if ent.dxf.height >= 2.4 else 5.2)
            ax.text(ins.x, ins.y, txt, color=col, fontsize=fsz, va="bottom", ha="left")

    ax.set_aspect("equal", "box")
    ax.autoscale()
    ax.grid(True, color="#1e293b", linewidth=0.5, linestyle="--")
    ax.tick_params(colors="#64748b", labelsize=8)
    ax.set_xlabel("X (mm)", color="#94a3b8", fontsize=9)
    ax.set_ylabel("Y (mm)", color="#94a3b8", fontsize=9)
    ax.set_title("ESP32-S3 猫娘伴侣 — 2.5D CNC 排料总图核验 (白=外形 | 绿=通孔/槽 | 红=盲槽沉台 | 紫=天线净空)",
                 color="#f1f5f9", fontsize=11, pad=10)
    plt.tight_layout()
    fig.savefig(png_path, dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)


def render_3d_steps_preview(asm: dict, png_path: Path) -> None:
    """绘制 2x2 四格 3D 预览，展示第 1 -> 第 2 -> 第 3 -> 第 4 步逐级成品外观。"""
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    stages = [
        ("第 1 步：核心电子模块到位", ["STEP1"]),
        ("第 2 步：PCB v2.0 + M3 铜柱桌搭", ["STEP1", "STEP2"]),
        ("第 3 步：隐藏轮移动底盘 + 双舵机云台", ["STEP1", "STEP2", "STEP3"]),
        ("第 4 步：全 CNC 外壳 + 猫耳头壳 + OV2640 视觉", ["STEP1", "STEP2", "STEP3", "STEP4"]),
    ]

    fig = plt.figure(figsize=(14, 11), dpi=150)
    fig.patch.set_facecolor("#0b1120")

    for idx, (title, keys) in enumerate(stages, start=1):
        ax = fig.add_subplot(2, 2, idx, projection="3d")
        ax.set_facecolor("#0f172a")
        all_pts = []
        for k in keys:
            for mesh, hex_col, _aci, _lbl in asm[k]:
                tris = mesh.vertices[mesh.faces]
                poly3d = Poly3DCollection(tris, facecolors=hex_col, edgecolors=hex_col, linewidths=0.05, shade=True, alpha=0.93)
                ax.add_collection3d(poly3d)
                all_pts.append(mesh.vertices)

        pts = np.vstack(all_pts)
        # 使用固定统一尺度方便对比体积增长
        mid = (pts.min(axis=0) + pts.max(axis=0)) / 2.0
        span = 95.0
        ax.set_xlim(mid[0] - span, mid[0] + span)
        ax.set_ylim(mid[1] - span, mid[1] + span)
        ax.set_zlim(-40.0, 150.0)
        ax.view_init(elev=22, azim=-125)
        ax.set_title(title, color="#f8fafc", fontsize=10.5, pad=6)
        ax.set_xlabel("X", color="#64748b", fontsize=8)
        ax.set_ylabel("Y", color="#64748b", fontsize=8)
        ax.set_zlabel("Z", color="#64748b", fontsize=8)
        ax.tick_params(colors="#64748b", labelsize=7)
        for pane in (ax.xaxis.pane, ax.yaxis.pane, ax.zaxis.pane):
            pane.set_facecolor((0.06, 0.09, 0.16, 0.6))
            pane.set_edgecolor("#1e293b")

    fig.suptitle("ESP32-S3 猫娘移动机器人 — 第 1 至第 4 步 3D 演进预览", color="#f472b6", fontsize=13.5, y=0.98)
    plt.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(png_path, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)


# ============================================================================
# 八、主流程
# ============================================================================

def main() -> None:
    verify_design_constraints()
    print("[1/5] 尺寸与干涉校验全部通过。")

    root_dir = Path(__file__).resolve().parent
    (root_dir / "parts_dxf").mkdir(parents=True, exist_ok=True)
    (root_dir / "parts_stl").mkdir(parents=True, exist_ok=True)

    parts: List[Part2DSpec] = [
        build_part_01_bottom_plate(),
        build_part_02_midframe(),
        build_part_03_front_panel(),
        build_part_04_back_plate(),
        build_part_05_top_deck(),
        build_part_06_head_bezel(),
        build_part_07_head_back(),
    ]
    print(f"[2/5] 已构建 {len(parts)} 个 CNC 水密零件实体。")

    # 导出单件 STL + 完整总装 STL
    for p in parts:
        stl_name = f"{p.code}_{p.title.split()[-1]}_{p.thickness:.0f}mm.stl"
        write_binary_stl(root_dir / "parts_stl" / stl_name, p.mesh_local, header_text=p.code)

    asm = build_assembly_meshes(parts)
    full_mesh = merge_meshes([m for lst in asm.values() for (m, _, _, _) in lst])
    write_binary_stl(root_dir / "ESP32猫娘伴侣_完整成品_3D.stl", full_mesh, header_text="ESP32-S3 Full Assembly")
    print(f"[3/5] 已导出 {len(parts)} 个单件 STL 与完整总装 STL (总体积={full_mesh.signed_volume():.1f} mm^3)。")

    # 导出 3D 分图层 DXF 与 2D CNC 排料 DXF
    export_3d_layered_dxf(root_dir / "ESP32猫娘伴侣_第1至4步分图层总装_3D.dxf", asm)
    export_2d_cnc_dxfs(root_dir, parts)
    print("[4/5] 已导出 3D 分步总装 DXF 与全部 2.5D CNC DXF。")

    # 渲染视觉核验 PNG
    render_2d_preview(root_dir / "ESP32猫娘伴侣_CNC加工2D排料总图.dxf", root_dir / "preview_2d_cnc_sheet.png")
    render_3d_steps_preview(asm, root_dir / "preview_3d_steps.png")
    print("[5/5] 已生成 preview_2d_cnc_sheet.png 与 preview_3d_steps.png。")


if __name__ == "__main__":
    main()
