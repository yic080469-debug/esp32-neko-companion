"""SQLite persistence layer for neko-hub (WAL mode, thread-safe)."""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

MAX_SAFE_VOLUME = 100

DEFAULT_SETTINGS: dict[str, str] = {
    "city": "深圳",
    "wakeup_playlist": "周杰伦",
    "wakeup_volume": "15",
    "max_xiaoai_volume": "15",
    "wakeup_delay_sec": "12",
    "sentry_enabled": "0",
    "sentry_interval_sec": "4",
    "sentry_threshold": "18.0",
    "sentry_cooldown_sec": "45",
    "sentry_xiaoai_warn": "0",
    "sentry_camera_id": "0",
    "camera_url": "",
    "esp32_web_url": "",
    "pc_web_url": "http://192.168.1.8:8095",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def clamp_volume(val: Any, cap: int = MAX_SAFE_VOLUME) -> int:
    try:
        n = int(float(val))
    except (TypeError, ValueError):
        n = MAX_SAFE_VOLUME
    hard_cap = max(1, min(int(cap), MAX_SAFE_VOLUME))
    return max(1, min(n, hard_cap))


class HubDB:
    """Thread-safe SQLite wrapper for settings, ledger, todos, memories, and captures."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.captures_dir = self.data_dir / "captures"
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "neko_hub.db"
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_type TEXT NOT NULL DEFAULT 'expense',
                    amount REAL NOT NULL,
                    category TEXT NOT NULL DEFAULT '其他',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    is_today INTEGER NOT NULL DEFAULT 1,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT '日常',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS captures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    trigger TEXT NOT NULL DEFAULT 'motion',
                    diff_score REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );
                """
            )
            for k, v in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- Settings ----
    def get_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        data = dict(DEFAULT_SETTINGS)
        for row in rows:
            data[row["key"]] = row["value"]
        max_cap = clamp_volume(data.get("max_xiaoai_volume", MAX_SAFE_VOLUME), MAX_SAFE_VOLUME)
        data["max_xiaoai_volume"] = str(max_cap)
        data["wakeup_volume"] = str(clamp_volume(data.get("wakeup_volume", max_cap), max_cap))
        return data

    def get_setting(self, key: str, default: str = "") -> str:
        return self.get_settings().get(key, default)

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        current = self.get_settings()
        sanitized: dict[str, str] = {}
        max_cap = clamp_volume(
            updates.get("max_xiaoai_volume", current.get("max_xiaoai_volume", MAX_SAFE_VOLUME)),
            MAX_SAFE_VOLUME,
        )
        for k, raw in updates.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "max_xiaoai_volume":
                sanitized[k] = str(max_cap)
            elif k == "wakeup_volume":
                sanitized[k] = str(clamp_volume(raw, max_cap))
            elif k == "wakeup_delay_sec":
                try:
                    sanitized[k] = str(max(0, min(60, int(raw))))
                except (TypeError, ValueError):
                    sanitized[k] = "12"
            elif k in ("sentry_enabled", "sentry_xiaoai_warn"):
                sanitized[k] = "1" if str(raw).lower() in ("1", "true", "yes", "on") else "0"
            elif k == "sentry_interval_sec":
                try:
                    sanitized[k] = str(max(2, min(60, int(raw))))
                except (TypeError, ValueError):
                    sanitized[k] = "4"
            elif k == "sentry_cooldown_sec":
                try:
                    sanitized[k] = str(max(10, min(600, int(raw))))
                except (TypeError, ValueError):
                    sanitized[k] = "45"
            elif k == "sentry_threshold":
                try:
                    sanitized[k] = f"{max(3.0, min(80.0, float(raw))):.1f}"
                except (TypeError, ValueError):
                    sanitized[k] = "18.0"
            elif k == "sentry_camera_id":
                sanitized[k] = str(raw).strip() if str(raw).strip() in {"0", "1", "2", "3"} else "0"
            else:
                sanitized[k] = str(raw).strip()

        if "max_xiaoai_volume" in sanitized and "wakeup_volume" not in sanitized:
            sanitized["wakeup_volume"] = str(clamp_volume(current.get("wakeup_volume", max_cap), max_cap))

        if sanitized:
            with self._lock:
                for k, v in sanitized.items():
                    self._conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (k, v),
                    )
                self._conn.commit()
        return self.get_settings()

    # ---- Ledger ----
    def add_ledger(
        self,
        amount: float,
        category: str = "其他",
        note: str = "",
        entry_type: str = "expense",
    ) -> dict[str, Any]:
        etype = "income" if str(entry_type).lower() in ("income", "收入") else "expense"
        amt = round(abs(float(amount)), 2)
        cat = (category or "其他").strip()[:24] or "其他"
        nt = (note or "").strip()[:120]
        ts = now_str()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO ledger (entry_type, amount, category, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (etype, amt, cat, nt, ts),
            )
            self._conn.commit()
            row_id = cur.lastrowid
        return {
            "id": row_id,
            "entry_type": etype,
            "amount": amt,
            "category": cat,
            "note": nt,
            "created_at": ts,
        }

    def list_ledger(self, period: str = "month", limit: int = 50) -> list[dict[str, Any]]:
        since = self._period_start(period)
        with self._lock:
            if since:
                rows = self._conn.execute(
                    "SELECT * FROM ledger WHERE created_at >= ? ORDER BY id DESC LIMIT ?",
                    (since, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    def ledger_summary(self, period: str = "month") -> dict[str, Any]:
        since = self._period_start(period)
        with self._lock:
            where = "WHERE created_at >= ?" if since else ""
            params = (since,) if since else ()
            totals = self._conn.execute(
                f"SELECT entry_type, COALESCE(SUM(amount), 0) AS total, COUNT(*) AS cnt "
                f"FROM ledger {where} GROUP BY entry_type",
                params,
            ).fetchall()
            cats = self._conn.execute(
                f"SELECT category, entry_type, COALESCE(SUM(amount), 0) AS total "
                f"FROM ledger {where} GROUP BY category, entry_type ORDER BY total DESC",
                params,
            ).fetchall()
        expense_total = 0.0
        income_total = 0.0
        count = 0
        for row in totals:
            count += int(row["cnt"])
            if row["entry_type"] == "income":
                income_total = round(float(row["total"]), 2)
            else:
                expense_total = round(float(row["total"]), 2)
        return {
            "period": period,
            "expense_total": expense_total,
            "income_total": income_total,
            "net": round(income_total - expense_total, 2),
            "count": count,
            "by_category": [dict(c) for c in cats],
        }

    def delete_ledger(self, entry_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM ledger WHERE id = ?", (entry_id,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _period_start(period: str) -> str:
        now = datetime.now()
        p = (period or "month").lower()
        if p in ("today", "day", "今日", "今天"):
            return now.strftime("%Y-%m-%d 00:00:00")
        if p in ("week", "本周"):
            monday = now - timedelta(days=now.weekday())
            return monday.strftime("%Y-%m-%d 00:00:00")
        if p in ("month", "本月"):
            return now.strftime("%Y-%m-01 00:00:00")
        return ""

    # ---- Todos ----
    def add_todo(self, content: str, is_today: bool = True) -> dict[str, Any]:
        text = content.strip()[:200]
        ts = now_str()
        today_flag = 1 if is_today else 0
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO todos (content, is_today, done, created_at) VALUES (?, ?, 0, ?)",
                (text, today_flag, ts),
            )
            self._conn.commit()
            row_id = cur.lastrowid
        return {
            "id": row_id,
            "content": text,
            "is_today": today_flag,
            "done": 0,
            "created_at": ts,
        }

    def list_todos(self, only_today: bool = False, include_done: bool = True) -> list[dict[str, Any]]:
        clauses = []
        if only_today:
            clauses.append("is_today = 1")
        if not include_done:
            clauses.append("done = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM todos {where} ORDER BY done ASC, is_today DESC, id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def set_todo_done(self, todo_id: int, done: bool) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE todos SET done = ? WHERE id = ?", (1 if done else 0, todo_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_todo(self, todo_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---- Long-term Memories ----
    def add_memory(self, content: str, category: str = "日常") -> dict[str, Any]:
        text = content.strip()[:400]
        cat = (category or "日常").strip()[:24] or "日常"
        ts = now_str()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO memories (category, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (cat, text, ts, ts),
            )
            self._conn.commit()
            row_id = cur.lastrowid
        return {
            "id": row_id,
            "category": cat,
            "content": text,
            "created_at": ts,
            "updated_at": ts,
        }

    def list_memories(self, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        q = query.strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE content LIKE ? OR category LIKE ? "
                    "ORDER BY id DESC LIMIT ?",
                    (like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_memory(self, mem_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---- Sentry Captures ----
    def add_capture(self, filename: str, trigger: str, diff_score: float) -> dict[str, Any]:
        ts = now_str()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO captures (filename, trigger, diff_score, created_at) VALUES (?, ?, ?, ?)",
                (filename, trigger, round(float(diff_score), 2), ts),
            )
            self._conn.commit()
            row_id = cur.lastrowid
        return {
            "id": row_id,
            "filename": filename,
            "trigger": trigger,
            "diff_score": round(float(diff_score), 2),
            "created_at": ts,
        }

    def list_captures(self, limit: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM captures ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_capture(self, cap_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT filename FROM captures WHERE id = ?", (cap_id,)
            ).fetchone()
            if not row:
                return False
            self._conn.execute("DELETE FROM captures WHERE id = ?", (cap_id,))
            self._conn.commit()
        file_path = self.captures_dir / os.path.basename(row["filename"])
        try:
            if file_path.is_file():
                file_path.unlink()
        except OSError:
            pass
        return True

    def prune_captures(self, max_keep: int = 200) -> int:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, filename FROM captures ORDER BY id DESC LIMIT -1 OFFSET ?",
                (max_keep,),
            ).fetchall()
            if not rows:
                return 0
            ids = [(r["id"],) for r in rows]
            self._conn.executemany("DELETE FROM captures WHERE id = ?", ids)
            self._conn.commit()
        for r in rows:
            p = self.captures_dir / os.path.basename(r["filename"])
            try:
                if p.is_file():
                    p.unlink()
            except OSError:
                pass
        return len(rows)
