"""
星瞳猫娘 · 云台人脸跟踪可视化控制台 (Neko Face Gimbal Studio)

特点：
- 零额外依赖（仅用本机已装 opencv-python + numpy + Python 标准库）
- 浏览器可视化界面：实时 MJPEG 摄像头画面 + 虚拟双轴云台 2D/仪表盘 + 一键录入主人 + 实时调参滑块 + ESP32 :8080 真机联动开关
- 兼容中文路径（YuNet / SFace 通过内存字节流加载）
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import queue
import socket
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np


BASE_DIR = Path(__file__).resolve().parent
ZOO_DIR = BASE_DIR / "opencv_zoo"
YUNET_PATH = ZOO_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_PATH = ZOO_DIR / "face_recognition_sface_2021dec.onnx"
POSE_MODEL_PATH = BASE_DIR / "yolo11n-pose.pt"
MASTER_DB_PATH = BASE_DIR / "master_face.npy"

PAN_MIN, PAN_MAX, PAN_CENTER = 15.0, 165.0, 90.0
TILT_MIN, TILT_MAX, TILT_CENTER = 45.0, 140.0, 90.0


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class Esp32GimbalClient:
    """异步限流 + HTTP Keep-Alive 向 ESP32 :8080/api/desk/cmd 推送云台角度与四驱底盘指令。"""

    def __init__(self, min_interval: float = 0.045, min_delta: int = 1) -> None:
        self.base_url = "http://192.168.1.8:8080"
        self.enabled = False
        self.min_interval = min_interval
        self.min_delta = min_delta
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending_gimbal: Optional[dict] = None
        self._pending_car: Optional[dict] = None
        self._stop = threading.Event()
        self._last_sent_time = 0.0
        self._last_sent_pos: Optional[tuple[int, int]] = None
        self._last_car_time = 0.0
        self._last_car_cmd: Optional[tuple[int, int]] = None
        self._conn: Optional[http.client.HTTPConnection] = None
        self._conn_host = ""
        self.online = False
        self.last_error = ""
        self.last_rtt_ms = 0.0
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def configure(self, url: str, enabled: bool) -> None:
        cleaned = url.strip().rstrip("/")
        if cleaned and not cleaned.startswith(("http://", "https://")):
            cleaned = "http://" + cleaned
        with self._lock:
            if cleaned and cleaned != self.base_url:
                self.base_url = cleaned
                self._close_conn_locked()
            self.enabled = bool(enabled)
            if not self.enabled:
                self.online = False
                self.last_error = ""
                self._pending_gimbal = None
                self._pending_car = None
                self._close_conn_locked()
            else:
                self._last_sent_pos = None
                self._last_car_cmd = None
            self._cond.notify_all()

    def send_move(self, pan: float, tilt: float, speed: int = 220, force: bool = False) -> None:
        if not self.enabled or not self.base_url:
            return
        p = int(round(clamp(pan, PAN_MIN, PAN_MAX)))
        t = int(round(clamp(tilt, TILT_MIN, TILT_MAX)))
        now = time.monotonic()
        if not force:
            if now - self._last_sent_time < self.min_interval:
                return
            if self._last_sent_pos is not None:
                if abs(p - self._last_sent_pos[0]) < self.min_delta and abs(t - self._last_sent_pos[1]) < self.min_delta:
                    return
        self._last_sent_time = now
        self._last_sent_pos = (p, t)
        with self._lock:
            self._pending_gimbal = {"cmd": "gimbal_move", "pan": p, "tilt": t, "speed": speed}
            self._cond.notify_all()

    def send_action(self, action: str) -> None:
        if not self.enabled or not self.base_url:
            return
        with self._lock:
            self._pending_gimbal = {"cmd": "gimbal_action", "action": action}
            self._cond.notify_all()

    def send_car_drive(self, throttle: int, steer: int, force: bool = False) -> None:
        if not self.enabled or not self.base_url:
            return
        th = int(clamp(throttle, -100, 100))
        st = int(clamp(steer, -100, 100))
        now = time.monotonic()
        if not force:
            same = self._last_car_cmd == (th, st)
            min_dt = 0.24 if same else 0.085
            if now - self._last_car_time < min_dt:
                return
        self._last_car_time = now
        self._last_car_cmd = (th, st)
        with self._lock:
            self._pending_car = {"cmd": "car_drive", "throttle": th, "steer": st}
            self._cond.notify_all()

    def send_car_stop(self, force: bool = True) -> None:
        if not self.enabled or not self.base_url:
            return
        if not force and self._last_car_cmd == (0, 0):
            return
        self._last_car_time = time.monotonic()
        self._last_car_cmd = (0, 0)
        with self._lock:
            self._pending_car = {"cmd": "car_stop"}
            self._cond.notify_all()

    def _close_conn_locked(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._conn_host = ""

    def _post_keepalive(self, base_url: str, payload: dict) -> None:
        parsed = urllib.parse.urlparse(base_url)
        host = parsed.hostname or "192.168.1.8"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        target_key = f"{host}:{port}"
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        t0 = time.perf_counter()
        for attempt in range(2):
            try:
                if self._conn is None or self._conn_host != target_key:
                    self._close_conn_locked()
                    self._conn = http.client.HTTPConnection(host, port, timeout=0.9)
                    self._conn.connect()
                    if self._conn.sock:
                        self._conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self._conn_host = target_key
                self._conn.request("POST", "/api/desk/cmd", body=body, headers=headers)
                resp = self._conn.getresponse()
                resp.read()
                self.last_rtt_ms = (time.perf_counter() - t0) * 1000.0
                self.online = True
                self.last_error = ""
                return
            except Exception as exc:
                self._close_conn_locked()
                if attempt == 1:
                    self.online = False
                    self.last_error = str(exc)[:80]

    def _worker(self) -> None:
        while not self._stop.is_set():
            payload = None
            url = ""
            with self._lock:
                while not self._stop.is_set() and (not self.enabled or (self._pending_car is None and self._pending_gimbal is None)):
                    self._cond.wait(timeout=0.2)
                if self._stop.is_set():
                    break
                if self._pending_car is not None:
                    payload = self._pending_car
                    self._pending_car = None
                elif self._pending_gimbal is not None:
                    payload = self._pending_gimbal
                    self._pending_gimbal = None
                url = self.base_url
            if payload is not None and url:
                self._post_keepalive(url, payload)

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._cond.notify_all()
        self._thread.join(timeout=0.6)
        with self._lock:
            self._close_conn_locked()


class MasterFaceDB:
    """主人人脸特征向量库。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.features: list[np.ndarray] = []
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                arr = np.load(self.path)
                if arr.ndim == 1:
                    self.features = [arr.astype(np.float32)]
                elif arr.ndim == 2:
                    self.features = [row.astype(np.float32) for row in arr]
            except Exception:
                self.features = []

    def save(self) -> None:
        if self.features:
            np.save(self.path, np.stack(self.features, axis=0))
        elif self.path.exists():
            self.path.unlink()

    def add(self, feat: np.ndarray) -> int:
        vec = feat.reshape(-1).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-6:
            vec = vec / norm
        self.features.append(vec)
        if len(self.features) > 10:
            self.features = self.features[-10:]
        self.save()
        return len(self.features)

    def clear(self) -> None:
        self.features.clear()
        self.save()

    def match_score(self, feat: np.ndarray) -> float:
        if not self.features:
            return 0.0
        vec = feat.reshape(-1).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-6:
            vec = vec / norm
        return max(float(np.dot(vec, ref)) for ref in self.features)


