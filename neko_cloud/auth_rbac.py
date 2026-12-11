"""RBAC User & Per-Feature Permission Manager for Neko Cloud (SQLite + scrypt)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

CN_TZ = timezone(timedelta(hours=8))

PERMISSION_GROUPS: list[dict[str, Any]] = [
    {
        "group": "🤖 AI 工作台",
        "items": [
            {"key": "ai_chat", "label": "AI 对话与会话", "desc": "打开 AI 助手 tab、聊天、管理自己的会话与下载产物"},
            {"key": "ai_ppt", "label": "AI 生成 PPT / Word / Excel", "desc": "允许 AI 生成 .pptx / .docx / .xlsx 文件"},
            {"key": "ai_code", "label": "AI 写代码 / 打包 / 网页预览", "desc": "允许 AI 读写代码文件、打包 zip 与预览 HTML"},
            {"key": "ai_run_python", "label": "AI 沙盒运行 Python", "desc": "允许 AI 在隔离沙盒中执行 Python 测试代码"},
            {"key": "ai_hub_tool", "label": "AI 联动家庭中枢", "desc": "允许 AI 读取家庭简报或直接添加待办"},
            {"key": "ai_config", "label": "修改 AI 接口与模型", "desc": "查看/修改 API Base URL、Key 与切换默认模型"},
        ],
    },
    {
        "group": "🏠 家庭中枢 & 小爱",
        "items": [
            {"key": "hub_overview", "label": "查看简报与状态", "desc": "查看天气早安简报、MCP 连接状态"},
            {"key": "hub_settings", "label": "修改早安设置与播报", "desc": "修改城市/起床歌单/音量、触发播放起床歌单"},
            {"key": "xiaomusic", "label": "XiaoMusic 远程点歌台", "desc": "访问 :8090 远程控制家里小爱音箱点歌"},
        ],
    },
    {
        "group": "💰 记账本",
        "items": [
            {"key": "ledger_read", "label": "查看记账本", "desc": "查看今日与本月收支统计及明细"},
            {"key": "ledger_write", "label": "新增 / 删除记账", "desc": "写入新收支或删除记账记录"},
        ],
    },
    {
        "group": "✅ 待办 & 猫娘记忆",
        "items": [
            {"key": "todo_read", "label": "查看待办清单", "desc": "查看待办事项列表"},
            {"key": "todo_write", "label": "管理待办清单", "desc": "新增、勾选完成、删除待办事项"},
            {"key": "memory_read", "label": "查看猫娘长期记忆", "desc": "查看猫娘记忆库内容"},
            {"key": "memory_write", "label": "管理猫娘长期记忆", "desc": "新增或删除猫娘长期记忆"},
        ],
    },
    {
        "group": "📷 备用机拍照",
        "items": [
            {"key": "camera_view", "label": "查看已同步相册", "desc": "浏览云端相册与查看照片"},
            {"key": "camera_snap", "label": "手动拍照与管理相册", "desc": "触发备用机手动拍照、开关移动侦测、删除照片"},
        ],
    },
    {
        "group": "⚙️ 系统状态",
        "items": [
            {"key": "system_status", "label": "查看服务器与设备状态", "desc": "查看阿里云内存/磁盘、穿透状态与备用机电量"},
        ],
    },
]

ALL_PERMISSION_KEYS: list[str] = [
    item["key"] for grp in PERMISSION_GROUPS for item in grp["items"]
]
ALL_PERMISSION_SET: set[str] = set(ALL_PERMISSION_KEYS)

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_\-]{2,32}$")


def _now_str() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, hex_dk = stored.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
        return hmac.compare_digest(dk.hex(), hex_dk)
    except Exception:
        return False


def sanitize_permissions(perms: list[str] | None) -> list[str]:
    if not isinstance(perms, list):
        return []
    seen: list[str] = []
    for p in perms:
        key = str(p).strip()
        if key in ALL_PERMISSION_SET and key not in seen:
            seen.append(key)
    return seen


class RBACManager:
    def __init__(
        self,
        conn: sqlite3.Connection,
        db_lock: threading.Lock,
        cookie_secret: str,
        session_ttl_sec: int = 30 * 24 * 3600,
    ) -> None:
        self.conn = conn
        self.db_lock = db_lock
        self.cookie_secret = cookie_secret
        self.session_ttl_sec = session_ttl_sec
        self._init_table()

    def _init_table(self) -> None:
        with self.db_lock:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    permissions TEXT NOT NULL DEFAULT '[]',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    token_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self.conn.commit()

    def ensure_default_admin(self, username: str, password: str) -> None:
        if not password:
            return
        uname = (username or "admin").strip().lower()
        with self.db_lock:
            row = self.conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
            if row:
                return
            now = _now_str()
            self.conn.execute(
                """
                INSERT INTO users (username, password_hash, role, permissions, enabled, token_version, created_at, updated_at)
                VALUES (?, ?, 'admin', ?, 1, 1, ?, ?)
                """,
                (uname, hash_password(password), json.dumps(ALL_PERMISSION_KEYS), now, now),
            )
            self.conn.commit()

    def _row_to_user(self, row: tuple[Any, ...]) -> dict[str, Any]:
        role = row[3]
        raw_perms = json.loads(row[4] or "[]")
        perms = list(ALL_PERMISSION_KEYS) if role == "admin" else sanitize_permissions(raw_perms)
        return {
            "id": row[0],
            "username": row[1],
            "role": role,
            "is_admin": role == "admin",
            "permissions": perms,
            "enabled": bool(row[5]),
            "token_version": int(row[6]),
            "created_at": row[7],
            "updated_at": row[8],
        }

    def get_user_by_id(self, uid: int) -> dict[str, Any] | None:
        with self.db_lock:
            row = self.conn.execute(
                "SELECT id, username, password_hash, role, permissions, enabled, token_version, created_at, updated_at FROM users WHERE id=?",
                (uid,),
            ).fetchone()
        return self._row_to_user(row) if row else None

    def authenticate(self, username: str, password: str) -> tuple[dict[str, Any] | None, str]:
        uname = (username or "").strip().lower()
        if not uname or not password:
            return None, "请输入账号和密码"
        with self.db_lock:
            row = self.conn.execute(
                "SELECT id, username, password_hash, role, permissions, enabled, token_version, created_at, updated_at FROM users WHERE username=?",
                (uname,),
            ).fetchone()
        if not row or not verify_password(password, row[2]):
            return None, "账号或密码错误"
        user = self._row_to_user(row)
        if not user["enabled"]:
            return None, "该账号已被管理员停用"
        return user, ""

    def sign_session(self, user: dict[str, Any]) -> str:
        ts = int(time.time())
        payload = f"{user['id']}.{user['token_version']}.{ts}"
        sig = hmac.new(self.cookie_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session(self, cookie_val: str | None) -> dict[str, Any] | None:
        if not cookie_val:
            return None
        parts = cookie_val.split(".")
        if len(parts) != 4:
            return None
        uid_s, ver_s, ts_s, sig = parts
        try:
            uid = int(uid_s)
            ver = int(ver_s)
            ts = int(ts_s)
        except ValueError:
            return None
        now = int(time.time())
        if ts > now + 60 or now - ts > self.session_ttl_sec:
            return None
        payload = f"{uid}.{ver}.{ts}"
        expected = hmac.new(self.cookie_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        user = self.get_user_by_id(uid)
        if not user or not user["enabled"] or user["token_version"] != ver:
            return None
        return user

    @staticmethod
    def has_perm(user: dict[str, Any], perm: str) -> bool:
        if not user:
            return False
        if user.get("is_admin"):
            return True
        return perm in (user.get("permissions") or [])

    def list_users(self) -> list[dict[str, Any]]:
        with self.db_lock:
            rows = self.conn.execute(
                "SELECT id, username, password_hash, role, permissions, enabled, token_version, created_at, updated_at FROM users ORDER BY CASE WHEN role='admin' THEN 0 ELSE 1 END, id ASC"
            ).fetchall()
        return [self._row_to_user(r) for r in rows]

    def create_user(self, username: str, password: str, permissions: list[str], enabled: bool = True) -> dict[str, Any]:
        uname = (username or "").strip().lower()
        if not USERNAME_RE.match(uname):
            raise ValueError("账号需为 2~32 位字母、数字、下划线或短横线")
        if len(password or "") < 4:
            raise ValueError("密码至少需要 4 位")
        clean_perms = sanitize_permissions(permissions)
        now = _now_str()
        try:
            with self.db_lock:
                cur = self.conn.execute(
                    """
                    INSERT INTO users (username, password_hash, role, permissions, enabled, token_version, created_at, updated_at)
                    VALUES (?, ?, 'user', ?, ?, 1, ?, ?)
                    """,
                    (uname, hash_password(password), json.dumps(clean_perms), 1 if enabled else 0, now, now),
                )
                self.conn.commit()
                uid = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError(f"账号 '{uname}' 已存在")
        return self.get_user_by_id(uid)  # type: ignore[return-value]

    def update_user(
        self,
        uid: int,
        permissions: list[str] | None = None,
        password: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        target = self.get_user_by_id(uid)
        if not target:
            raise ValueError("用户不存在")
        if target["is_admin"]:
            if enabled is False:
                raise ValueError("不能停用管理员账号")
            if permissions is not None:
                raise ValueError("管理员默认拥有全部权限")

        sets: list[str] = ["updated_at=?"]
        vals: list[Any] = [_now_str()]
        bump_token = False

        if permissions is not None and not target["is_admin"]:
            sets.append("permissions=?")
            vals.append(json.dumps(sanitize_permissions(permissions)))
        if password is not None and password.strip():
            if len(password.strip()) < 4:
                raise ValueError("新密码至少需要 4 位")
            sets.append("password_hash=?")
            vals.append(hash_password(password.strip()))
            bump_token = True
        if enabled is not None and not target["is_admin"]:
            sets.append("enabled=?")
            vals.append(1 if enabled else 0)
            if not enabled:
                bump_token = True
        if bump_token:
            sets.append("token_version=token_version+1")

        vals.append(uid)
        with self.db_lock:
            self.conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", vals)
            self.conn.commit()
        return self.get_user_by_id(uid)  # type: ignore[return-value]

    def change_own_password(self, uid: int, old_password: str, new_password: str) -> dict[str, Any]:
        if len(new_password or "") < 4:
            raise ValueError("新密码至少需要 4 位")
        with self.db_lock:
            row = self.conn.execute("SELECT password_hash FROM users WHERE id=?", (uid,)).fetchone()
        if not row or not verify_password(old_password, row[0]):
            raise ValueError("原密码错误")
        return self.update_user(uid, password=new_password)

    def delete_user(self, uid: int) -> bool:
        target = self.get_user_by_id(uid)
        if not target:
            return False
        if target["is_admin"]:
            raise ValueError("不能删除管理员账号")
        with self.db_lock:
            cur = self.conn.execute("DELETE FROM users WHERE id=?", (uid,))
            self.conn.commit()
        return cur.rowcount > 0
