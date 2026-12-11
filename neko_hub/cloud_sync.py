"""Lightweight Mode B background mirror sync from OPPO PHJ110 neko-hub to Neko Cloud (stdlib HTTP)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Any

from PIL import Image, ImageOps

from db import HubDB, MAX_SAFE_VOLUME

logger = logging.getLogger("neko_hub.cloud_sync")


def _compress_photo(path: str, max_width: int = 1280, quality: int = 78) -> bytes | None:
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            if w > max_width:
                new_h = max(1, int(h * max_width / w))
                img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            return buf.getvalue()
    except Exception as exc:
        logger.warning("compress photo failed (%s): %s", path, exc)
        return None


def _http_post(url: str, data: bytes, headers: dict[str, str], timeout: float = 15.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()
    except Exception as exc:
        logger.warning("http post %s error: %s", url, exc)
        return 0, b""


class CloudSyncManager:
    def __init__(
        self,
        db: HubDB,
        weather: Any,
        sentry: Any,
        mcp_client: Any,
        interval_sec: int = 180,
    ) -> None:
        self.url = (os.environ.get("CLOUD_SYNC_URL") or "").strip().rstrip("/")
        self.token = (os.environ.get("CLOUD_SYNC_TOKEN") or "").strip()
        self.db = db
        self.weather = weather
        self.sentry = sentry
        self.mcp_client = mcp_client
        self.interval_sec = max(60, int(interval_sec))
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._last_hash = ""
        self._last_push_ts = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.token)

    def start(self) -> None:
        if not self.enabled:
            logger.info("cloud_sync disabled (CLOUD_SYNC_URL/TOKEN not configured)")
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="neko_cloud_sync")
            logger.info("cloud_sync started -> %s (every %ds)", self.url, self.interval_sec)

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def notify_change(self) -> None:
        if self.enabled:
            self._last_hash = ""
            self._wake.set()

    async def _build_snapshot(self) -> dict[str, Any]:
        cfg = self.db.get_settings()
        city = cfg.get("city") or "深圳"
        try:
            w = await self.weather.get_weather(city)
        except Exception:
            w = {"summary": f"{city}天气暂不可用"}
        today_todos = self.db.list_todos(only_today=True, include_done=False)
        todo_texts = [t["content"] for t in today_todos[:3]]
        weather_str = w.get("summary") or f"{city}天气暂不可用"
        full_brief = (
            f"{weather_str}。今日待办：{'；'.join(todo_texts)}"
            if todo_texts
            else f"{weather_str}。今日暂无待办"
        )
        bridge = await self.sentry.fetch_bridge_health()
        sentry_st = self.sentry.get_status()
        caps = self.db.list_captures(limit=60)
        return {
            "health": {
                "ok": True,
                "service": "neko-hub",
                "max_safe_volume": MAX_SAFE_VOLUME,
                "mcp": {
                    "connected": self.mcp_client.connected,
                    "configured": bool(self.mcp_client.endpoint),
                    "last_error": self.mcp_client.last_error,
                },
                "bridge": bridge,
                "sentry": sentry_st,
            },
            "morning_brief": {
                "ok": True,
                "city": city,
                "weather": w,
                "today_todos": today_todos,
                "brief": full_brief,
                "wakeup_playlist": cfg.get("wakeup_playlist", "周杰伦"),
                "wakeup_volume": int(cfg.get("wakeup_volume", "15")),
            },
            "settings": {"ok": True, "settings": cfg, "max_safe_volume": MAX_SAFE_VOLUME},
            "ledger_today": {
                "ok": True,
                "summary": self.db.ledger_summary(period="today"),
                "items": self.db.list_ledger(period="today", limit=40),
            },
            "ledger_month": {
                "ok": True,
                "summary": self.db.ledger_summary(period="month"),
                "items": self.db.list_ledger(period="month", limit=60),
            },
            "todos": {"ok": True, "items": self.db.list_todos(only_today=False, include_done=True)},
            "memories": {"ok": True, "items": self.db.list_memories(query="", limit=100)},
            "sentry_status": {"ok": True, "sentry": sentry_st},
            "captures": {"ok": True, "items": caps},
        }

    async def _push_once(self) -> None:
        snap = await self._build_snapshot()
        core_digest = hashlib.sha256(
            json.dumps(
                {
                    "settings": snap["settings"],
                    "ledger_month": snap["ledger_month"],
                    "todos": snap["todos"],
                    "memories": snap["memories"],
                    "captures": snap["captures"],
                    "sentry_status": snap["sentry_status"],
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        now = time.monotonic()
        if core_digest == self._last_hash and (now - self._last_push_ts) < 600:
            return

        payload = json.dumps(snap, ensure_ascii=False).encode("utf-8")
        headers = {
            "X-Sync-Token": self.token,
            "Content-Type": "application/json; charset=utf-8",
        }
        status, body = await asyncio.to_thread(
            _http_post, f"{self.url}/api/sync/snapshot", payload, headers, 15.0
        )
        if status != 200:
            logger.warning("cloud_sync snapshot http %d: %s", status, body[:160])
            return
        self._last_hash = core_digest
        self._last_push_ts = now
        try:
            res = json.loads(body.decode("utf-8"))
        except Exception:
            return
        missing = res.get("missing_photos") or []
        for fn in missing:
            safe = os.path.basename(str(fn))
            full_path = self.db.captures_dir / safe
            if not full_path.is_file():
                continue
            compressed = await asyncio.to_thread(_compress_photo, str(full_path))
            if not compressed:
                continue
            p_status, _ = await asyncio.to_thread(
                _http_post,
                f"{self.url}/api/sync/photo/{safe}",
                compressed,
                {"X-Sync-Token": self.token, "Content-Type": "image/jpeg"},
                20.0,
            )
            if p_status == 200:
                logger.info("cloud_sync uploaded compressed photo %s (%d B)", safe, len(compressed))
            else:
                logger.warning("cloud_sync photo %s failed: %d", safe, p_status)

    async def _loop(self) -> None:
        await asyncio.sleep(5)
        while True:
            try:
                await self._push_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("cloud_sync error: %s", exc)
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.interval_sec)
                await asyncio.sleep(1.5)
            except asyncio.TimeoutError:
                pass
