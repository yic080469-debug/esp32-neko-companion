"""Pillow-based motion sentry manager with LAN photo gallery (no external CV deps)."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import time
from datetime import datetime
from typing import Any

import aiohttp
from PIL import Image, ImageChops

from db import HubDB
from xiaoai_guard import XiaoAiGuard

logger = logging.getLogger("neko_hub.sentry")


def _compute_motion_score(prev_img: Image.Image, cur_img: Image.Image) -> float:
    """Return percentage (0-100) of pixels whose grayscale delta exceeds 25."""
    diff = ImageChops.difference(prev_img, cur_img)
    pixels = diff.getdata()
    total = len(pixels)
    if total == 0:
        return 0.0
    changed = sum(1 for v in pixels if v > 25)
    mean_delta = sum(pixels) / total
    changed_pct = (changed * 100.0) / total
    return round(max(changed_pct, mean_delta * 1.2), 2)


def _prepare_frame(jpeg_bytes: bytes) -> Image.Image:
    with Image.open(io.BytesIO(jpeg_bytes)) as im:
        return im.convert("L").resize((160, 120), Image.Resampling.BILINEAR)


class SentryManager:
    """Manages disarmed idle state, armed motion capture loop, and manual snapshots."""

    def __init__(
        self,
        db: HubDB,
        xiaoai: XiaoAiGuard,
        cam_bridge_url: str | None = None,
    ) -> None:
        self.db = db
        self.xiaoai = xiaoai
        self.cam_bridge_url = (
            cam_bridge_url or os.environ.get("CAM_BRIDGE_URL") or "http://127.0.0.1:8092"
        ).rstrip("/")
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._prev_frame: Image.Image | None = None
        self._last_trigger_ts = 0.0
        self.camera_ready: bool | None = None
        self.last_error: str = ""
        self.last_score: float = 0.0
        self.last_check_at: str = ""

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def get_status(self) -> dict[str, Any]:
        cfg = self.db.get_settings()
        return {
            "enabled": cfg.get("sentry_enabled", "0") == "1",
            "interval_sec": int(cfg.get("sentry_interval_sec", "4") or 4),
            "threshold": float(cfg.get("sentry_threshold", "18.0") or 18.0),
            "cooldown_sec": int(cfg.get("sentry_cooldown_sec", "45") or 45),
            "xiaoai_warn": cfg.get("sentry_xiaoai_warn", "0") == "1",
            "camera_id": cfg.get("sentry_camera_id", "0"),
            "camera_url": cfg.get("camera_url", ""),
            "camera_ready": self.camera_ready,
            "last_error": self.last_error,
            "last_score": self.last_score,
            "last_check_at": self.last_check_at,
            "capture_count": len(self.db.list_captures(limit=250)),
        }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self.db.update_settings({"sentry_enabled": "1" if enabled else "0"})
        if not enabled:
            self._prev_frame = None
        return self.get_status()

    async def fetch_bridge_health(self) -> dict[str, Any]:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3.5)) as session:
                async with session.get(f"{self.cam_bridge_url}/health") as resp:
                    if resp.status == 200:
                        return await resp.json(content_type=None)
                    return {"ok": False, "error": f"HTTP {resp.status}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def _fetch_jpeg(self) -> tuple[bytes | None, str]:
        cfg = self.db.get_settings()
        custom_url = (cfg.get("camera_url") or "").strip()
        cam_id = (cfg.get("sentry_camera_id") or "0").strip()
        target = custom_url if custom_url else f"{self.cam_bridge_url}/snap?cam={cam_id}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0)) as session:
                async with session.get(target) as resp:
                    if resp.status != 200:
                        try:
                            err_json = await resp.json(content_type=None)
                            msg = err_json.get("error") or f"HTTP {resp.status}"
                        except Exception:
                            msg = f"HTTP {resp.status}"
                        return None, msg
                    raw = await resp.read()
                    if len(raw) < 1024:
                        return None, "snapshot smaller than 1KB"
                    return raw, ""
        except Exception as exc:
            return None, str(exc)

    def _save_jpeg(self, jpeg_bytes: bytes, trigger: str, score: float) -> dict[str, Any]:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        prefix = "manual" if trigger == "manual" else "sentry"
        filename = f"{prefix}_{ts}.jpg"
        dest = self.db.captures_dir / filename
        if dest.exists():
            filename = f"{prefix}_{ts}_{int(time.time() * 1000) % 1000}.jpg"
            dest = self.db.captures_dir / filename
        dest.write_bytes(jpeg_bytes)
        rec = self.db.add_capture(filename=filename, trigger=trigger, diff_score=score)
        self.db.prune_captures(max_keep=200)
        return rec

    async def take_manual_snapshot(self) -> dict[str, Any]:
        jpeg_bytes, err = await self._fetch_jpeg()
        if jpeg_bytes is None:
            self.camera_ready = False
            self.last_error = err
            return {"ok": False, "error": err}
        self.camera_ready = True
        self.last_error = ""
        self.last_check_at = datetime.now().strftime("%H:%M:%S")
        rec = self._save_jpeg(jpeg_bytes, trigger="manual", score=0.0)
        return {"ok": True, "capture": rec}

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.db.get_settings()
            if cfg.get("sentry_enabled", "0") != "1":
                self._prev_frame = None
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
                continue

            interval = max(2, min(60, int(cfg.get("sentry_interval_sec", "4") or 4)))
            threshold = max(3.0, min(80.0, float(cfg.get("sentry_threshold", "18.0") or 18.0)))
            cooldown = max(10, min(600, int(cfg.get("sentry_cooldown_sec", "45") or 45)))
            warn_enabled = cfg.get("sentry_xiaoai_warn", "0") == "1"

            jpeg_bytes, err = await self._fetch_jpeg()
            self.last_check_at = datetime.now().strftime("%H:%M:%S")

            if jpeg_bytes is None:
                self.camera_ready = False
                self.last_error = err
                self._prev_frame = None
                sleep_for = 15.0
            else:
                self.camera_ready = True
                self.last_error = ""
                sleep_for = float(interval)
                try:
                    cur_frame = _prepare_frame(jpeg_bytes)
                    if self._prev_frame is not None:
                        score = _compute_motion_score(self._prev_frame, cur_frame)
                        self.last_score = score
                        now = time.time()
                        if score >= threshold and (now - self._last_trigger_ts) >= cooldown:
                            self._last_trigger_ts = now
                            rec = self._save_jpeg(jpeg_bytes, trigger="motion", score=score)
                            logger.info("Sentry motion captured: %s score=%.2f", rec["filename"], score)
                            if warn_enabled:
                                asyncio.create_task(self.xiaoai.tts_warn("主人不在家哦，已记录画面"))
                    self._prev_frame = cur_frame
                except Exception as exc:
                    self.last_error = f"image parse error: {exc}"
                    self._prev_frame = None

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=sleep_for)
            except asyncio.TimeoutError:
                pass