class TrackerEngine:
    """后台采集摄像头 + YuNet/SFace 推理 + 云台追踪状态机。"""

    def __init__(self, camera_index: int = 0, width: int = 640, height: int = 480) -> None:
        self.camera_source = str(camera_index)
        self.width = width
        self.height = height
        self._camera_reopen = False

        if not YUNET_PATH.exists() or not SFACE_PATH.exists():
            raise FileNotFoundError(f"模型文件不存在，请确认目录: {ZOO_DIR}")

        self.detector = cv2.FaceDetectorYN.create("onnx", YUNET_PATH.read_bytes(), b"", (width, height), 0.75, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create("onnx", SFACE_PATH.read_bytes(), b"")
        self.master_db = MasterFaceDB(MASTER_DB_PATH)
        self.esp32 = Esp32GimbalClient()

        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._stop = threading.Event()

        # 优先加载 YOLO11n-Pose（RTX GPU / CPU 骨骼关键点追手，彻底免疫木门/墙壁等肤色背景误识别！）
        self._pose_model = None
        self._pose_device: Any = "cpu"
        self._pose_half = False
        self.hand_engine = "肤色+运动(降级)"
        if POSE_MODEL_PATH.exists():
            try:
                import torch
                from ultralytics import YOLO

                self._pose_model = YOLO(str(POSE_MODEL_PATH))
                if torch.cuda.is_available():
                    self._pose_device = 0
                    self._pose_half = True
                    self.hand_engine = f"YOLO11-Pose CUDA ({torch.cuda.get_device_name(0)})"
                else:
                    self._pose_device = "cpu"
                    self._pose_half = False
                    self.hand_engine = "YOLO11-Pose CPU"
                dummy = np.zeros((320, 320, 3), dtype=np.uint8)
                self._pose_model.predict(dummy, imgsz=320, device=self._pose_device, verbose=False)
                print(f"[HandTracker] Loaded {self.hand_engine}")
            except Exception as exc:
                print(f"[HandTracker] YOLO11-Pose unavailable, falling back to skin+motion: {exc}")
                self._pose_model = None

        # 配置参数
        self.tracking_enabled = True
        self.track_mode = "hand"       # "face" | "hand" | "auto" (伸手追手·放手看脸)
        self.direct_map = True         # True=固定电脑摄像头绝对位置直映(不卡死165°!) / False=摄像头装在云台上增量闭环
        self.master_only = False
        self.mirror_view = True
        self.invert_pan = False
        self.invert_tilt = False
        self.auto_search = False
        self.deadzone = 0.03
        self.kp_pan = 18.0
        self.kp_tilt = 14.0
        self.match_thresh = 0.38
        self.score_thresh = 0.75

        # 四驱底盘追脸跟随参数（默认关闭 + 默认仅原地转向防掉桌！）
        self.car_follow_enabled = False
        self.car_drive_forward = False
        self.car_invert_steer = False
        self.car_deadzone = 0.14
        self.car_target_ratio = 0.22
        self.car_max_speed = 55

        # 实时状态
        self.pan = PAN_CENTER
        self.tilt = TILT_CENTER
        self.dx_norm = 0.0
        self.dy_norm = 0.0
        self.face_ratio = 0.0
        self.car_throttle = 0
        self.car_steer = 0
        self.car_status = "待机（未开启底盘跟随）"
        self.target_kind = "none"      # "hand" | "face" | "none"
        self.fps = 0.0
        self.inf_ms = 0.0
        self.faces_count = 0
        self.locked = False
        self.target_is_master = False
        self.best_sim = 0.0
        self.camera_ok = False
        self.camera_error = ""
        self.last_toast = "👋 已进入「追手模式」+ 固定摄像头直映：在镜头前挥手，云台立刻跟着你看！"

        self._latest_jpeg: Optional[bytes] = None
        self._latest_frame_id = 0
        self._pending_enroll = False
        self._lost_since: Optional[float] = None
        self._search_dir = 1.0
        self._prev_gray: Optional[np.ndarray] = None
        self._prev_wrists: dict[str, tuple[float, float]] = {}
        self._hand_ema: Optional[tuple[float, float]] = None
        self._hand_seen_at: float = 0.0

        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "camera_ok": self.camera_ok,
                "camera_error": self.camera_error,
                "fps": round(self.fps, 1),
                "inf_ms": round(self.inf_ms, 1),
                "faces_count": self.faces_count,
                "locked": self.locked,
                "target_is_master": self.target_is_master,
                "best_sim": round(self.best_sim, 3),
                "enrolled_count": len(self.master_db.features),
                "pan": round(self.pan, 1),
                "tilt": round(self.tilt, 1),
                "dx": round(self.dx_norm, 3),
                "dy": round(self.dy_norm, 3),
                "tracking_enabled": self.tracking_enabled,
                "track_mode": self.track_mode,
                "direct_map": self.direct_map,
                "target_kind": self.target_kind,
                "hand_engine": self.hand_engine,
                "master_only": self.master_only,
                "mirror_view": self.mirror_view,
                "invert_pan": self.invert_pan,
                "invert_tilt": self.invert_tilt,
                "auto_search": self.auto_search,
                "deadzone": round(self.deadzone, 3),
                "kp_pan": round(self.kp_pan, 1),
                "kp_tilt": round(self.kp_tilt, 1),
                "match_thresh": round(self.match_thresh, 2),
                "score_thresh": round(self.score_thresh, 2),
                "esp32_url": self.esp32.base_url,
                "esp32_enabled": self.esp32.enabled,
                "esp32_online": self.esp32.online,
                "esp32_error": self.esp32.last_error,
                "esp32_rtt_ms": round(self.esp32.last_rtt_ms, 1),
                "camera_source": self.camera_source,
                "car_follow_enabled": self.car_follow_enabled,
                "car_drive_forward": self.car_drive_forward,
                "car_invert_steer": self.car_invert_steer,
                "car_deadzone": round(self.car_deadzone, 3),
                "car_target_ratio": round(self.car_target_ratio, 3),
                "car_max_speed": self.car_max_speed,
                "face_ratio": round(self.face_ratio, 3),
                "car_throttle": self.car_throttle,
                "car_steer": self.car_steer,
                "car_status": self.car_status,
                "toast": self.last_toast,
            }

    def update_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "tracking_enabled" in cfg:
                self.tracking_enabled = bool(cfg["tracking_enabled"])
            if "track_mode" in cfg and str(cfg["track_mode"]) in ("face", "hand", "auto"):
                self.track_mode = str(cfg["track_mode"])
                self._hand_ema = None
                names = {"face": "👤 追脸模式", "hand": "👋 追手模式（伸手就跟！）", "auto": "🐱 智能猫猫（伸手追手·放手看脸）"}
                self.last_toast = f"已切换为：{names[self.track_mode]}"
            if "direct_map" in cfg:
                self.direct_map = bool(cfg["direct_map"])
                self.last_toast = "已切换为：固定电脑摄像头直映（指哪看哪）" if self.direct_map else "已切换为：云台车载闭环增量追踪"
            if "master_only" in cfg:
                self.master_only = bool(cfg["master_only"])
            if "mirror_view" in cfg:
                self.mirror_view = bool(cfg["mirror_view"])
            if "invert_pan" in cfg:
                self.invert_pan = bool(cfg["invert_pan"])
            if "invert_tilt" in cfg:
                self.invert_tilt = bool(cfg["invert_tilt"])
            if "auto_search" in cfg:
                self.auto_search = bool(cfg["auto_search"])
            if "deadzone" in cfg:
                self.deadzone = clamp(float(cfg["deadzone"]), 0.01, 0.25)
            if "kp_pan" in cfg:
                self.kp_pan = clamp(float(cfg["kp_pan"]), 2.0, 35.0)
            if "kp_tilt" in cfg:
                self.kp_tilt = clamp(float(cfg["kp_tilt"]), 2.0, 30.0)
            if "match_thresh" in cfg:
                self.match_thresh = clamp(float(cfg["match_thresh"]), 0.20, 0.75)
            if "score_thresh" in cfg:
                self.score_thresh = clamp(float(cfg["score_thresh"]), 0.40, 0.95)
                self.detector.setScoreThreshold(self.score_thresh)
            if "esp32_url" in cfg or "esp32_enabled" in cfg:
                url = str(cfg.get("esp32_url", self.esp32.base_url))
                en = bool(cfg.get("esp32_enabled", self.esp32.enabled))
                if not en and self.car_follow_enabled:
                    self.esp32.send_car_stop(force=True)
                    self.car_follow_enabled = False
                self.esp32.configure(url, en)
                self.last_toast = f"ESP32 真机联动已{'开启' if en else '关闭'}"
            if "camera_source" in cfg:
                new_src = str(cfg["camera_source"]).strip() or "0"
                if new_src != self.camera_source:
                    self.camera_source = new_src
                    self._camera_reopen = True
                    self.last_toast = f"正在切换视频源: {new_src}"
            if "car_follow_enabled" in cfg:
                self.car_follow_enabled = bool(cfg["car_follow_enabled"])
                if not self.car_follow_enabled:
                    self.car_throttle = 0
                    self.car_steer = 0
                    self.car_status = "已关闭底盘跟人"
                    self.esp32.send_car_stop(force=True)
                    self.last_toast = "底盘自动跟人已关闭并急停"
                else:
                    if not self.esp32.enabled:
                        self.esp32.configure(self.esp32.base_url, True)
                    self.last_toast = "🚗 四驱战车自动跟人已开启！"
            if "car_drive_forward" in cfg:
                self.car_drive_forward = bool(cfg["car_drive_forward"])
            if "car_invert_steer" in cfg:
                self.car_invert_steer = bool(cfg["car_invert_steer"])
            if "car_deadzone" in cfg:
                self.car_deadzone = clamp(float(cfg["car_deadzone"]), 0.04, 0.30)
            if "car_target_ratio" in cfg:
                self.car_target_ratio = clamp(float(cfg["car_target_ratio"]), 0.10, 0.40)
            if "car_max_speed" in cfg:
                self.car_max_speed = int(clamp(int(cfg["car_max_speed"]), 25, 90))
        return self.get_state()

    def manual_move(self, pan: Optional[float], tilt: Optional[float]) -> dict[str, Any]:
        with self._lock:
            if pan is not None:
                self.pan = clamp(float(pan), PAN_MIN, PAN_MAX)
            if tilt is not None:
                self.tilt = clamp(float(tilt), TILT_MIN, TILT_MAX)
            self.esp32.send_move(self.pan, self.tilt, force=True)
        return self.get_state()

    def run_action(self, action: str) -> dict[str, Any]:
        with self._lock:
            if action == "center":
                self.pan = PAN_CENTER
                self.tilt = TILT_CENTER
                self.esp32.send_action("center")
                self.last_toast = "云台已一键归中 (90°, 90°)"
            elif action == "relax":
                self.tracking_enabled = False
                self.esp32.send_action("relax")
                self.last_toast = "已暂停追踪并发送松力指令"
            elif action == "enroll":
                self._pending_enroll = True
                self.last_toast = "正在采集当前人脸作为主人样本..."
            elif action == "clear_master":
                self.master_db.clear()
                self.master_only = False
                self.last_toast = "已清空主人人脸库"
            elif action == "car_stop":
                self.car_follow_enabled = False
                self.car_throttle = 0
                self.car_steer = 0
                self.car_status = "已紧急刹车"
                self.esp32.send_car_stop(force=True)
                self.last_toast = "🛑 已紧急刹车并关闭底盘跟人"
            elif action in ("nod", "shake", "cute_tilt"):
                self.esp32.send_action(action)
                self.last_toast = f"已发送云台动作: {action}"
        return self.get_state()

    def wait_next_jpeg(self, last_id: int, timeout: float = 1.0) -> tuple[int, Optional[bytes]]:
        with self._frame_cond:
            if self._latest_frame_id == last_id:
                self._frame_cond.wait(timeout=timeout)
            return self._latest_frame_id, self._latest_jpeg

    def _detect_hand_pose(
        self, frame: np.ndarray, track_mode: str, now: float
    ) -> Optional[dict[str, Any]]:
        """基于 YOLO11n-Pose 人体骨骼关键点的精准追手：彻底免疫木门/墙壁/衣物背景，精准锁手掌！"""
        h, w = frame.shape[:2]
        results = self._pose_model.predict(
            frame, imgsz=320, conf=0.28, device=self._pose_device, verbose=False
        )
        if not results or results[0].keypoints is None or len(results[0].keypoints.data) == 0:
            if (now - self._hand_seen_at) > 0.65:
                self._hand_ema = None
            return None

        kpts_all = results[0].keypoints.data.cpu().numpy()  # (N, 17, 3) -> x, y, conf
        boxes = results[0].boxes.xyxy.cpu().numpy() if results[0].boxes is not None else None

        # 选画面中面积最大的人（即镜头前的主人）
        person_idx = 0
        if boxes is not None and len(boxes) > 1:
            areas = [(b[2] - b[0]) * (b[3] - b[1]) for b in boxes]
            person_idx = int(np.argmax(areas))
        kpts = kpts_all[person_idx]

        # 估算躯干尺度用于绘制合适大小的手部框
        l_sh, r_sh = kpts[5], kpts[6]
        if l_sh[2] > 0.35 and r_sh[2] > 0.35:
            torso = math.hypot(float(l_sh[0] - r_sh[0]), float(l_sh[1] - r_sh[1]))
        elif boxes is not None and len(boxes) > person_idx:
            torso = float(boxes[person_idx][2] - boxes[person_idx][0]) * 0.55
        else:
            torso = w * 0.25
        box_r = int(clamp(torso * 0.24, 30.0, 72.0))

        # 评估左右手：COCO 索引 (肩=5,肘=7,腕=9) 与 (肩=6,肘=8,腕=10)
        candidates = []
        new_wrists: dict[str, tuple[float, float]] = {}
        for side, sh_i, el_i, wr_i in (("L", 5, 7, 9), ("R", 6, 8, 10)):
            wx, wy, wconf = float(kpts[wr_i][0]), float(kpts[wr_i][1]), float(kpts[wr_i][2])
            if wconf < 0.34 or wx <= 2 or wx >= w - 2 or wy <= 2 or wy >= h - 2:
                continue
            ex, ey, econf = float(kpts[el_i][0]), float(kpts[el_i][1]), float(kpts[el_i][2])
            sx_s, sy_s, sconf = float(kpts[sh_i][0]), float(kpts[sh_i][1]), float(kpts[sh_i][2])

            # 沿「肘→腕」方向外推 26% 落在掌心位置，比手腕更贴合指尖/手掌！
            if econf >= 0.30:
                px = clamp(wx + (wx - ex) * 0.26, 8.0, w - 8.0)
                py = clamp(wy + (wy - ey) * 0.26, 8.0, h - 8.0)
            else:
                px, py = wx, wy

            new_wrists[side] = (px, py)
            speed_px = 0.0
            if side in self._prev_wrists:
                prev_x, prev_y = self._prev_wrists[side]
                speed_px = math.hypot(px - prev_x, py - prev_y)

            # 逗猫(手优先)模式下：垂在画面最底边且静止的手忽略，让小车自然抬头看你脸
            if track_mode == "auto":
                below_shoulder = (sconf >= 0.35 and py > sy_s + torso * 0.45)
                if (py > h * 0.88 or below_shoulder) and speed_px < 12.0:
                    continue

            # 综合评分：举得越高分越高 + 正在挥动加高分 + 靠近上次锁定手防左右跳变
            height_score = (1.0 - py / h) * 1.6
            motion_score = min(2.2, speed_px / 18.0)
            prox_score = 0.0
            if self._hand_ema is not None and (now - self._hand_seen_at) < 1.0:
                dist_n = math.hypot((px - self._hand_ema[0]) / w, (py - self._hand_ema[1]) / h)
                if dist_n < 0.24:
                    prox_score = 0.85
            score = wconf + height_score + motion_score + prox_score
            skel = (int(ex), int(ey), int(wx), int(wy)) if econf >= 0.30 else None
            candidates.append((score, side, px, py, wconf, skel))

        self._prev_wrists = new_wrists
        if not candidates:
            if (now - self._hand_seen_at) > 0.65:
                self._hand_ema = None
            return None

        candidates.sort(key=lambda item: item[0], reverse=True)
        _, side, px, py, wconf, skel = candidates[0]

        # 自适应防抖滤波：快速挥手瞬间跟上(alpha=0.76)，悬停静止稳如泰山(alpha=0.28)
        if self._hand_ema is None:
            sx, sy = px, py
        else:
            move_px = math.hypot(px - self._hand_ema[0], py - self._hand_ema[1])
            alpha = clamp(0.28 + (move_px / 40.0) * 0.50, 0.28, 0.78)
            sx = self._hand_ema[0] * (1.0 - alpha) + px * alpha
            sy = self._hand_ema[1] * (1.0 - alpha) + py * alpha
        self._hand_ema = (sx, sy)
        self._hand_seen_at = now

        bx = int(clamp(sx - box_r, 0, w - 2))
        by = int(clamp(sy - box_r, 0, h - 2))
        bw = int(min(w - bx, box_r * 2))
        bh = int(min(h - by, box_r * 2))
        return {
            "kind": "hand",
            "bbox": (bx, by, bw, bh),
            "center": (float(sx), float(sy)),
            "area": float(bw * bh),
            "conf": wconf,
            "side": side,
            "skeleton": skel,
            "is_master": False,
        }

    def _detect_hand(
        self, frame: np.ndarray, face_boxes: list[tuple[int, int, int, int]], track_mode: str, now: float
    ) -> Optional[dict[str, Any]]:
        if self._pose_model is not None:
            return self._detect_hand_pose(frame, track_mode, now)
        """降级方案：YCrCb 肤色分割 + 扣除 YuNet 人脸/脖子区域 + 运动加权 + EMA 平滑。"""
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray_blur = cv2.GaussianBlur(gray, (9, 9), 0)
        motion_mask = np.zeros((h, w), dtype=np.uint8)
        if self._prev_gray is not None and self._prev_gray.shape == gray_blur.shape:
            diff = cv2.absdiff(gray_blur, self._prev_gray)
            _, motion_mask = cv2.threshold(diff, 16, 255, cv2.THRESH_BINARY)
            motion_mask = cv2.dilate(motion_mask, np.ones((15, 15), np.uint8), iterations=1)
        self._prev_gray = gray_blur

        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        skin = cv2.inRange(ycrcb, np.array([45, 133, 78], dtype=np.uint8), np.array([255, 176, 128], dtype=np.uint8))

        # 扣除所有检测到的人脸及颈部，防止把手误认成脸！
        for fx, fy, fw, fh in face_boxes:
            x1 = max(0, int(fx - fw * 0.25))
            y1 = max(0, int(fy - fh * 0.35))
            x2 = min(w, int(fx + fw * 1.25))
            y2 = min(h, int(fy + fh * 1.75))
            skin[y1:y2, x1:x2] = 0

        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        skin = cv2.morphologyEx(skin, cv2.MORPH_OPEN, kernel, iterations=1)
        skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, kernel, iterations=2)

        contours, _ = cv2.findContours(skin, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = max(1400.0, (w * h) * 0.005)
        max_area = (w * h) * 0.38
        best = None
        best_rank = 0.0

        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < min_area or area > max_area:
                continue
            bx, by, bw, bh = cv2.boundingRect(cnt)
            aspect = bw / max(1.0, float(bh))
            if aspect > 3.2 or aspect < 0.25:
                continue
            # 统计区域内运动像素占比（晃动的手得分远高于静止背景！）
            roi_m = motion_mask[by : by + bh, bx : bx + bw]
            motion_ratio = float(np.count_nonzero(roi_m)) / max(1.0, float(bw * bh))
            # 如果最近 1.2 秒内锁定过手，给靠近上次手位置的轮廓加分防跳变
            cx_c = bx + bw * 0.5
            cy_c = by + bh * 0.45
            prox_boost = 1.0
            if self._hand_ema is not None and (now - self._hand_seen_at) < 1.2:
                dist_n = math.hypot((cx_c - self._hand_ema[0]) / w, (cy_c - self._hand_ema[1]) / h)
                if dist_n < 0.28:
                    prox_boost = 2.2
            # 没锁定过时要求有一定面积或运动，避免误锁静态黄色桌面
            if prox_boost == 1.0 and motion_ratio < 0.03 and area < (w * h) * 0.018:
                continue
            rank = area * (1.0 + 4.0 * motion_ratio) * prox_boost
            if rank > best_rank:
                best_rank = rank
                best = (bx, by, bw, bh, cx_c, cy_c, area, motion_ratio)

        if best is None:
            if (now - self._hand_seen_at) > 0.8:
                self._hand_ema = None
            return None

        bx, by, bw, bh, cx_c, cy_c, area, motion_ratio = best
        if self._hand_ema is None:
            sx, sy = cx_c, cy_c
        else:
            alpha = 0.48
            sx = self._hand_ema[0] * (1.0 - alpha) + cx_c * alpha
            sy = self._hand_ema[1] * (1.0 - alpha) + cy_c * alpha
        self._hand_ema = (sx, sy)
        self._hand_seen_at = now
        return {
            "kind": "hand",
            "bbox": (int(bx), int(by), int(bw), int(bh)),
            "center": (float(sx), float(sy)),
            "area": float(area),
            "motion": motion_ratio,
            "is_master": False,
        }

    def _open_capture(self, src: str) -> cv2.VideoCapture:
        if src.isdigit():
            idx = int(src)
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(idx)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            return cap
        cap = cv2.VideoCapture(src)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        return cap

    def _run_loop(self) -> None:
        cap = self._open_capture(self.camera_source)
        if not cap.isOpened():
            with self._lock:
                self.camera_ok = False
                self.camera_error = f"无法打开视频源 {self.camera_source}，请确认摄像头未被占用或 URL 可访问"
                self.last_toast = self.camera_error

        with self._lock:
            if cap.isOpened():
                self.camera_ok = True
                self.camera_error = ""

        prev_t = time.perf_counter()

        try:
            while not self._stop.is_set():
                with self._lock:
                    need_reopen = self._camera_reopen
                    cur_src = self.camera_source
                    self._camera_reopen = False
                if need_reopen:
                    cap.release()
                    cap = self._open_capture(cur_src)
                    with self._lock:
                        self.camera_ok = cap.isOpened()
                        self.camera_error = "" if self.camera_ok else f"无法打开视频源 {cur_src}"
                        self.last_toast = f"视频源已切换: {cur_src}" if self.camera_ok else self.camera_error

                if not cap.isOpened():
                    time.sleep(0.25)
                    continue

                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.03)
                    continue

                with self._lock:
                    mirror = self.mirror_view
                    track_en = self.tracking_enabled
                    track_mode = self.track_mode
                    direct_map = self.direct_map
                    master_only = self.master_only
                    inv_pan = self.invert_pan
                    inv_tilt = self.invert_tilt
                    auto_search = self.auto_search
                    dz = self.deadzone
                    kp_p = self.kp_pan
                    kp_t = self.kp_tilt
                    m_thresh = self.match_thresh
                    car_follow = self.car_follow_enabled
                    car_fwd = self.car_drive_forward
                    car_inv_st = self.car_invert_steer
                    car_dz = self.car_deadzone
                    car_tgt_r = self.car_target_ratio
                    car_max = self.car_max_speed
                    do_enroll = self._pending_enroll
                    self._pending_enroll = False

                if mirror:
                    frame = cv2.flip(frame, 1)

                h, w = frame.shape[:2]
                self.detector.setInputSize((w, h))

                t0 = time.perf_counter()
                _, raw_faces = self.detector.detect(frame)
                inf_ms = (time.perf_counter() - t0) * 1000.0
                faces = raw_faces if raw_faces is not None else np.empty((0, 15), dtype=np.float32)

                # 处理一键录入主人
                enroll_msg = None
                if do_enroll:
                    if len(faces) > 0:
                        biggest = max(faces, key=lambda f: max(0.0, float(f[2] * f[3])))
                        aligned = self.recognizer.alignCrop(frame, biggest)
                        feat = self.recognizer.feature(aligned)
                        cnt = self.master_db.add(feat)
                        enroll_msg = f"录入成功！当前已有 {cnt} 个主人角度样本"
                    else:
                        enroll_msg = "未检测到人脸，请正对摄像头再试"

                has_master = len(self.master_db.features) > 0
                candidates = []
                best_sim = 0.0
                for idx in range(len(faces)):
                    f = faces[idx]
                    x, y, fw, fh = f[0:4]
                    area = max(0.0, float(fw * fh))
                    score = float(f[14])
                    sim = 0.0
                    is_master = False
                    if has_master:
                        aligned = self.recognizer.alignCrop(frame, f)
                        feat = self.recognizer.feature(aligned)
                        sim = self.master_db.match_score(feat)
                        best_sim = max(best_sim, sim)
                        is_master = sim >= m_thresh
                    candidates.append({
                        "face": f,
                        "bbox": (int(x), int(y), int(fw), int(fh)),
                        "center": (float(x + fw * 0.5), float(y + fh * 0.5)),
                        "area": area,
                        "score": score,
                        "sim": sim,
                        "is_master": is_master,
                    })

                face_target = None
                if candidates:
                    if master_only and has_master:
                        masters = [c for c in candidates if c["is_master"]]
                        if masters:
                            face_target = max(masters, key=lambda c: c["sim"])
                    else:
                        masters = [c for c in candidates if c["is_master"]]
                        face_target = max(masters, key=lambda c: c["area"]) if masters else max(candidates, key=lambda c: c["area"])

                # 按模式检测手部（优先 YOLO11n-Pose GPU 骨骼追手，彻底免疫木门/墙壁！）
                now = time.perf_counter()
                hand_target = None
                if track_mode in ("hand", "auto"):
                    face_boxes = [c["bbox"] for c in candidates]
                    t_hand0 = time.perf_counter()
                    hand_target = self._detect_hand(frame, face_boxes, track_mode, now)
                    inf_ms += (time.perf_counter() - t_hand0) * 1000.0

                if track_mode == "hand":
                    target = hand_target
                    t_kind = "hand" if target is not None else "none"
                elif track_mode == "auto":
                    if hand_target is not None:
                        target = hand_target
                        t_kind = "hand"
                    else:
                        target = face_target
                        t_kind = "face" if target is not None else "none"
                else:
                    target = face_target
                    t_kind = "face" if target is not None else "none"

                # 绘制中心准星和死区框
                cx0, cy0 = w // 2, h // 2
                dz_w, dz_h = int(w * dz), int(h * dz)
                cv2.rectangle(frame, (cx0 - dz_w, cy0 - dz_h), (cx0 + dz_w, cy0 + dz_h), (88, 118, 150), 1)
                cv2.drawMarker(frame, (cx0, cy0), (130, 175, 220), cv2.MARKER_CROSS, 16, 1)

                dx_norm, dy_norm, face_ratio = 0.0, 0.0, 0.0
                car_th, car_st = 0, 0
                car_stat = "待机（未开启底盘跟随）"

                with self._lock:
                    if target is not None:
                        self._lost_since = None
                        tx, ty = target["center"]
                        dx_norm = (tx - cx0) / (w * 0.5)
                        dy_norm = (ty - cy0) / (h * 0.5)
                        face_ratio = target["bbox"][2] / max(1.0, float(w))
                        if track_en:
                            pan_sign = 1.0 if inv_pan else -1.0
                            tilt_sign = 1.0 if inv_tilt else -1.0
                            if direct_map:
                                # 固定电脑摄像头大行程丝滑直映：手在画面舒服范围移动就能带满 15°~165° / 45°~140° 全幅摆头！
                                eff_dx = 0.0 if abs(dx_norm) < dz else math.copysign((abs(dx_norm) - dz) / max(0.2, 1.0 - dz), dx_norm)
                                eff_dy = 0.0 if abs(dy_norm) < dz else math.copysign((abs(dy_norm) - dz) / max(0.2, 1.0 - dz), dy_norm)
                                gain_p = clamp(kp_p / 14.0, 0.45, 2.2)
                                gain_t = clamp(kp_t / 10.0, 0.45, 2.2)
                                goal_pan = clamp(PAN_CENTER + pan_sign * eff_dx * 92.0 * gain_p, PAN_MIN, PAN_MAX)
                                goal_tilt = clamp(TILT_CENTER + tilt_sign * eff_dy * 68.0 * gain_t, TILT_MIN, TILT_MAX)
                                self.pan = self.pan * 0.38 + goal_pan * 0.62
                                self.tilt = self.tilt * 0.38 + goal_tilt * 0.62
                                self.esp32.send_move(self.pan, self.tilt, speed=420)
                            else:
                                # 车载闭环模式：增量控制直到目标回到画面中心
                                eff_dx = 0.0 if abs(dx_norm) < dz else math.copysign(abs(dx_norm) - dz, dx_norm)
                                eff_dy = 0.0 if abs(dy_norm) < dz else math.copysign(abs(dy_norm) - dz, dy_norm)
                                self.pan = clamp(self.pan + pan_sign * eff_dx * kp_p * 0.25, PAN_MIN, PAN_MAX)
                                self.tilt = clamp(self.tilt + tilt_sign * eff_dy * kp_t * 0.25, TILT_MIN, TILT_MAX)
                                self.esp32.send_move(self.pan, self.tilt)

                            # 四驱底盘联动跟随计算
                            if car_follow:
                                if abs(dx_norm) > car_dz:
                                    mag = (abs(dx_norm) - car_dz) / max(0.15, 1.0 - car_dz)
                                    st_val = int(round(clamp(30 + mag * (car_max - 30), 28, car_max)))
                                    st_sign = -1 if car_inv_st else 1
                                    car_st = st_sign * (st_val if dx_norm > 0 else -st_val)
                                if car_fwd:
                                    err_r = car_tgt_r - face_ratio
                                    if err_r > 0.045:
                                        mag = min(1.0, (err_r - 0.045) / 0.14)
                                        car_th = int(round(clamp(32 + mag * (car_max - 32), 30, car_max)))
                                    elif err_r < -0.055:
                                        mag = min(1.0, (-err_r - 0.055) / 0.14)
                                        car_th = -int(round(clamp(30 + mag * (car_max - 30), 28, car_max)))

                                if car_th != 0 or car_st != 0:
                                    self.esp32.send_car_drive(car_th, car_st)
                                    parts = []
                                    if car_th > 0:
                                        parts.append(f"前进追 {car_th}%")
                                    elif car_th < 0:
                                        parts.append(f"太近后退 {car_th}%")
                                    if car_st > 0:
                                        parts.append(f"右转 {car_st}%")
                                    elif car_st < 0:
                                        parts.append(f"左转 {car_st}%")
                                    car_stat = " + ".join(parts)
                                else:
                                    self.esp32.send_car_stop(force=False)
                                    car_stat = "已对准目标（停稳）"
                        line_col = (80, 140, 255) if t_kind == "hand" else (0, 225, 255)
                        cv2.line(frame, (cx0, cy0), (int(tx), int(ty)), line_col, 2, cv2.LINE_AA)
                        cv2.circle(frame, (int(tx), int(ty)), 7, line_col, -1, cv2.LINE_AA)
                        if hand_target is not None:
                            hx, hy, hw, hh = hand_target["bbox"]
                            skel = hand_target.get("skeleton")
                            if skel is not None:
                                ex, ey, wx, wy = skel
                                cv2.line(frame, (ex, ey), (wx, wy), (180, 120, 255), 3, cv2.LINE_AA)
                                cv2.line(frame, (wx, wy), (int(tx), int(ty)), (255, 180, 255), 3, cv2.LINE_AA)
                                cv2.circle(frame, (wx, wy), 5, (255, 220, 120), -1, cv2.LINE_AA)
                            cv2.rectangle(frame, (hx, hy), (hx + hw, hy + hh), (255, 110, 220), 3)
                            side_tag = f" {hand_target.get('side', '')}" if hand_target.get("side") else ""
                            cv2.putText(frame, f"HAND{side_tag} LOCKED", (hx, max(20, hy - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 130, 235), 2, cv2.LINE_AA)
                    else:
                        if self._lost_since is None:
                            self._lost_since = now
                        if car_follow:
                            if now - self._lost_since > 0.40:
                                self.esp32.send_car_stop(force=False)
                                car_stat = "丢目标保护急停"
                            else:
                                car_stat = "目标暂失..."
                        if track_en and auto_search and now - self._lost_since > 2.0:
                            self.pan += self._search_dir * 0.9
                            if self.pan >= 145.0:
                                self.pan = 145.0
                                self._search_dir = -1.0
                            elif self.pan <= 35.0:
                                self.pan = 35.0
                                self._search_dir = 1.0
                            self.tilt += (TILT_CENTER - self.tilt) * 0.04
                            self.esp32.send_move(self.pan, self.tilt, speed=110)

                    # 绘制人脸框和 5 关键点
                    for c in candidates:
                        x, y, fw, fh = c["bbox"]
                        is_tgt = c is target
                        if c["is_master"]:
                            col = (95, 245, 145)
                            label = f"MASTER {c['sim']:.2f}"
                        elif is_tgt:
                            col = (0, 220, 255)
                            label = f"TARGET {c['score']:.2f}"
                        else:
                            col = (155, 165, 185)
                            label = f"FACE {c['score']:.2f}"
                        cv2.rectangle(frame, (x, y), (x + fw, y + fh), col, 2 if is_tgt else 1)
                        # 角标强化科技感
                        clen = min(14, max(6, fw // 6))
                        if is_tgt:
                            cv2.line(frame, (x, y), (x + clen, y), (255, 255, 255), 2)
                            cv2.line(frame, (x, y), (x, y + clen), (255, 255, 255), 2)
                            cv2.line(frame, (x + fw, y), (x + fw - clen, y), (255, 255, 255), 2)
                            cv2.line(frame, (x + fw, y), (x + fw, y + clen), (255, 255, 255), 2)
                        cv2.putText(frame, label, (x, max(18, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.54, col, 2, cv2.LINE_AA)
                        pts = c["face"][4:14].reshape(5, 2)
                        for px, py in pts:
                            cv2.circle(frame, (int(px), int(py)), 2, (255, 195, 85), -1, cv2.LINE_AA)

                    inst_fps = 1.0 / max(1e-4, now - prev_t)
                    prev_t = now
                    self.fps = inst_fps if self.fps == 0.0 else (self.fps * 0.85 + inst_fps * 0.15)
                    self.inf_ms = inf_ms
                    self.faces_count = len(candidates)
                    self.locked = target is not None
                    self.target_kind = t_kind
                    self.target_is_master = bool(target and target.get("is_master"))
                    self.best_sim = best_sim
                    self.dx_norm = dx_norm
                    self.dy_norm = dy_norm
                    self.face_ratio = face_ratio
                    self.car_throttle = car_th
                    self.car_steer = car_st
                    self.car_status = car_stat if car_follow else "待机（未开启底盘跟随）"
                    if enroll_msg is not None:
                        self.last_toast = enroll_msg

                    ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                    if ok_enc:
                        self._latest_jpeg = buf.tobytes()
                        self._latest_frame_id += 1
                        self._frame_cond.notify_all()
        finally:
            cap.release()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)
        self.esp32.close()


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>星瞳猫娘 · 云台人脸跟踪可视化控制台</title>
<style>
  :root {
    --bg: #0b101b;
    --card: #131b2c;
    --card-2: #182238;
    --border: rgba(148, 163, 184, 0.16);
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --pink: #f472b6;
    --green: #34d399;
    --amber: #fbbf24;
    --red: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: radial-gradient(circle at top right, #172542 0%, var(--bg) 55%);
    color: var(--text);
    min-height: 100vh;
  }
  .topbar {
    display: flex; align-items: center; justify-content: space-between;
    padding: 14px 22px;
    border-bottom: 1px solid var(--border);
    background: rgba(11, 16, 27, 0.8);
    backdrop-filter: blur(10px);
    position: sticky; top: 0; z-index: 20;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 17px; }
  .brand-badge {
    font-size: 11px; padding: 3px 8px; border-radius: 999px;
    background: rgba(56, 189, 248, 0.16); color: var(--accent); border: 1px solid rgba(56, 189, 248, 0.35);
  }
  .status-pills { display: flex; gap: 10px; flex-wrap: wrap; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 12px; padding: 5px 11px; border-radius: 999px;
    background: var(--card); border: 1px solid var(--border); color: var(--muted);
  }
  .pill i { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); display: inline-block; }
  .pill.ok { color: var(--green); border-color: rgba(52, 211, 153, 0.35); }
  .pill.ok i { background: var(--green); box-shadow: 0 0 8px var(--green); }
  .pill.warn { color: var(--amber); border-color: rgba(251, 191, 36, 0.35); }
  .pill.warn i { background: var(--amber); }

  .layout {
    display: grid;
    grid-template-columns: minmax(0, 1.55fr) minmax(340px, 0.95fr);
    gap: 18px;
    padding: 18px 22px 28px;
    max-width: 1520px;
    margin: 0 auto;
  }
  @media (max-width: 980px) {
    .layout { grid-template-columns: 1fr; }
  }

  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 16px;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.28);
  }
  .card + .card { margin-top: 14px; }
  .card-hd {
    display: flex; align-items: center; justify-content: space-between;
    margin-bottom: 12px;
  }
  .card-title { font-size: 14px; font-weight: 700; letter-spacing: 0.2px; }
  .card-sub { font-size: 12px; color: var(--muted); }

  .video-wrap {
    position: relative;
    background: #060911;
    border-radius: 12px;
    overflow: hidden;
    border: 1px solid var(--border);
    aspect-ratio: 4 / 3;
    display: flex; align-items: center; justify-content: center;
  }
  .video-wrap img {
    width: 100%; height: 100%; object-fit: contain; display: block;
  }
  .video-hud {
    position: absolute; left: 12px; top: 12px;
    display: flex; gap: 8px; flex-wrap: wrap;
  }
  .hud-tag {
    font-size: 12px; font-weight: 600;
    padding: 4px 10px; border-radius: 8px;
    background: rgba(11, 16, 27, 0.76);
    border: 1px solid rgba(255, 255, 255, 0.12);
    backdrop-filter: blur(6px);
  }
  .toast-bar {
    margin-top: 12px;
    padding: 9px 12px;
    border-radius: 10px;
    background: rgba(56, 189, 248, 0.1);
    border: 1px solid rgba(56, 189, 248, 0.25);
    font-size: 13px;
    color: #bae6fd;
    display: flex; align-items: center; justify-content: space-between;
  }

  .metrics-row {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-top: 14px;
  }
  .metric {
    background: var(--card-2); border: 1px solid var(--border);
    border-radius: 12px; padding: 10px 12px;
  }
  .metric .k { font-size: 11px; color: var(--muted); }
  .metric .v { font-size: 19px; font-weight: 700; margin-top: 3px; font-variant-numeric: tabular-nums; }

  /* 虚拟云台 2D 靶心图 */
  .gimbal-grid {
    display: grid; grid-template-columns: 160px 1fr; gap: 14px; align-items: center;
  }
  .radar {
    position: relative;
    width: 160px; height: 140px;
    border-radius: 12px;
    background: radial-gradient(circle at center, rgba(56,189,248,0.12), #090e1a 75%);
    border: 1px solid rgba(56,189,248,0.3);
    overflow: hidden;
    cursor: crosshair;
  }
  .radar::before, .radar::after {
    content: ""; position: absolute; background: rgba(148,163,184,0.22);
  }
  .radar::before { left: 50%; top: 0; bottom: 0; width: 1px; }
  .radar::after { top: 50%; left: 0; right: 0; height: 1px; }
  .radar-dot {
    position: absolute; width: 14px; height: 14px; border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 14px var(--accent), 0 0 4px #fff;
    transform: translate(-50%, -50%);
    transition: left 0.08s linear, top 0.08s linear;
  }
  .radar-label {
    position: absolute; font-size: 10px; color: var(--muted); pointer-events: none;
  }
  .radar-label.top { top: 4px; left: 50%; transform: translateX(-50%); }
  .radar-label.bottom { bottom: 4px; left: 50%; transform: translateX(-50%); }
  .radar-label.left { left: 5px; top: 50%; transform: translateY(-50%); }
  .radar-label.right { right: 5px; top: 50%; transform: translateY(-50%); }

  .angle-readout { font-variant-numeric: tabular-nums; }
  .angle-bar { margin-bottom: 10px; }
  .angle-bar .row { display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px; }
  .track { height: 8px; border-radius: 999px; background: #0a101e; overflow: hidden; border: 1px solid var(--border); }
  .fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--accent), var(--pink)); transition: width 0.08s linear; }

  .btn-row { display: flex; gap: 8px; flex-wrap: wrap; }
  .btn {
    border: 1px solid var(--border);
    background: var(--card-2);
    color: var(--text);
    padding: 8px 12px;
    border-radius: 10px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
    flex: 1;
    min-width: 96px;
  }
  .btn:hover { border-color: var(--accent); transform: translateY(-1px); }
  .btn.primary { background: linear-gradient(135deg, #0284c7, #2563eb); border-color: transparent; }
  .btn.pink { background: linear-gradient(135deg, #db2777, #9333ea); border-color: transparent; }
  .btn.green { background: linear-gradient(135deg, #059669, #10b981); border-color: transparent; }
  .btn.danger { background: rgba(248, 113, 113, 0.14); border-color: rgba(248, 113, 113, 0.4); color: #fecaca; }

  .toggle-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px; }
  .toggle-item {
    display: flex; align-items: center; justify-content: space-between;
    background: var(--card-2); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 10px; font-size: 12.5px; cursor: pointer;
  }
  .toggle-item input { accent-color: var(--accent); width: 16px; height: 16px; cursor: pointer; }

  .slider-item { margin-bottom: 10px; }
  .slider-item .hd { display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
  .slider-item .hd b { color: var(--text); font-variant-numeric: tabular-nums; }
  .slider-item input[type=range] { width: 100%; accent-color: var(--accent); }

  .esp-row { display: flex; gap: 8px; margin-bottom: 8px; }
  .esp-input {
    flex: 1; padding: 8px 10px; border-radius: 10px;
    background: #090e1a; border: 1px solid var(--border); color: var(--text); font-size: 13px;
  }
  .sim-bar { margin: 8px 0 10px; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="brand">
      <span>🐱 星瞳云台 · 人脸跟踪可视化控制台</span>
      <span class="brand-badge">YuNet + SFace</span>
    </div>
    <div class="status-pills">
      <div class="pill" id="pillCam"><i></i><span>摄像头检测中...</span></div>
      <div class="pill" id="pillTrack"><i></i><span>等待目标</span></div>
      <div class="pill" id="pillEsp"><i></i><span>虚拟云台模拟</span></div>
    </div>
  </div>

  <div class="layout">
    <!-- 左侧：实时画面与核心数据 -->
    <div>
      <div class="card">
        <div class="card-hd">
          <div class="card-title">📹 电脑摄像头实时追脸预览</div>
          <div class="card-sub">青色框 = 当前锁定目标 · 绿色框 = 主人 · 中央矩形 = 抗抖死区</div>
        </div>
        <div class="video-wrap">
          <img id="streamImg" src="/video_feed" alt="摄像头实时画面" />
          <div class="video-hud">
            <span class="hud-tag" id="hudFps">FPS: --</span>
            <span class="hud-tag" id="hudMs">推理: -- ms</span>
            <span class="hud-tag" id="hudOffset">偏移: dx 0.00 / dy 0.00</span>
          </div>
        </div>
        <div class="toast-bar">
          <span id="toastTxt">正在连接本地推理引擎...</span>
          <span id="faceCntTxt" style="font-size:12px;color:#94a3b8;">画面人脸: 0</span>
        </div>
        <div class="metrics-row">
          <div class="metric"><div class="k">水平 PAN 角度</div><div class="v" id="mPan">90.0°</div></div>
          <div class="metric"><div class="k">俯仰 TILT 角度</div><div class="v" id="mTilt">90.0°</div></div>
          <div class="metric"><div class="k">主人相似度</div><div class="v" id="mSim">0.00</div></div>
          <div class="metric"><div class="k">推理耗时</div><div class="v" id="mInf">-- ms</div></div>
        </div>
      </div>
    </div>

    <!-- 右侧：虚拟云台 + 认主 + 调参 + ESP32 联动 -->
    <div>
      <!-- 1. 追踪目标模式（追手 / 追脸 / 逗猫智能）+ 虚拟云台 -->
      <div class="card">
        <div class="card-hd">
          <div class="card-title">👋 追踪目标 & 虚拟双轴云台</div>
          <div class="card-sub">挥手即追 · 可点雷达手动指哪看哪</div>
        </div>
        <div class="btn-row" style="margin-bottom:10px;">
          <button class="btn" id="btnModeHand" onclick="pushCfg({track_mode:'hand'})">👋 追手模式</button>
          <button class="btn" id="btnModeAuto" onclick="pushCfg({track_mode:'auto'})">🐱 逗猫(手优先)</button>
          <button class="btn" id="btnModeFace" onclick="pushCfg({track_mode:'face'})">👤 追脸模式</button>
        </div>
        <label class="toggle-item" style="margin-bottom:10px;border-color:rgba(56,189,248,0.35);">
          <span>🖥️ 固定电脑摄像头直映（手在哪云台就指向哪，不卡死边角）</span>
          <input type="checkbox" id="chkDirectMap" checked onchange="pushCfg({direct_map:this.checked})" />
        </label>
        <div class="gimbal-grid">
          <div class="radar" id="radarBox" title="点击或拖动可手动设定云台目标角度">
            <span class="radar-label top">抬头 140°</span>
            <span class="radar-label bottom">低头 45°</span>
            <span class="radar-label left">左 165°</span>
            <span class="radar-label right">右 15°</span>
            <div class="radar-dot" id="radarDot" style="left:50%;top:50%;"></div>
          </div>
          <div class="angle-readout">
            <div class="angle-bar">
              <div class="row"><span>PAN 水平 (15°~165°)</span><b id="vPan">90.0°</b></div>
              <div class="track"><div class="fill" id="barPan" style="width:50%"></div></div>
            </div>
            <div class="angle-bar">
              <div class="row"><span>TILT 俯仰 (45°~140°)</span><b id="vTilt">90.0°</b></div>
              <div class="track"><div class="fill" id="barTilt" style="width:47%"></div></div>
            </div>
            <div class="btn-row" style="margin-top:10px;">
              <button class="btn primary" onclick="doAction('center')">🎯 一键归中</button>
              <button class="btn" id="btnPause" onclick="toggleTracking()">⏸ 暂停追踪</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 2. 主人人脸录入与认主 -->
      <div class="card">
        <div class="card-hd">
          <div class="card-title">👤 主人人脸识别（SFace 认主）</div>
          <div class="card-sub" id="enrolledTag">已录入样本: 0</div>
        </div>
        <div class="sim-bar">
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
            <span style="color:var(--muted);">实时主人匹配度（高于阈值即变绿框）</span>
            <b id="simValTxt">0.00</b>
          </div>
          <div class="track"><div class="fill" id="barSim" style="width:0%;background:linear-gradient(90deg,#f59e0b,#10b981);"></div></div>
        </div>
        <div class="btn-row" style="margin-bottom:10px;">
          <button class="btn pink" onclick="doAction('enroll')">📸 录入当前人脸为主人</button>
          <button class="btn danger" style="flex:0.45;min-width:74px;" onclick="doAction('clear_master')">清空</button>
        </div>
        <div class="toggle-grid" style="margin-bottom:0;">
          <label class="toggle-item"><span>🔒 仅追踪主人</span><input type="checkbox" id="chkMasterOnly" onchange="pushCfg({master_only:this.checked})" /></label>
          <label class="toggle-item"><span>🔍 丢脸自动扫视</span><input type="checkbox" id="chkAutoSearch" onchange="pushCfg({auto_search:this.checked})" /></label>
        </div>
      </div>

      <!-- 3. 追踪手感与方向调参 -->
      <div class="card">
        <div class="card-hd">
          <div class="card-title">🎛️ 追脸手感与方向微调</div>
          <div class="card-sub">实时生效</div>
        </div>
        <div class="toggle-grid">
          <label class="toggle-item"><span>🪞 画面镜像</span><input type="checkbox" id="chkMirror" checked onchange="pushCfg({mirror_view:this.checked})" /></label>
          <label class="toggle-item"><span>↔️ 水平反转</span><input type="checkbox" id="chkInvPan" onchange="pushCfg({invert_pan:this.checked})" /></label>
          <label class="toggle-item"><span>↕️ 俯仰反转</span><input type="checkbox" id="chkInvTilt" onchange="pushCfg({invert_tilt:this.checked})" /></label>
          <button class="btn" style="padding:6px 8px;font-size:12px;" onclick="resetParams()">↺ 恢复默认手感</button>
        </div>
        <div class="slider-item">
          <div class="hd"><span>抗抖死区（中心多大范围内不动）</span><b id="lblDz">3%</b></div>
          <input type="range" id="rngDz" min="1" max="15" step="1" value="3" oninput="lblDz.textContent=this.value+'%';pushCfg({deadzone:this.value/100})" />
        </div>
        <div class="slider-item">
          <div class="hd"><span>水平摆动幅度 / 灵敏度 (PAN)</span><b id="lblKpP">18</b></div>
          <input type="range" id="rngKpP" min="6" max="32" step="1" value="18" oninput="lblKpP.textContent=this.value;pushCfg({kp_pan:+this.value})" />
        </div>
        <div class="slider-item" style="margin-bottom:0;">
          <div class="hd"><span>俯仰摆动幅度 / 灵敏度 (TILT)</span><b id="lblKpT">14</b></div>
          <input type="range" id="rngKpT" min="5" max="26" step="1" value="14" oninput="lblKpT.textContent=this.value;pushCfg({kp_tilt:+this.value})" />
        </div>
      </div>

      <!-- 4. 四驱战车自动跟人控制 -->
      <div class="card">
        <div class="card-hd">
          <div class="card-title">🚗 四驱战车头身联动跟人</div>
          <div class="card-sub" id="carStatSub">待机（未开启）</div>
        </div>
        <div class="toggle-grid">
          <label class="toggle-item" style="border-color:rgba(52,211,153,0.4);"><span>🚗 开启底盘跟人</span><input type="checkbox" id="chkCarFollow" onchange="pushCfg({car_follow_enabled:this.checked})" /></label>
          <label class="toggle-item"><span>↕️ 允许前后追距</span><input type="checkbox" id="chkCarFwd" onchange="pushCfg({car_drive_forward:this.checked})" /></label>
          <label class="toggle-item"><span>↔️ 转向左右反转</span><input type="checkbox" id="chkCarInvSt" onchange="pushCfg({car_invert_steer:this.checked})" /></label>
          <button class="btn danger" style="padding:6px 8px;font-size:12px;" onclick="doAction('car_stop')">🛑 急停 (空格)</button>
        </div>
        <div style="font-size:11.5px;color:#fbbf24;margin-bottom:8px;">💡 放桌面上先只勾「开启底盘跟人」（原地转向对准你，绝不掉桌）；放到地面再勾「允许前后追距」！</div>
        <div class="slider-item">
          <div class="hd"><span>跟车最高力度（油门/转向）</span><b id="lblCarSpd">55%</b></div>
          <input type="range" id="rngCarSpd" min="25" max="85" step="5" value="55" oninput="lblCarSpd.textContent=this.value+'%';pushCfg({car_max_speed:+this.value})" />
        </div>
        <div class="slider-item">
          <div class="hd"><span>目标跟车距离（当前脸宽占比 <span id="lblFaceRatio">0%</span>）</span><b id="lblCarRatio">22%</b></div>
          <input type="range" id="rngCarRatio" min="12" max="36" step="1" value="22" oninput="lblCarRatio.textContent=this.value+'%';pushCfg({car_target_ratio:this.value/100})" />
        </div>
        <div class="slider-item" style="margin-bottom:0;">
          <div class="hd"><span>底盘转向死区</span><b id="lblCarDz">14%</b></div>
          <input type="range" id="rngCarDz" min="6" max="26" step="1" value="14" oninput="lblCarDz.textContent=this.value+'%';pushCfg({car_deadzone:this.value/100})" />
        </div>
      </div>

      <!-- 5. ESP32 真机联动 & 视频源切换 -->
      <div class="card">
        <div class="card-hd">
          <div class="card-title">📡 ESP32 战车联动 & 视频源</div>
          <div class="card-sub" id="espSub">未连接真机</div>
        </div>
        <div class="esp-row">
          <input class="esp-input" id="espUrl" value="http://192.168.1.8:8080" placeholder="http://192.168.1.8:8080" />
          <button class="btn green" id="btnEspToggle" style="flex:0.45;" onclick="toggleEsp()">连接战车</button>
        </div>
        <div class="esp-row">
          <input class="esp-input" id="camSrc" value="0" placeholder="0=电脑摄像头 或 http://手机IP:8080/video" />
          <button class="btn" style="flex:0.45;" onclick="switchCam()">切换画面</button>
        </div>
        <div class="btn-row">
          <button class="btn" onclick="doAction('nod')">点头</button>
          <button class="btn" onclick="doAction('shake')">摇头</button>
          <button class="btn" onclick="doAction('cute_tilt')">歪头卖萌</button>
          <button class="btn danger" onclick="doAction('relax')">松力待机</button>
        </div>
      </div>
    </div>
  </div>

<script>
let lastState = null;

async function postJson(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
  return r.json();
}

async function pushCfg(partial) {
  const s = await postJson('/api/config', partial);
  renderState(s);
}

async function doAction(action) {
  const s = await postJson('/api/action', { action });
  renderState(s);
}

function toggleTracking() {
  if (!lastState) return;
  pushCfg({ tracking_enabled: !lastState.tracking_enabled });
}

function toggleEsp() {
  if (!lastState) return;
  const next = !lastState.esp32_enabled;
  pushCfg({ esp32_url: document.getElementById('espUrl').value.trim(), esp32_enabled: next });
}

function switchCam() {
  const src = document.getElementById('camSrc').value.trim() || '0';
  pushCfg({ camera_source: src });
}

window.addEventListener('keydown', e => {
  if (e.code === 'Space' && (!e.target || (e.target.tagName !== 'INPUT' && e.target.tagName !== 'TEXTAREA'))) {
    e.preventDefault();
    doAction('car_stop');
  }
});

function resetParams() {
  document.getElementById('rngDz').value = 3;
  document.getElementById('lblDz').textContent = '3%';
  document.getElementById('rngKpP').value = 18;
  document.getElementById('lblKpP').textContent = '18';
  document.getElementById('rngKpT').value = 14;
  document.getElementById('lblKpT').textContent = '14';
  pushCfg({ deadzone: 0.03, kp_pan: 18, kp_tilt: 14, invert_pan: false, invert_tilt: false, mirror_view: true });
}

function renderState(s) {
  lastState = s;
  const pillCam = document.getElementById('pillCam');
  pillCam.className = 'pill ' + (s.camera_ok ? 'ok' : 'warn');
  pillCam.querySelector('span').textContent = s.camera_ok ? '摄像头在线' : '摄像头异常';

  const pillTrack = document.getElementById('pillTrack');
  if (!s.tracking_enabled) {
    pillTrack.className = 'pill warn';
    pillTrack.querySelector('span').textContent = '追踪已暂停';
  } else if (s.locked) {
    pillTrack.className = 'pill ok';
    pillTrack.querySelector('span').textContent = s.target_kind === 'hand' ? '👋 已锁定你的手' : (s.target_is_master ? '已锁定主人' : '已锁定人脸');
  } else {
    pillTrack.className = 'pill';
    pillTrack.querySelector('span').textContent = '搜寻目标中';
  }

  const pillEsp = document.getElementById('pillEsp');
  const btnEsp = document.getElementById('btnEspToggle');
  if (!s.esp32_enabled) {
    pillEsp.className = 'pill';
    pillEsp.querySelector('span').textContent = '虚拟云台模拟';
    btnEsp.textContent = '连接云台';
    document.getElementById('espSub').textContent = '当前仅本地模拟（无需板子）';
  } else if (s.esp32_online) {
    pillEsp.className = 'pill ok';
    pillEsp.querySelector('span').textContent = 'ESP32 真机在线';
    btnEsp.textContent = '断开云台';
    document.getElementById('espSub').textContent = '已实时驱动 ' + s.esp32_url;
  } else {
    pillEsp.className = 'pill warn';
    pillEsp.querySelector('span').textContent = 'ESP32 连接重试中';
    btnEsp.textContent = '断开云台';
    document.getElementById('espSub').textContent = s.esp32_error || '等待 ESP32 上线...';
  }

  document.getElementById('hudFps').textContent = `FPS: ${s.fps.toFixed(1)}`;
  document.getElementById('hudMs').textContent = `推理: ${s.inf_ms.toFixed(1)} ms`;
  document.getElementById('hudOffset').textContent = `偏移: dx ${s.dx >= 0 ? '+' : ''}${s.dx.toFixed(2)} / dy ${s.dy >= 0 ? '+' : ''}${s.dy.toFixed(2)}`;
  document.getElementById('toastTxt').textContent = s.toast || '';
  document.getElementById('faceCntTxt').textContent = `画面人脸: ${s.faces_count}`;

  document.getElementById('mPan').textContent = `${s.pan.toFixed(1)}°`;
  document.getElementById('mTilt').textContent = `${s.tilt.toFixed(1)}°`;
  document.getElementById('mSim').textContent = s.best_sim.toFixed(2);
  document.getElementById('mInf').textContent = `${s.inf_ms.toFixed(1)} ms`;

  document.getElementById('vPan').textContent = `${s.pan.toFixed(1)}°`;
  document.getElementById('vTilt').textContent = `${s.tilt.toFixed(1)}°`;
  const panPct = ((s.pan - 15) / (165 - 15)) * 100;
  const tiltPct = ((s.tilt - 45) / (140 - 45)) * 100;
  document.getElementById('barPan').style.width = `${Math.max(0, Math.min(100, panPct))}%`;
  document.getElementById('barTilt').style.width = `${Math.max(0, Math.min(100, tiltPct))}%`;

  const dotX = ((165 - s.pan) / (165 - 15)) * 100;
  const dotY = ((140 - s.tilt) / (140 - 45)) * 100;
  const dot = document.getElementById('radarDot');
  dot.style.left = `${Math.max(4, Math.min(96, dotX))}%`;
  dot.style.top = `${Math.max(4, Math.min(96, dotY))}%`;

  document.getElementById('btnPause').textContent = s.tracking_enabled ? '⏸ 暂停追踪' : '▶ 继续追踪';
  document.getElementById('enrolledTag').textContent = `已录入样本: ${s.enrolled_count}`;
  document.getElementById('simValTxt').textContent = `${s.best_sim.toFixed(2)} (阈值 ${s.match_thresh.toFixed(2)})`;
  document.getElementById('barSim').style.width = `${Math.max(0, Math.min(100, s.best_sim * 100))}%`;

  document.getElementById('chkMasterOnly').checked = s.master_only;
  document.getElementById('chkAutoSearch').checked = s.auto_search;
  document.getElementById('chkMirror').checked = s.mirror_view;
  document.getElementById('chkInvPan').checked = s.invert_pan;
  document.getElementById('chkInvTilt').checked = s.invert_tilt;
  document.getElementById('chkDirectMap').checked = !!s.direct_map;

  document.getElementById('btnModeHand').className = 'btn' + (s.track_mode === 'hand' ? ' pink' : '');
  document.getElementById('btnModeAuto').className = 'btn' + (s.track_mode === 'auto' ? ' primary' : '');
  document.getElementById('btnModeFace').className = 'btn' + (s.track_mode === 'face' ? ' green' : '');

  document.getElementById('chkCarFollow').checked = !!s.car_follow_enabled;
  document.getElementById('chkCarFwd').checked = !!s.car_drive_forward;
  document.getElementById('chkCarInvSt').checked = !!s.car_invert_steer;
  document.getElementById('carStatSub').textContent = s.car_status || '待机';
  document.getElementById('lblFaceRatio').textContent = Math.round((s.face_ratio || 0) * 100) + '%';
  if (s.esp32_online && s.esp32_rtt_ms > 0) {
    document.getElementById('espSub').textContent = `已直连 ${s.esp32_url} (${Math.round(s.esp32_rtt_ms)}ms)`;
  }
}

// 点击虚拟云台雷达手动控制角度
const radar = document.getElementById('radarBox');
let dragging = false;
function radarToGimbal(ev) {
  const rect = radar.getBoundingClientRect();
  const rx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
  const ry = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
  const pan = 165 - rx * (165 - 15);
  const tilt = 140 - ry * (140 - 45);
  postJson('/api/manual', { pan, tilt }).then(renderState);
}
radar.addEventListener('mousedown', e => { dragging = true; radarToGimbal(e); });
window.addEventListener('mousemove', e => { if (dragging) radarToGimbal(e); });
window.addEventListener('mouseup', () => { dragging = false; });

async function poll() {
  try {
    const r = await fetch('/api/state');
    if (r.ok) renderState(await r.json());
  } catch (e) {}
  setTimeout(poll, 160);
}
poll();
</script>
</body>
</html>
"""


def make_handler(engine: TrackerEngine):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # 保持控制台干净

        def _send_json(self, obj: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/" or self.path.startswith("/?"):
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/state":
                self._send_json(engine.get_state())
            elif self.path.startswith("/video_feed"):
                self.send_response(HTTPStatus.OK)
                self.send_header("Age", "0")
                self.send_header("Cache-Control", "no-cache, private")
                self.send_header("Pragma", "no-cache")
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                last_id = -1
                try:
                    while True:
                        fid, jpg = engine.wait_next_jpeg(last_id, timeout=1.0)
                        if jpg is None or fid == last_id:
                            continue
                        last_id = fid
                        header = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            b"Content-Length: " + str(len(jpg)).encode("ascii") + b"\r\n\r\n"
                        )
                        self.wfile.write(header + jpg + b"\r\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = {}
            if self.path == "/api/config":
                self._send_json(engine.update_config(body))
            elif self.path == "/api/action":
                self._send_json(engine.run_action(str(body.get("action", ""))))
            elif self.path == "/api/manual":
                self._send_json(engine.manual_move(body.get("pan"), body.get("tilt")))
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="星瞳云台人脸跟踪可视化控制台")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1（改 0.0.0.0 可手机访问）")
    parser.add_argument("--port", type=int, default=8765, help="端口，默认 8765")
    parser.add_argument("--camera", type=int, default=0, help="摄像头索引，默认 0")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    engine = TrackerEngine(camera_index=args.camera)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(engine))
    url = f"http://127.0.0.1:{args.port}"
    print(f"========================================================")
    print(f" 星瞳云台人脸跟踪可视化控制台已启动: {url}")
    print(f" 按 Ctrl+C 停止服务")
    print(f"========================================================")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.close()


if __name__ == "__main__":
    main()
