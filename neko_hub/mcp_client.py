"""24h Cloud MCP WebSocket client for xiaozhi.me (4 concise tools)."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import websockets

from db import HubDB
from sentry import SentryManager
from weather import WeatherService
from xiaoai_guard import XiaoAiGuard

logger = logging.getLogger("neko_hub.mcp")

SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
_TOKEN_PARAM_RE = re.compile(r"(?i)(token|key|secret|auth)")

TOOLS: list[dict[str, Any]] = [
    {
        "name": "hub_ledger",
        "description": "Record or query personal bookkeeping entries (expenses and income) stored 24/7 on the home hub.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["add", "summary", "list", "delete"],
                    "description": "Ledger action.",
                },
                "amount": {
                    "type": "number",
                    "description": "Positive amount in RMB for 'add'.",
                },
                "category": {
                    "type": "string",
                    "description": "Category such as 餐饮, 交通, 日用, 娱乐, 工资, 其他.",
                },
                "note": {
                    "type": "string",
                    "description": "Optional note for 'add'.",
                },
                "entry_type": {
                    "type": "string",
                    "enum": ["expense", "income"],
                    "description": "Default 'expense'.",
                },
                "period": {
                    "type": "string",
                    "enum": ["today", "week", "month", "all"],
                    "description": "Time range for 'summary' or 'list'.",
                },
                "id": {
                    "type": "integer",
                    "description": "Entry ID for 'delete'.",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hub_memory_todo",
        "description": "Manage unlimited persistent sticky notes/todos and catgirl long-term memories on the 24/7 home hub.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["todo", "memory"],
                    "description": "'todo' for sticky notes/tasks (spoken in morning brief when is_today=true); 'memory' for long-term user facts/preferences.",
                },
                "action": {
                    "type": "string",
                    "enum": ["add", "list", "done", "delete", "search"],
                    "description": "Operation to perform.",
                },
                "content": {
                    "type": "string",
                    "description": "Text content for 'add' or keyword for 'search'.",
                },
                "category": {
                    "type": "string",
                    "description": "Optional memory category such as 偏好, 作息, 日常.",
                },
                "is_today": {
                    "type": "boolean",
                    "description": "For todo 'add': whether to include in today's morning brief (default true).",
                },
                "id": {
                    "type": "integer",
                    "description": "Item ID for 'done' or 'delete'.",
                },
            },
            "required": ["kind", "action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hub_morning_brief",
        "description": "Get Shenzhen (or configured city) weather, rain/umbrella advice, today's undone todos, and wakeup music settings.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "hub_sentry",
        "description": "Control or check home-guard sentry mode and manual snapshot capture on the spare phone (view photos on LAN gallery).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["arm", "disarm", "status", "snap"],
                    "description": "arm=enable sentry, disarm=disable sentry, status=check sentry & capture count, snap=take one photo now.",
                }
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]


def redact_endpoint(url: str) -> str:
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        masked = []
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            if _TOKEN_PARAM_RE.search(k):
                masked.append((k, v[:4] + "..." if len(v) > 8 else "***"))
            else:
                masked.append((k, v))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(masked), parts.fragment))
    except Exception:
        return "<redacted-endpoint>"


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class HubMcpClient:
    """Persistent WebSocket MCP endpoint client running inside neko-hub."""

    def __init__(
        self,
        endpoint: str,
        db: HubDB,
        weather: WeatherService,
        sentry: SentryManager,
        xiaoai: XiaoAiGuard,
    ) -> None:
        self.endpoint = endpoint.strip()
        self.db = db
        self.weather = weather
        self.sentry = sentry
        self.xiaoai = xiaoai
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.connected = False
        self.last_error = ""

    def start(self) -> None:
        if not self.endpoint:
            logger.info("MCP_ENDPOINT not configured; cloud MCP client disabled.")
            return
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        self._stop_event.set()
        self.connected = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "hub_ledger":
            action = str(args.get("action") or "")
            if action == "add":
                amount = args.get("amount")
                if amount is None or float(amount) <= 0:
                    raise ValueError("amount must be a positive number")
                rec = self.db.add_ledger(
                    amount=float(amount),
                    category=str(args.get("category") or "其他"),
                    note=str(args.get("note") or ""),
                    entry_type=str(args.get("entry_type") or "expense"),
                )
                summary = self.db.ledger_summary("today")
                return {"ok": True, "added": rec, "today_expense_total": summary["expense_total"]}
            if action == "summary":
                period = str(args.get("period") or "month")
                return {"ok": True, "summary": self.db.ledger_summary(period)}
            if action == "list":
                period = str(args.get("period") or "month")
                return {"ok": True, "items": self.db.list_ledger(period=period, limit=15)}
            if action == "delete":
                entry_id = int(args.get("id") or 0)
                if entry_id <= 0:
                    raise ValueError("id is required for delete")
                return {"ok": self.db.delete_ledger(entry_id), "deleted_id": entry_id}
            raise ValueError(f"unsupported hub_ledger action: {action}")

        if name == "hub_memory_todo":
            kind = str(args.get("kind") or "todo")
            action = str(args.get("action") or "list")
            if kind == "todo":
                if action == "add":
                    content = str(args.get("content") or "").strip()
                    if not content:
                        raise ValueError("content is required")
                    is_today = bool(args.get("is_today", True))
                    return {"ok": True, "todo": self.db.add_todo(content, is_today=is_today)}
                if action == "list":
                    return {"ok": True, "todos": self.db.list_todos(only_today=False, include_done=True)[:20]}
                if action == "done":
                    tid = int(args.get("id") or 0)
                    return {"ok": self.db.set_todo_done(tid, True), "id": tid}
                if action == "delete":
                    tid = int(args.get("id") or 0)
                    return {"ok": self.db.delete_todo(tid), "id": tid}
                if action == "search":
                    q = str(args.get("content") or "").strip().lower()
                    items = [t for t in self.db.list_todos() if q in t["content"].lower()]
                    return {"ok": True, "todos": items[:20]}
                raise ValueError(f"unsupported todo action: {action}")

            if kind == "memory":
                if action == "add":
                    content = str(args.get("content") or "").strip()
                    if not content:
                        raise ValueError("content is required")
                    cat = str(args.get("category") or "日常")
                    return {"ok": True, "memory": self.db.add_memory(content, category=cat)}
                if action in ("list", "search"):
                    q = str(args.get("content") or "") if action == "search" else ""
                    return {"ok": True, "memories": self.db.list_memories(query=q, limit=20)}
                if action == "delete":
                    mid = int(args.get("id") or 0)
                    return {"ok": self.db.delete_memory(mid), "id": mid}
                raise ValueError(f"unsupported memory action: {action}")
            raise ValueError(f"unsupported kind: {kind}")

        if name == "hub_morning_brief":
            cfg = self.db.get_settings()
            city = cfg.get("city") or "深圳"
            w = await self.weather.get_weather(city)
            todos = self.db.list_todos(only_today=True, include_done=False)
            return {
                "ok": True,
                "city": city,
                "weather": w.get("summary"),
                "need_umbrella": w.get("need_umbrella", False),
                "today_todos": [t["content"] for t in todos[:5]],
                "wakeup_playlist": cfg.get("wakeup_playlist", "周杰伦"),
                "wakeup_volume": int(cfg.get("wakeup_volume", "15")),
            }

        if name == "hub_sentry":
            action = str(args.get("action") or "status")
            if action == "arm":
                return {"ok": True, "sentry": self.sentry.set_enabled(True)}
            if action == "disarm":
                return {"ok": True, "sentry": self.sentry.set_enabled(False)}
            if action == "status":
                return {"ok": True, "sentry": self.sentry.get_status()}
            if action == "snap":
                return await self.sentry.take_manual_snapshot()
            raise ValueError(f"unsupported hub_sentry action: {action}")

        raise ValueError(f"unknown tool: {name}")

    async def _handle_message(self, raw_msg: str) -> str | None:
        try:
            req = json.loads(raw_msg)
        except Exception as exc:
            return json.dumps(_jsonrpc_error(None, -32700, f"Parse error: {exc}"), ensure_ascii=False)
        if not isinstance(req, dict):
            return json.dumps(_jsonrpc_error(None, -32600, "Invalid Request"), ensure_ascii=False)

        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        if not isinstance(method, str):
            return None if req_id is None else json.dumps(_jsonrpc_error(req_id, -32600, "Missing method"), ensure_ascii=False)

        if method == "notifications/initialized" or req_id is None:
            return None

        if method == "initialize":
            req_ver = params.get("protocolVersion") if isinstance(params, dict) else None
            ver = req_ver if isinstance(req_ver, str) and req_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            res = {
                "protocolVersion": ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "neko-hub-mcp", "version": "1.0.0"},
            }
            return json.dumps(_jsonrpc_result(req_id, res), ensure_ascii=False)

        if method == "ping":
            return json.dumps(_jsonrpc_result(req_id, {}), ensure_ascii=False)

        if method == "tools/list":
            return json.dumps(_jsonrpc_result(req_id, {"tools": TOOLS}), ensure_ascii=False)

        if method == "tools/call":
            if not isinstance(params, dict):
                return json.dumps(_jsonrpc_error(req_id, -32602, "Invalid params"), ensure_ascii=False)
            tname = params.get("name")
            targs = params.get("arguments") or {}
            if not isinstance(tname, str) or not isinstance(targs, dict):
                return json.dumps(_jsonrpc_error(req_id, -32602, "Invalid tool call params"), ensure_ascii=False)
            try:
                payload = await self._execute_tool(tname, targs)
                is_err = False
            except Exception as exc:
                payload = {"ok": False, "error": str(exc)}
                is_err = True
            return json.dumps(
                _jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                        "isError": is_err,
                    },
                ),
                ensure_ascii=False,
            )

        return json.dumps(_jsonrpc_error(req_id, -32601, f"Method not found: {method}"), ensure_ascii=False)

    async def _run_forever(self) -> None:
        backoff = 1.5
        redacted = redact_endpoint(self.endpoint)
        while not self._stop_event.is_set():
            try:
                logger.info("Connecting to MCP endpoint: %s", redacted)
                async with websockets.connect(
                    self.endpoint,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                    max_size=2 * 1024 * 1024,
                ) as ws:
                    self.connected = True
                    self.last_error = ""
                    backoff = 1.5
                    logger.info("Connected to MCP endpoint successfully.")
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="replace")
                        reply = await self._handle_message(raw)
                        if reply is not None:
                            await ws.send(reply)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
                logger.warning("MCP connection dropped (%s); reconnecting in %.1fs", exc, backoff)
            else:
                self.connected = False

            delay = backoff + random.uniform(0.0, 0.8)
            backoff = min(backoff * 2.0, 30.0)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
