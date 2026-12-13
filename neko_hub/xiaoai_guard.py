"""XiaoMusic client with hard <= 15% volume safety guard."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import aiohttp

from db import HubDB, MAX_SAFE_VOLUME, clamp_volume

logger = logging.getLogger("neko_hub.xiaoai")


class XiaoAiGuard:
    """Async XiaoMusic controller enforcing volume <= 15 and wakeup playback."""

    def __init__(
        self,
        db: HubDB,
        xiaomusic_url: str | None = None,
        did: str | None = None,
    ) -> None:
        self.db = db
        self.base_url = (xiaomusic_url or os.environ.get("XIAOMUSIC_URL") or "http://127.0.0.1:8090").rstrip("/")
        self.did = (did or os.environ.get("XIAOMUSIC_DID") or "2120882838").strip()
        self._wakeup_task: asyncio.Task[None] | None = None

    def _safe_cap(self) -> int:
        cfg = self.db.get_settings()
        return clamp_volume(cfg.get("max_xiaoai_volume", MAX_SAFE_VOLUME), MAX_SAFE_VOLUME)

    async def _req(self, method: str, path: str, json_body: dict[str, Any] | None = None, timeout: float = 5.0) -> tuple[bool, Any]:
        url = f"{self.base_url}{path}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                async with session.request(method, url, json=json_body) as resp:
                    text = await resp.text()
                    if resp.status >= 400:
                        return False, f"HTTP {resp.status}: {text[:160]}"
                    try:
                        return True, await resp.json(content_type=None)
                    except Exception:
                        return True, text
        except Exception as exc:
            return False, str(exc)

    async def get_volume(self) -> dict[str, Any]:
        ok, res = await self._req("GET", f"/getvolume?did={self.did}", timeout=4.0)
        vol = None
        if ok and isinstance(res, dict) and "volume" in res:
            try:
                vol = int(res["volume"])
            except (TypeError, ValueError):
                vol = None
        return {"ok": ok and vol is not None, "volume": vol, "max_xiaoai_volume": self._safe_cap(), "detail": res}

    async def set_volume(self, volume: Any, enforce_cap: bool = True) -> dict[str, Any]:
        cap = self._safe_cap() if enforce_cap else MAX_SAFE_VOLUME
        safe_vol = clamp_volume(volume, cap)
        ok, res = await self._req("POST", "/setvolume", {"did": self.did, "volume": safe_vol})
        return {"ok": ok, "volume": safe_vol, "max_safe_volume": cap, "detail": res}

    async def play_playlist(self, playlist: str) -> dict[str, Any]:
        name = (playlist or "周杰伦").strip() or "周杰伦"
        ok, res = await self._req("POST", "/cmd", {"did": self.did, "cmd": f"播放列表 {name}"})
        return {"ok": ok, "playlist": name, "detail": res}

    async def get_playing(self) -> dict[str, Any]:
        ok, res = await self._req("GET", f"/playingmusic?did={self.did}", timeout=4.0)
        if ok and isinstance(res, dict) and res.get("ret") == "OK":
            return {
                "ok": True,
                "is_playing": bool(res.get("is_playing")),
                "cur_music": res.get("cur_music") or "",
                "cur_playlist": res.get("cur_playlist") or "",
                "offset": int(res.get("offset") or 0),
                "duration": int(res.get("duration") or 0),
            }
        return {"ok": False, "is_playing": False, "cur_music": "", "cur_playlist": "", "detail": res}

    async def send_cmd(self, cmd: str) -> dict[str, Any]:
        ok, res = await self._req("POST", "/cmd", {"did": self.did, "cmd": cmd})
        return {"ok": ok, "cmd": cmd, "detail": res}

    async def stop(self) -> dict[str, Any]:
        ok, res = await self._req("POST", "/device/stop", {"did": self.did})
        return {"ok": ok, "detail": res}

    async def list_playlists(self) -> dict[str, Any]:
        ok, res = await self._req("GET", "/musiclist", timeout=4.0)
        if not ok or not isinstance(res, dict):
            return {"ok": False, "playlists": [], "detail": res}
        items = [
            {"name": k, "count": len(v) if isinstance(v, list) else 0}
            for k, v in res.items()
        ]
        return {"ok": True, "playlists": items}

    async def tts_warn(self, text: str) -> dict[str, Any]:
        safe_vol = clamp_volume(self._safe_cap(), MAX_SAFE_VOLUME)
        await self.set_volume(safe_vol)
        clean = (text or "主人，有人进入房间啦").strip()[:80]
        ok, res = await self._req("POST", "/cmd", {"did": self.did, "cmd": f"tts:{clean}"})
        return {"ok": ok, "volume": safe_vol, "detail": res}

    async def trigger_wakeup_now(self) -> dict[str, Any]:
        cfg = self.db.get_settings()
        playlist = cfg.get("wakeup_playlist") or "周杰伦"
        vol = clamp_volume(cfg.get("wakeup_volume", MAX_SAFE_VOLUME), self._safe_cap())
        vol_res = await self.set_volume(vol)
        await asyncio.sleep(0.3)
        play_res = await self.play_playlist(playlist)
        logger.info("Wakeup music triggered: playlist=%s volume=%d ok=%s", playlist, vol, play_res["ok"])
        return {
            "ok": bool(vol_res["ok"] and play_res["ok"]),
            "playlist": playlist,
            "volume": vol,
            "volume_result": vol_res,
            "play_result": play_res,
        }

    def schedule_wakeup_music(self, delay_sec: int | None = None) -> dict[str, Any]:
        cfg = self.db.get_settings()
        if delay_sec is None:
            try:
                delay_sec = int(cfg.get("wakeup_delay_sec", "12"))
            except ValueError:
                delay_sec = 12
        delay = max(0, min(60, int(delay_sec)))
        playlist = cfg.get("wakeup_playlist") or "周杰伦"
        vol = clamp_volume(cfg.get("wakeup_volume", MAX_SAFE_VOLUME), self._safe_cap())

        if self._wakeup_task and not self._wakeup_task.done():
            self._wakeup_task.cancel()

        async def _runner() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.trigger_wakeup_now()
            except asyncio.CancelledError:
                logger.info("Previous pending wakeup music task superseded")
            except Exception as exc:
                logger.warning("Wakeup music task error: %s", exc)

        self._wakeup_task = asyncio.create_task(_runner())
        return {
            "ok": True,
            "scheduled": True,
            "delay_sec": delay,
            "playlist": playlist,
            "volume": vol,
        }
