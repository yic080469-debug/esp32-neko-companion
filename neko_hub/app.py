"""FastAPI server for 24h neko-hub on OPPO PHJ110 (port 8091)."""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from cloud_sync import CloudSyncManager
from db import HubDB, MAX_SAFE_VOLUME
from mcp_client import HubMcpClient
from sentry import SentryManager
from weather import WeatherService
from xiaoai_guard import XiaoAiGuard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("neko_hub")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("NEKO_HUB_DATA_DIR") or (BASE_DIR / "data"))
STATIC_INDEX = BASE_DIR / "static" / "index.html"


def _load_env_file(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_env_file(DATA_DIR / ".env")
_load_env_file(BASE_DIR / ".env")

db = HubDB(DATA_DIR)
weather_svc = WeatherService(cache_ttl_sec=1800)
xiaoai = XiaoAiGuard(db=db)
sentry = SentryManager(db=db, xiaoai=xiaoai)
mcp_client = HubMcpClient(
    endpoint=os.environ.get("MCP_ENDPOINT", ""),
    db=db,
    weather=weather_svc,
    sentry=sentry,
    xiaoai=xiaoai,
)
cloud_sync = CloudSyncManager(
    db=db,
    weather=weather_svc,
    sentry=sentry,
    mcp_client=mcp_client,
)


def _utf8_truncate(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sentry.start()
    mcp_client.start()
    cloud_sync.start()
    logger.info("neko-hub started (data_dir=%s)", DATA_DIR)
    try:
        yield
    finally:
        await cloud_sync.stop()
        await mcp_client.stop()
        await sentry.stop()
        db.close()


app = FastAPI(title="Neko Hub", version="1.1.0", lifespan=lifespan)

# ---- In-memory Cloud Reverse-Poll Relay for ESP32 & Windows PC ----
_ESP32_STATE: dict[str, Any] = {}
_ESP32_LAST_SEEN: float = 0.0
_ESP32_QUEUE: deque[dict[str, Any]] = deque(maxlen=32)

_PC_STATE: dict[str, Any] = {}
_PC_LAST_SEEN: float = 0.0
_PC_QUEUE: deque[dict[str, Any]] = deque(maxlen=32)


@app.post("/api/esp32/poll")
async def esp32_poll(payload: dict[str, Any]) -> dict[str, Any]:
    global _ESP32_STATE, _ESP32_LAST_SEEN
    if isinstance(payload, dict) and payload:
        _ESP32_STATE = payload
        esp_ip = str(payload.get("ip") or "").strip()
        if esp_ip and esp_ip != "0.0.0.0":
            url = f"http://{esp_ip}:{int(payload.get('port') or 8080)}"
            if db.get_setting("esp32_web_url") != url:
                db.update_settings({"esp32_web_url": url})
    _ESP32_LAST_SEEN = time.time()
    cmds: list[dict[str, Any]] = []
    while _ESP32_QUEUE:
        cmds.append(_ESP32_QUEUE.popleft())
    return {"ok": True, "commands": cmds}


@app.get("/api/esp32/state")
async def esp32_get_state() -> dict[str, Any]:
    age = (time.time() - _ESP32_LAST_SEEN) if _ESP32_LAST_SEEN > 0 else 999999.0
    return {
        "ok": True,
        "online": age < 15.0,
        "last_seen_sec": round(age, 1) if _ESP32_LAST_SEEN > 0 else None,
        "pending_commands": len(_ESP32_QUEUE),
        "state": _ESP32_STATE,
    }


@app.post("/api/esp32/cmd")
async def esp32_enqueue_cmd(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("type") or "").strip()
    if kind not in ("desk", "led", "audio", "ota_url"):
        raise HTTPException(status_code=400, detail="type must be desk, led, audio, or ota_url")
    item = {"type": kind, "payload": payload.get("payload") or {}, "ts": round(time.time(), 2)}
    _ESP32_QUEUE.append(item)
    return {"ok": True, "queued": len(_ESP32_QUEUE)}


@app.post("/api/pc/poll")
async def pc_poll(payload: dict[str, Any]) -> dict[str, Any]:
    global _PC_STATE, _PC_LAST_SEEN
    if isinstance(payload, dict) and payload:
        _PC_STATE = payload
        lan_url = str(payload.get("lan_url") or "").strip()
        if lan_url.startswith("http://") and db.get_setting("pc_web_url") != lan_url:
            db.update_settings({"pc_web_url": lan_url})
    _PC_LAST_SEEN = time.time()
    cmds: list[dict[str, Any]] = []
    while _PC_QUEUE:
        cmds.append(_PC_QUEUE.popleft())
    return {"ok": True, "commands": cmds}


@app.get("/api/pc/state")
async def pc_get_state() -> dict[str, Any]:
    age = (time.time() - _PC_LAST_SEEN) if _PC_LAST_SEEN > 0 else 999999.0
    return {
        "ok": True,
        "online": age < 15.0,
        "last_seen_sec": round(age, 1) if _PC_LAST_SEEN > 0 else None,
        "pending_commands": len(_PC_QUEUE),
        "state": _PC_STATE,
    }


@app.post("/api/pc/cmd")
async def pc_enqueue_cmd(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("type") or "").strip()
    if kind not in ("volume", "media", "power", "open", "apps_save"):
        raise HTTPException(status_code=400, detail="invalid pc command type")
    item = {"type": kind, "payload": payload.get("payload") or {}, "ts": round(time.time(), 2)}
    _PC_QUEUE.append(item)
    return {"ok": True, "queued": len(_PC_QUEUE)}


class WakeupReq(BaseModel):
    delay_sec: int | None = None


class LedgerReq(BaseModel):
    amount: float
    category: str = "其他"
    note: str = ""
    entry_type: str = "expense"


class TodoReq(BaseModel):
    content: str
    is_today: bool = True


class TodoPatchReq(BaseModel):
    done: bool


class MemoryReq(BaseModel):
    content: str
    category: str = "日常"


class SentryToggleReq(BaseModel):
    enabled: bool


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    if not STATIC_INDEX.is_file():
        raise HTTPException(status_code=404, detail="index.html missing")
    return FileResponse(STATIC_INDEX)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    bridge = await sentry.fetch_bridge_health()
    return {
        "ok": True,
        "service": "neko-hub",
        "max_safe_volume": MAX_SAFE_VOLUME,
        "mcp": {"connected": mcp_client.connected, "configured": bool(mcp_client.endpoint), "last_error": mcp_client.last_error},
        "bridge": bridge,
        "sentry": sentry.get_status(),
    }


@app.get("/api/morning-brief")
async def morning_brief(compact: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    cfg = db.get_settings()
    city = cfg.get("city") or "深圳"
    w = await weather_svc.get_weather(city)
    todos = db.list_todos(only_today=True, include_done=False)
    todo_texts = [t["content"] for t in todos[:3]]

    weather_str = w.get("summary") or f"{city}天气暂不可用"
    if todo_texts:
        todo_str = "；".join(todo_texts)
        full_brief = f"{weather_str}。今日待办：{todo_str}"
    else:
        full_brief = f"{weather_str}。今日暂无待办"

    if compact:
        compact_str = _utf8_truncate(full_brief, 180)
        return {"ok": True, "brief": compact_str, "city": city}

    return {
        "ok": True,
        "city": city,
        "weather": w,
        "today_todos": todos,
        "brief": full_brief,
        "wakeup_playlist": cfg.get("wakeup_playlist", "周杰伦"),
        "wakeup_volume": int(cfg.get("wakeup_volume", "15")),
    }


@app.post("/api/alarm/wakeup")
async def alarm_wakeup(req: WakeupReq | None = None) -> dict[str, Any]:
    delay = req.delay_sec if req is not None else None
    return xiaoai.schedule_wakeup_music(delay_sec=delay)


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return {"ok": True, "settings": db.get_settings(), "max_safe_volume": MAX_SAFE_VOLUME}


@app.post("/api/settings")
async def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    updated = db.update_settings(payload)
    cloud_sync.notify_change()
    return {"ok": True, "settings": updated, "max_safe_volume": MAX_SAFE_VOLUME}


@app.post("/api/device/checkin")
async def device_checkin(payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for k in ("esp32_web_url", "pc_web_url"):
        val = str(payload.get(k) or "").strip()
        if val.startswith(("http://", "https://")) and len(val) <= 128:
            updates[k] = val.rstrip("/")
    if updates:
        db.update_settings(updates)
        cloud_sync.notify_change()
    return {"ok": True, "updated": updates}


@app.get("/api/playlists")
async def get_playlists() -> dict[str, Any]:
    return await xiaoai.list_playlists()


@app.get("/api/xiaoai/volume")
async def get_xiaoai_volume() -> dict[str, Any]:
    return await xiaoai.get_volume()


@app.post("/api/xiaoai/volume")
async def set_xiaoai_volume(payload: dict[str, Any]) -> dict[str, Any]:
    vol = payload.get("volume")
    if vol is None:
        raise HTTPException(status_code=400, detail="volume is required")
    enforce_cap = bool(payload.get("enforce_cap", False))
    return await xiaoai.set_volume(vol, enforce_cap=enforce_cap)


@app.get("/api/xiaoai/status")
async def get_xiaoai_status() -> dict[str, Any]:
    st = await xiaoai.get_playing()
    vol = await xiaoai.get_volume()
    st["volume"] = vol.get("volume")
    return st


@app.post("/api/xiaoai/cmd")
async def run_xiaoai_cmd(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip()
    query = str(payload.get("query") or "").strip()
    if action == "stop":
        return await xiaoai.stop()
    if action == "next":
        return await xiaoai.send_cmd("下一首")
    if action == "prev":
        return await xiaoai.send_cmd("上一首")
    if action == "resume":
        return await xiaoai.send_cmd("播放歌曲")
    if action == "play":
        return await xiaoai.send_cmd(f"播放歌曲 {query}" if query else "播放歌曲")
    if action == "play_playlist":
        return await xiaoai.play_playlist(query or "周杰伦")
    if action == "mode" and query in ("单曲循环", "全部循环", "随机播放", "顺序播放"):
        return await xiaoai.send_cmd(query)
    raise HTTPException(status_code=400, detail="unsupported action")


@app.get("/api/ledger")
async def list_ledger(period: str = "month", limit: int = 50) -> dict[str, Any]:
    return {
        "ok": True,
        "summary": db.ledger_summary(period=period),
        "items": db.list_ledger(period=period, limit=max(1, min(limit, 200))),
    }


@app.post("/api/ledger")
async def add_ledger(req: LedgerReq) -> dict[str, Any]:
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="amount must be > 0")
    rec = db.add_ledger(
        amount=req.amount,
        category=req.category,
        note=req.note,
        entry_type=req.entry_type,
    )
    cloud_sync.notify_change()
    return {"ok": True, "item": rec}


@app.delete("/api/ledger/{entry_id}")
async def delete_ledger(entry_id: int) -> dict[str, Any]:
    ok = db.delete_ledger(entry_id)
    if ok:
        cloud_sync.notify_change()
    return {"ok": ok}


@app.get("/api/todos")
async def list_todos(only_today: bool = False) -> dict[str, Any]:
    return {"ok": True, "items": db.list_todos(only_today=only_today, include_done=True)}


@app.post("/api/todos")
async def add_todo(req: TodoReq) -> dict[str, Any]:
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="content is empty")
    item = db.add_todo(req.content, is_today=req.is_today)
    cloud_sync.notify_change()
    return {"ok": True, "item": item}


@app.patch("/api/todos/{todo_id}")
async def patch_todo(todo_id: int, req: TodoPatchReq) -> dict[str, Any]:
    ok = db.set_todo_done(todo_id, req.done)
    if ok:
        cloud_sync.notify_change()
    return {"ok": ok}


@app.delete("/api/todos/{todo_id}")
async def delete_todo(todo_id: int) -> dict[str, Any]:
    ok = db.delete_todo(todo_id)
    if ok:
        cloud_sync.notify_change()
    return {"ok": ok}


@app.get("/api/memories")
async def list_memories(q: str = "") -> dict[str, Any]:
    return {"ok": True, "items": db.list_memories(query=q, limit=100)}


@app.post("/api/memories")
async def add_memory(req: MemoryReq) -> dict[str, Any]:
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="content is empty")
    item = db.add_memory(req.content, category=req.category)
    cloud_sync.notify_change()
    return {"ok": True, "item": item}


@app.delete("/api/memories/{mem_id}")
async def delete_memory(mem_id: int) -> dict[str, Any]:
    ok = db.delete_memory(mem_id)
    if ok:
        cloud_sync.notify_change()
    return {"ok": ok}


@app.get("/api/sentry/status")
async def sentry_status() -> dict[str, Any]:
    return {"ok": True, "sentry": sentry.get_status()}


@app.post("/api/sentry/toggle")
async def sentry_toggle(req: SentryToggleReq) -> dict[str, Any]:
    st = sentry.set_enabled(req.enabled)
    cloud_sync.notify_change()
    return {"ok": True, "sentry": st}


@app.post("/api/sentry/snap")
async def sentry_snap() -> dict[str, Any]:
    res = await sentry.take_manual_snapshot()
    cloud_sync.notify_change()
    return res


@app.get("/api/sentry/captures")
async def sentry_captures(limit: int = 60) -> dict[str, Any]:
    return {"ok": True, "items": db.list_captures(limit=max(1, min(limit, 200)))}


@app.delete("/api/sentry/captures/{cap_id}")
async def delete_capture(cap_id: int) -> dict[str, Any]:
    ok = db.delete_capture(cap_id)
    if ok:
        cloud_sync.notify_change()
    return {"ok": ok}


@app.get("/captures/{filename}")
async def serve_capture(filename: str) -> FileResponse:
    safe_name = os.path.basename(filename)
    path = db.captures_dir / safe_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="capture not found")
    return FileResponse(path, media_type="image/jpeg")


if __name__ == "__main__":
    host = os.environ.get("NEKO_HUB_HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = int(os.environ.get("NEKO_HUB_PORT", "8091"))
    uvicorn.run(app, host=host, port=port, log_level="info")
