"""Neko Cloud Portal — RBAC Multi-User AI Workspace + Mode A/B Home Hub Gateway."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import shutil
import socket
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from PIL import Image, ImageOps

from ai_agent import AIAgentManager
from auth_rbac import PERMISSION_GROUPS, RBACManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("neko_cloud")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("NEKO_CLOUD_DATA_DIR") or (BASE_DIR / "data"))
CAPTURES_DIR = DATA_DIR / "captures"
DB_PATH = DATA_DIR / "mirror.db"
STATIC_INDEX = BASE_DIR / "static" / "index.html"

CN_TZ = timezone(timedelta(hours=8))


def _load_env(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_env(BASE_DIR / ".env")
_load_env(DATA_DIR / ".env")

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"
PORTAL_PASSWORD = os.environ.get("PORTAL_PASSWORD", "")
COOKIE_SECRET = os.environ.get("COOKIE_SECRET", "") or hashlib.sha256(
    (PORTAL_PASSWORD + ":neko-cloud-cookie").encode("utf-8")
).hexdigest()
SYNC_TOKEN = os.environ.get("SYNC_TOKEN", "")
DEVICE_API_TOKEN = os.environ.get("DEVICE_API_TOKEN", "").strip()
DEVICE_ALLOWED_PATHS = (
    "/cmd",
    "/playingmusic",
    "/device/stop",
    "/setvolume",
    "/getvolume",
    "/musiclist",
    "/hub/api/morning-brief",
    "/hub/api/alarm/wakeup",
    "/hub/api/device/checkin",
    "/hub/api/esp32/poll",
    "/hub/api/pc/poll",
)
NEKO_HUB_UPSTREAM = os.environ.get("NEKO_HUB_UPSTREAM", "http://127.0.0.1:18091").rstrip("/")
XIAOMUSIC_HOST = os.environ.get("XIAOMUSIC_HOST", "127.0.0.1")
XIAOMUSIC_PORT = int(os.environ.get("XIAOMUSIC_PORT", "18090"))
MAX_CACHED_CAPTURES = max(20, int(os.environ.get("MAX_CACHED_CAPTURES", "200")))
COOKIE_NAME = "neko_cloud_session"
SESSION_TTL_SEC = 30 * 24 * 3600
MAX_SAFE_VOLUME = 100

DATA_DIR.mkdir(parents=True, exist_ok=True)
CAPTURES_DIR.mkdir(parents=True, exist_ok=True)

_DB_LOCK = threading.Lock()
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_LOCK = threading.Lock()


def _now_str() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kv_mirror (
            key TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


_CONN = _init_db()
rbac = RBACManager(conn=_CONN, db_lock=_DB_LOCK, cookie_secret=COOKIE_SECRET, session_ttl_sec=SESSION_TTL_SEC)
rbac.ensure_default_admin(ADMIN_USERNAME, PORTAL_PASSWORD)


def mirror_set_many(items: dict[str, Any], sync_source: str = "live") -> str:
    ts = _now_str()
    with _DB_LOCK:
        for k, v in items.items():
            if v is None:
                continue
            _CONN.execute(
                """
                INSERT INTO kv_mirror (key, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at
                """,
                (k, json.dumps(v, ensure_ascii=False), ts),
            )
        _CONN.execute(
            """
            INSERT INTO kv_mirror (key, payload, updated_at)
            VALUES ('_meta', ?, ?)
            ON CONFLICT(key) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at
            """,
            (json.dumps({"last_sync_at": ts, "source": sync_source}, ensure_ascii=False), ts),
        )
        _CONN.commit()
    return ts


def mirror_get_all() -> tuple[dict[str, Any], dict[str, Any]]:
    with _DB_LOCK:
        rows = _CONN.execute("SELECT key, payload, updated_at FROM kv_mirror").fetchall()
    data: dict[str, Any] = {}
    meta: dict[str, Any] = {"last_sync_at": None, "source": None}
    for k, payload, updated_at in rows:
        try:
            val = json.loads(payload)
        except Exception:
            continue
        if k == "_meta":
            meta = val
        else:
            data[k] = val
    return data, meta


def _safe_filename(name: str) -> str:
    base = os.path.basename(name or "").strip()
    if not base or base in {".", ".."} or "/" in base or "\\" in base:
        raise HTTPException(status_code=400, detail="invalid filename")
    return base


def _compress_jpeg(raw: bytes, max_width: int = 1280, quality: int = 78) -> bytes:
    try:
        with Image.open(io.BytesIO(raw)) as img:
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
        logger.warning("JPEG compression skipped: %s", exc)
        return raw


def _prune_captures() -> None:
    files = sorted(
        (p for p in CAPTURES_DIR.iterdir() if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[MAX_CACHED_CAPTURES:]:
        try:
            old.unlink()
        except OSError:
            pass


def _save_capture(filename: str, raw: bytes) -> int:
    safe = _safe_filename(filename)
    out = _compress_jpeg(raw) if len(raw) > 220_000 else raw
    target = CAPTURES_DIR / safe
    tmp = CAPTURES_DIR / f".{safe}.tmp"
    tmp.write_bytes(out)
    tmp.replace(target)
    _prune_captures()
    return len(out)


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if xff:
        return xff
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def _check_rate_limit(ip: str) -> None:
    now = time.time()
    with _LOGIN_LOCK:
        hits = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 600]
        _LOGIN_FAILS[ip] = hits
        if len(hits) >= 8:
            raise HTTPException(status_code=429, detail="尝试次数过多，请 10 分钟后再试")


def _record_login_fail(ip: str) -> None:
    now = time.time()
    with _LOGIN_LOCK:
        hits = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 600]
        hits.append(now)
        _LOGIN_FAILS[ip] = hits


def get_current_user(request: Request) -> dict[str, Any]:
    user = rbac.verify_session(request.cookies.get(COOKIE_NAME))
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")
    return user


def require_perm(perm_key: str):
    def _checker(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if not rbac.has_perm(user, perm_key):
            raise HTTPException(status_code=403, detail=f"当前账号缺少权限（{perm_key}），请联系管理员开通")
        return user

    return _checker


def require_sync_token(x_sync_token: str | None = Header(default=None)) -> None:
    if not SYNC_TOKEN or not x_sync_token or not hmac.compare_digest(x_sync_token, SYNC_TOKEN):
        raise HTTPException(status_code=401, detail="invalid sync token")


def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=rbac.sign_session(user),
        max_age=SESSION_TTL_SEC,
        httponly=True,
        samesite="lax",
        path="/",
    )


def _tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _ecs_stats() -> dict[str, Any]:
    mem_total = mem_avail = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1]) // 1024
            elif line.startswith("MemAvailable:"):
                mem_avail = int(line.split()[1]) // 1024
    except Exception:
        pass
    disk = shutil.disk_usage(str(DATA_DIR))
    cached_files = [p for p in CAPTURES_DIR.iterdir() if p.is_file()]
    cache_bytes = sum(p.stat().st_size for p in cached_files)
    return {
        "mem_total_mb": mem_total,
        "mem_used_mb": max(0, mem_total - mem_avail),
        "mem_avail_mb": mem_avail,
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_used_pct": round(disk.used * 100 / max(1, disk.total), 1),
        "cached_photos": len(cached_files),
        "cached_photos_mb": round(cache_bytes / (1024**2), 2),
    }


async def _fetch_json(client: httpx.AsyncClient, path: str, timeout: float = 4.0) -> Any:
    try:
        r = await client.get(f"{NEKO_HUB_UPSTREAM}{path}", timeout=timeout)
        if r.status_code == 200:
            return r.json()
    except Exception:
        return None
    return None


async def _proxy_write(method: str, path: str, json_body: Any = None, timeout: float = 12.0) -> Any:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.request(method, f"{NEKO_HUB_UPSTREAM}{path}", json=json_body)
    except Exception:
        raise HTTPException(status_code=503, detail="备用机当前离线，目前处于云端只读镜像模式")
    if r.status_code >= 400:
        detail = r.text
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=r.status_code, detail=detail)
    try:
        return r.json()
    except Exception:
        return {"ok": True}


async def _refresh_live_mirror(sections: list[str] | None = None) -> tuple[bool, dict[str, Any], str | None]:
    endpoints = {
        "health": "/api/health",
        "morning_brief": "/api/morning-brief",
        "settings": "/api/settings",
        "playlists": "/api/playlists",
        "ledger_today": "/api/ledger?period=today&limit=40",
        "ledger_month": "/api/ledger?period=month&limit=60",
        "todos": "/api/todos",
        "memories": "/api/memories",
        "sentry_status": "/api/sentry/status",
        "captures": "/api/sentry/captures?limit=60",
    }
    target_keys = sections or list(endpoints.keys())
    async with httpx.AsyncClient() as client:
        health = await _fetch_json(client, "/api/health", timeout=2.5)
        if not health or not health.get("ok"):
            return False, {}, None
        fetched: dict[str, Any] = {"health": health}
        rest = [k for k in target_keys if k != "health" and k in endpoints]
        results = await asyncio.gather(*(_fetch_json(client, endpoints[k], timeout=5.0) for k in rest))
        for k, val in zip(rest, results):
            if val is not None:
                fetched[k] = val
    ts = mirror_set_many(fetched, sync_source="live")
    return True, fetched, ts


app = FastAPI(title="Neko Cloud Portal", version="3.0.0")

ai_agent = AIAgentManager(
    conn=_CONN,
    db_lock=_DB_LOCK,
    data_dir=DATA_DIR,
    mirror_getter=mirror_get_all,
    hub_writer=_proxy_write,
)


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    if not STATIC_INDEX.is_file():
        raise HTTPException(status_code=404, detail="index.html missing")
    return FileResponse(STATIC_INDEX)


@app.api_route("/ota-bootstrap/", methods=["GET", "POST"])
@app.api_route("/ota-bootstrap", methods=["GET", "POST"])
@app.api_route("/ota-cloud/", methods=["GET", "POST"])
@app.api_route("/ota-cloud", methods=["GET", "POST"])
async def ota_bootstrap_check(request: Request) -> dict[str, Any]:
    ota_bin = DATA_DIR / "ota" / "xiaozhi.bin"
    if not ota_bin.is_file():
        raise HTTPException(status_code=404, detail="no bootstrap firmware staged")
    host = request.headers.get("host") or "47.238.187.41"
    prefix = "/ota-cloud" if request.url.path.startswith("/ota-cloud") else "/ota-bootstrap"
    return {
        "firmware": {
            "version": "9.9.9",
            "force": 1,
            "url": f"http://{host}{prefix}/xiaozhi.bin",
        }
    }


@app.get("/ota-bootstrap/xiaozhi.bin")
@app.get("/ota-cloud/xiaozhi.bin")
async def ota_bootstrap_bin() -> FileResponse:
    ota_bin = DATA_DIR / "ota" / "xiaozhi.bin"
    if not ota_bin.is_file():
        raise HTTPException(status_code=404, detail="no bootstrap firmware staged")
    return FileResponse(ota_bin, media_type="application/octet-stream", filename="xiaozhi.bin")


@app.get("/internal/auth-check")
async def internal_auth_check(request: Request, perm: str = Query(default="")) -> Response:
    dev_token = (request.headers.get("x-neko-token") or "").strip()
    orig_uri = (request.headers.get("x-original-uri") or "").split("?", 1)[0]
    if DEVICE_API_TOKEN and dev_token and hmac.compare_digest(dev_token, DEVICE_API_TOKEN):
        if orig_uri in DEVICE_ALLOWED_PATHS:
            return Response(status_code=200)
        return Response(status_code=403)
    user = rbac.verify_session(request.cookies.get(COOKIE_NAME))
    if not user:
        return Response(status_code=401)
    if perm and not rbac.has_perm(user, perm):
        return Response(status_code=403)
    return Response(status_code=200)


@app.get("/api/auth/me")
async def auth_me(request: Request) -> dict[str, Any]:
    user = rbac.verify_session(request.cookies.get(COOKIE_NAME))
    if not user:
        return {"authenticated": False}
    return {
        "authenticated": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "role": user["role"],
            "is_admin": user["is_admin"],
            "permissions": user["permissions"],
        },
        "permission_groups": PERMISSION_GROUPS if user["is_admin"] else [],
    }


@app.post("/api/auth/login")
async def auth_login(request: Request, response: Response) -> dict[str, Any]:
    ip = _client_ip(request)
    _check_rate_limit(ip)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid payload")
    username = str(body.get("username", "")).strip()
    pwd = str(body.get("password", ""))
    user, err = rbac.authenticate(username, pwd)
    if not user:
        _record_login_fail(ip)
        raise HTTPException(status_code=401, detail=err or "账号或密码错误")
    _set_session_cookie(response, user)
    return {
        "ok": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "role": user["role"],
            "is_admin": user["is_admin"],
            "permissions": user["permissions"],
        },
    }


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/password")
async def change_my_password(
    request: Request, response: Response, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    body = await request.json()
    old_pwd = str(body.get("old_password", ""))
    new_pwd = str(body.get("new_password", ""))
    try:
        updated = rbac.change_own_password(user["id"], old_pwd, new_pwd)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _set_session_cookie(response, updated)
    return {"ok": True}


# === Admin User & Permission Management ===

@app.get("/api/admin/users")
async def admin_list_users(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {
        "ok": True,
        "users": rbac.list_users(),
        "permission_groups": PERMISSION_GROUPS,
    }


@app.post("/api/admin/users")
async def admin_create_user(request: Request, _admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    body = await request.json()
    try:
        created = rbac.create_user(
            username=str(body.get("username", "")),
            password=str(body.get("password", "")),
            permissions=body.get("permissions") or [],
            enabled=bool(body.get("enabled", True)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "user": created}


@app.patch("/api/admin/users/{uid}")
async def admin_update_user(
    uid: int, request: Request, _admin: dict[str, Any] = Depends(require_admin)
) -> dict[str, Any]:
    body = await request.json()
    try:
        updated = rbac.update_user(
            uid=uid,
            permissions=body.get("permissions") if "permissions" in body else None,
            password=body.get("password") if "password" in body else None,
            enabled=bool(body["enabled"]) if "enabled" in body else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "user": updated}


@app.delete("/api/admin/users/{uid}")
async def admin_delete_user(uid: int, _admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        ok = rbac.delete_user(uid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if ok:
        ai_agent.delete_user_sessions(uid)
    return {"ok": ok}


# === Dashboard & Home Hub (Permission-Filtered) ===

@app.get("/api/dashboard")
async def dashboard(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    has = lambda p: rbac.has_perm(user, p)
    needs_hub = any(
        has(p)
        for p in (
            "hub_overview",
            "hub_settings",
            "ledger_read",
            "ledger_write",
            "todo_read",
            "todo_write",
            "memory_read",
            "memory_write",
            "camera_view",
            "camera_snap",
            "system_status",
        )
    )
    online = False
    merged: dict[str, Any] = {}
    last_sync_at = None
    sync_source = None

    if needs_hub:
        online, live_data, live_ts = await _refresh_live_mirror()
        cached_data, meta = mirror_get_all()
        merged = {**cached_data, **live_data} if online else cached_data
        last_sync_at = (live_ts or meta.get("last_sync_at")) if online else meta.get("last_sync_at")
        sync_source = meta.get("source")

    filtered: dict[str, Any] = {}
    if has("hub_overview") or has("system_status"):
        health = merged.get("health") or {}
        if not has("system_status"):
            health = {k: v for k, v in health.items() if k != "bridge"}
        filtered["health"] = health
    if has("hub_overview") or has("hub_settings"):
        filtered["morning_brief"] = merged.get("morning_brief") or {}
        filtered["settings"] = merged.get("settings") or {}
    if has("ledger_read") or has("ledger_write"):
        filtered["ledger_today"] = merged.get("ledger_today") or {}
        filtered["ledger_month"] = merged.get("ledger_month") or {}
    if has("todo_read") or has("todo_write"):
        filtered["todos"] = merged.get("todos") or {}
    if has("memory_read") or has("memory_write"):
        filtered["memories"] = merged.get("memories") or {}
    if has("camera_view") or has("camera_snap"):
        filtered["sentry_status"] = merged.get("sentry_status") or {}
        caps = merged.get("captures") or {}
        if has("camera_view") and isinstance(caps.get("items"), list):
            cached_names = {p.name for p in CAPTURES_DIR.iterdir() if p.is_file()}
            for item in caps["items"]:
                item["cached_in_cloud"] = item.get("filename") in cached_names
            filtered["captures"] = caps

    xm_online = (
        await asyncio.to_thread(_tcp_open, XIAOMUSIC_HOST, XIAOMUSIC_PORT, 1.0)
        if (has("xiaomusic") or has("system_status"))
        else False
    )

    return {
        "ok": True,
        "mode": "live" if online else "mirror",
        "phone_online": online if needs_hub else False,
        "xiaomusic_online": xm_online,
        "last_sync_at": last_sync_at if has("system_status") else None,
        "sync_source": sync_source if has("system_status") else None,
        "max_safe_volume": MAX_SAFE_VOLUME,
        "ecs": _ecs_stats() if has("system_status") else None,
        "data": filtered,
    }


@app.post("/api/ledger", dependencies=[Depends(require_perm("ledger_write"))])
async def add_ledger(request: Request) -> Any:
    body = await request.json()
    res = await _proxy_write("POST", "/api/ledger", body)
    await _refresh_live_mirror(["ledger_today", "ledger_month"])
    return res


@app.delete("/api/ledger/{entry_id}", dependencies=[Depends(require_perm("ledger_write"))])
async def del_ledger(entry_id: int) -> Any:
    res = await _proxy_write("DELETE", f"/api/ledger/{entry_id}")
    await _refresh_live_mirror(["ledger_today", "ledger_month"])
    return res


@app.post("/api/todos", dependencies=[Depends(require_perm("todo_write"))])
async def add_todo(request: Request) -> Any:
    body = await request.json()
    res = await _proxy_write("POST", "/api/todos", body)
    await _refresh_live_mirror(["todos", "morning_brief"])
    return res


@app.patch("/api/todos/{todo_id}", dependencies=[Depends(require_perm("todo_write"))])
async def patch_todo(todo_id: int, request: Request) -> Any:
    body = await request.json()
    res = await _proxy_write("PATCH", f"/api/todos/{todo_id}", body)
    await _refresh_live_mirror(["todos", "morning_brief"])
    return res


@app.delete("/api/todos/{todo_id}", dependencies=[Depends(require_perm("todo_write"))])
async def del_todo(todo_id: int) -> Any:
    res = await _proxy_write("DELETE", f"/api/todos/{todo_id}")
    await _refresh_live_mirror(["todos", "morning_brief"])
    return res


@app.post("/api/memories", dependencies=[Depends(require_perm("memory_write"))])
async def add_memory(request: Request) -> Any:
    body = await request.json()
    res = await _proxy_write("POST", "/api/memories", body)
    await _refresh_live_mirror(["memories"])
    return res


@app.delete("/api/memories/{mem_id}", dependencies=[Depends(require_perm("memory_write"))])
async def del_memory(mem_id: int) -> Any:
    res = await _proxy_write("DELETE", f"/api/memories/{mem_id}")
    await _refresh_live_mirror(["memories"])
    return res


@app.post("/api/settings", dependencies=[Depends(require_perm("hub_settings"))])
async def update_settings(request: Request) -> Any:
    body = await request.json()
    for vk in ("max_xiaoai_volume", "wakeup_volume"):
        if vk in body:
            try:
                body[vk] = str(max(1, min(int(body[vk]), MAX_SAFE_VOLUME)))
            except (TypeError, ValueError):
                body[vk] = "15"
    res = await _proxy_write("POST", "/api/settings", body)
    await _refresh_live_mirror(["settings", "morning_brief"])
    return res


@app.get("/api/xiaoai/volume", dependencies=[Depends(require_perm("xiaomusic"))])
async def get_xiaoai_volume() -> Any:
    return await _proxy_write("GET", "/api/xiaoai/volume")


@app.post("/api/xiaoai/volume", dependencies=[Depends(require_perm("xiaomusic"))])
async def set_xiaoai_volume(request: Request) -> Any:
    body = await request.json()
    try:
        vol = max(1, min(int(body.get("volume")), 100))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="volume must be 1..100")
    return await _proxy_write("POST", "/api/xiaoai/volume", {"volume": vol, "enforce_cap": False})


@app.get("/api/xiaoai/status", dependencies=[Depends(require_perm("xiaomusic"))])
async def get_xiaoai_status() -> Any:
    return await _proxy_write("GET", "/api/xiaoai/status")


@app.post("/api/xiaoai/cmd", dependencies=[Depends(require_perm("xiaomusic"))])
async def run_xiaoai_cmd(request: Request) -> Any:
    body = await request.json()
    return await _proxy_write("POST", "/api/xiaoai/cmd", body)


# === Remote ESP32 & Windows PC Cloud Control Relay ===

_OTA_STAGE_TOKEN: str = ""
_OTA_STAGE_EXPIRES: float = 0.0


@app.get("/api/esp32/state", dependencies=[Depends(require_perm("hub_overview"))])
async def get_esp32_state() -> Any:
    return await _proxy_write("GET", "/api/esp32/state")


@app.post("/api/esp32/cmd", dependencies=[Depends(require_perm("hub_settings"))])
async def send_esp32_cmd(request: Request) -> Any:
    body = await request.json()
    return await _proxy_write("POST", "/api/esp32/cmd", body)


@app.post("/api/esp32/ota-upload", dependencies=[Depends(require_admin)])
async def upload_esp32_ota(request: Request) -> Any:
    global _OTA_STAGE_TOKEN, _OTA_STAGE_EXPIRES
    raw = await request.body()
    if len(raw) < 65536 or len(raw) > 0x3F0000:
        raise HTTPException(status_code=400, detail="无效固件大小（应为 xiaozhi.bin，64KB~4MB）")
    ota_dir = DATA_DIR / "ota"
    ota_dir.mkdir(parents=True, exist_ok=True)
    target = ota_dir / "cloud_ota.bin"
    target.write_bytes(raw)
    _OTA_STAGE_TOKEN = secrets.token_hex(16)
    _OTA_STAGE_EXPIRES = time.time() + 600.0
    host = request.headers.get("host") or "47.238.187.41"
    ota_url = f"http://{host}/api/esp32/ota-file/{_OTA_STAGE_TOKEN}"
    await _proxy_write("POST", "/api/esp32/cmd", {"type": "ota_url", "payload": {"url": ota_url}})
    return {"ok": True, "size": len(raw), "message": "固件已暂存并下发至 ESP32，3 秒内自动开始无线升级"}


@app.get("/api/esp32/ota-file/{token}")
async def serve_esp32_ota(token: str) -> FileResponse:
    if not _OTA_STAGE_TOKEN or time.time() > _OTA_STAGE_EXPIRES or not hmac.compare_digest(token, _OTA_STAGE_TOKEN):
        raise HTTPException(status_code=404, detail="ota token expired or invalid")
    target = DATA_DIR / "ota" / "cloud_ota.bin"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="ota binary missing")
    return FileResponse(target, media_type="application/octet-stream", filename="xiaozhi.bin")


@app.get("/api/pc/state", dependencies=[Depends(require_perm("hub_overview"))])
async def get_pc_state() -> Any:
    return await _proxy_write("GET", "/api/pc/state")


@app.post("/api/pc/cmd", dependencies=[Depends(require_perm("hub_settings"))])
async def send_pc_cmd(request: Request) -> Any:
    body = await request.json()
    return await _proxy_write("POST", "/api/pc/cmd", body)


@app.post("/api/alarm/wakeup", dependencies=[Depends(require_perm("hub_settings"))])
async def trigger_wakeup(request: Request) -> Any:
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await _proxy_write("POST", "/api/alarm/wakeup", body)


@app.post("/api/sentry/toggle", dependencies=[Depends(require_perm("camera_snap"))])
async def toggle_sentry(request: Request) -> Any:
    body = await request.json()
    res = await _proxy_write("POST", "/api/sentry/toggle", body)
    await _refresh_live_mirror(["sentry_status"])
    return res


@app.post("/api/sentry/snap", dependencies=[Depends(require_perm("camera_snap"))])
async def manual_snap() -> Any:
    res = await _proxy_write("POST", "/api/sentry/snap", timeout=15.0)
    filename = None
    if isinstance(res, dict):
        filename = res.get("filename") or (res.get("capture") or {}).get("filename")
    if filename:
        try:
            safe = _safe_filename(filename)
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(f"{NEKO_HUB_UPSTREAM}/captures/{safe}")
                if r.status_code == 200 and len(r.content) > 1000:
                    _save_capture(safe, r.content)
        except Exception as exc:
            logger.warning("Failed to immediately cache snapped photo %s: %s", filename, exc)
    await _refresh_live_mirror(["captures", "sentry_status"])
    return res


@app.delete("/api/sentry/captures/{cap_id}", dependencies=[Depends(require_perm("camera_snap"))])
async def delete_capture(cap_id: int, filename: str | None = None) -> Any:
    res = await _proxy_write("DELETE", f"/api/sentry/captures/{cap_id}")
    if filename:
        try:
            safe = _safe_filename(filename)
            p = CAPTURES_DIR / safe
            if p.is_file():
                p.unlink()
        except Exception:
            pass
    await _refresh_live_mirror(["captures"])
    return res


@app.get("/api/captures/{filename}", dependencies=[Depends(require_perm("camera_view"))])
async def get_capture(filename: str) -> Response:
    safe = _safe_filename(filename)
    local_path = CAPTURES_DIR / safe
    if local_path.is_file():
        return FileResponse(local_path, media_type="image/jpeg")
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(f"{NEKO_HUB_UPSTREAM}/captures/{safe}")
            if r.status_code == 200 and len(r.content) > 1000:
                _save_capture(safe, r.content)
                return FileResponse(local_path, media_type="image/jpeg")
    except Exception:
        pass
    raise HTTPException(status_code=404, detail="照片未同步且备用机离线")


# === Mode B Phone Sync ===

@app.post("/api/sync/snapshot", dependencies=[Depends(require_sync_token)])
async def sync_snapshot(request: Request) -> dict[str, Any]:
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="invalid snapshot")
    allowed = {
        "health",
        "morning_brief",
        "settings",
        "playlists",
        "ledger_today",
        "ledger_month",
        "todos",
        "memories",
        "sentry_status",
        "captures",
    }
    to_save = {k: v for k, v in body.items() if k in allowed and v is not None}
    ts = mirror_set_many(to_save, sync_source="phone_push")

    cached_names = {p.name for p in CAPTURES_DIR.iterdir() if p.is_file()}
    missing: list[str] = []
    caps = to_save.get("captures") or {}
    if isinstance(caps.get("items"), list):
        for item in caps["items"][:15]:
            fn = item.get("filename")
            if fn and fn not in cached_names:
                missing.append(fn)
    return {"ok": True, "synced_at": ts, "missing_photos": missing[:5]}


@app.post("/api/sync/photo/{filename}", dependencies=[Depends(require_sync_token)])
async def sync_photo(filename: str, request: Request) -> dict[str, Any]:
    safe = _safe_filename(filename)
    raw = await request.body()
    if len(raw) < 512 or len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="invalid photo size")
    size = _save_capture(safe, raw)
    return {"ok": True, "filename": safe, "stored_bytes": size}


# === AI Workspace Routes (Per-User Isolated + Tool-Level RBAC) ===

@app.get("/api/ai/config")
async def ai_get_config(user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    pub = ai_agent.get_public_config()
    if not rbac.has_perm(user, "ai_config"):
        return {
            "ok": True,
            "config": {
                "model": pub["model"],
                "api_key_configured": pub["api_key_configured"],
                "preset_models": pub["preset_models"],
                "can_edit": False,
            },
        }
    return {"ok": True, "config": {**pub, "can_edit": True}}


@app.post("/api/ai/config", dependencies=[Depends(require_perm("ai_config"))])
async def ai_update_config(request: Request) -> dict[str, Any]:
    body = await request.json()
    cfg = ai_agent.update_config(
        base_url=body.get("base_url"),
        api_key=body.get("api_key"),
        model=body.get("model"),
    )
    return {"ok": True, "config": {**cfg, "can_edit": True}}


@app.get("/api/ai/sessions")
async def ai_list_sessions(user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    return {"ok": True, "sessions": ai_agent.list_sessions(owner_id=user["id"])}


@app.post("/api/ai/sessions")
async def ai_create_session(request: Request, user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        body = {}
    model_arg = body.get("model") if rbac.has_perm(user, "ai_config") else None
    sess = ai_agent.create_session(owner_id=user["id"], title=body.get("title") or "新对话", model=model_arg)
    return {"ok": True, "session": sess}


@app.get("/api/ai/sessions/{sid}")
async def ai_get_session(sid: str, user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    try:
        detail = ai_agent.get_session_detail(sid, owner_id=user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not detail:
        raise HTTPException(status_code=404, detail="session not found")
    return {"ok": True, **detail}


@app.delete("/api/ai/sessions/{sid}")
async def ai_delete_session(sid: str, user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    try:
        ok = ai_agent.delete_session(sid, owner_id=user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": ok}


@app.post("/api/ai/chat")
async def ai_chat(request: Request, user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    body = await request.json()
    text = str(body.get("message") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="消息不能为空")
    sid = str(body.get("session_id") or "").strip()
    model = body.get("model") if rbac.has_perm(user, "ai_config") else None
    if not sid or not ai_agent.get_session_detail(sid, owner_id=user["id"]):
        sess = ai_agent.create_session(owner_id=user["id"], title=text[:24], model=model)
        sid = sess["id"]
    try:
        job_info = ai_agent.start_chat_job(
            sid=sid,
            owner_id=user["id"],
            user_text=text,
            allowed_perms=set(user["permissions"]),
            model_override=model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, **job_info}


@app.get("/api/ai/jobs/{job_id}")
async def ai_job_status(job_id: str, user: dict[str, Any] = Depends(require_perm("ai_chat"))) -> dict[str, Any]:
    job = ai_agent.get_job(job_id, owner_id=user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return {"ok": True, "job": job}


@app.get("/api/ai/files/{sid}/{file_path:path}")
async def ai_serve_file(
    sid: str,
    file_path: str,
    download: int = Query(0, ge=0, le=1),
    user: dict[str, Any] = Depends(require_perm("ai_chat")),
) -> FileResponse:
    try:
        if not ai_agent.is_session_owner(sid, user["id"]):
            raise HTTPException(status_code=403, detail="无权访问他人会话文件")
        target = ai_agent.resolve_workspace_file(sid, file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    if download:
        return FileResponse(target, filename=target.name)
    return FileResponse(target)


if __name__ == "__main__":
    host = os.environ.get("NEKO_CLOUD_HOST", "127.0.0.1")
    port = int(os.environ.get("NEKO_CLOUD_PORT", "8096"))
    uvicorn.run(app, host=host, port=port, log_level="info")
