"""Windows PC MCP Endpoint server for xiaozhi.me (WebSocket, stdio, and self-test)."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import logging
import os
import random
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dotenv import load_dotenv
import websockets

import pc_web
import win_control

SERVER_NAME = "neko-pc-mcp"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
LOG_PATH = BASE_DIR / "pc_mcp.log"

_MUTEX_NAME = "Local\\NekoPcMcpServerMutex"
_ERROR_ALREADY_EXISTS = 183
_TOKEN_PARAM_RE = re.compile(r"(?i)(token|key|secret|auth)")

TOOLS: list[dict[str, Any]] = [
    {
        "name": "pc_media_control",
        "description": "Control Windows PC media playback (play/pause, next, prev, stop).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["play_pause", "next", "prev", "stop"],
                    "description": "Media key action on the Windows PC.",
                }
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pc_volume",
        "description": "Get or adjust Windows PC master volume and mute (not the ESP32 speaker).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["get", "set", "up", "down", "mute", "unmute", "toggle_mute"],
                    "description": "Volume action on the Windows PC.",
                },
                "level": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Target volume 0-100 when action is 'set'.",
                },
                "step": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Step size 1-50 for 'up'/'down' (default 10).",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pc_power",
        "description": "Lock Windows PC, turn off monitor, or schedule/cancel PC shutdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["lock", "screen_off", "shutdown_schedule", "shutdown_cancel"],
                    "description": "Power action on the Windows PC.",
                },
                "minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 720,
                    "description": "Delay in minutes (1-720, default 30) for 'shutdown_schedule'.",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pc_open",
        "description": "Open an installed app (by name/nickname) or website on the user's Windows PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "App name, nickname, or website (e.g. '微信', '音乐', 'Chrome', 'b站', '计算器', '嘉立创EDA').",
                }
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
]


def redact_endpoint(url: str) -> str:
    """Redact sensitive query parameter values (such as token=) before logging."""
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        masked = []
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            if _TOKEN_PARAM_RE.search(k):
                prefix = v[:4] + "..." if len(v) > 8 else "***"
                masked.append((k, prefix))
            else:
                masked.append((k, v))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(masked), parts.fragment))
    except Exception:
        return "<redacted-endpoint>"


def setup_logger(enable_console: bool = True) -> logging.Logger:
    logger = logging.getLogger("pc_mcp")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    file_handler = RotatingFileHandler(
        LOG_PATH, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    if enable_console and sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(fmt)
        logger.addHandler(stream_handler)

    return logger


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _require_int(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"参数 '{name}' 必须是整数")
    if value < minimum or value > maximum:
        raise ValueError(f"参数 '{name}' 必须在 {minimum} 到 {maximum} 之间")
    return value


def _execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "pc_media_control":
        action = args.get("action")
        if not isinstance(action, str):
            raise ValueError("参数 'action' 必须是字符串")
        return win_control.send_media_action(action)

    if name == "pc_volume":
        action = args.get("action")
        if not isinstance(action, str):
            raise ValueError("参数 'action' 必须是字符串")
        level = None
        if "level" in args and args["level"] is not None:
            level = _require_int(args["level"], "level", 0, 100)
        step = 10
        if "step" in args and args["step"] is not None:
            step = _require_int(args["step"], "step", 1, 50)
        return win_control.control_volume(action, level=level, step=step)

    if name == "pc_power":
        action = args.get("action")
        if not isinstance(action, str):
            raise ValueError("参数 'action' 必须是字符串")
        minutes = 30
        if "minutes" in args and args["minutes"] is not None:
            minutes = _require_int(args["minutes"], "minutes", 1, 720)
        return win_control.control_power(action, minutes=minutes)

    if name == "pc_open":
        target = args.get("target")
        if not isinstance(target, str) or not target.strip():
            raise ValueError("参数 'target' 必须是非空字符串")
        return win_control.open_target(target)

    raise KeyError(f"Unknown tool: {name}")


class McpDispatcher:
    """Stateless JSON-RPC 2.0 MCP message handler."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger or logging.getLogger("pc_mcp")

    async def handle_raw(self, raw_message: str) -> str | None:
        try:
            payload = json.loads(raw_message)
        except json.JSONDecodeError:
            return json.dumps(_jsonrpc_error(None, -32700, "Parse error"), ensure_ascii=False)

        if not isinstance(payload, dict):
            return json.dumps(_jsonrpc_error(None, -32600, "Invalid Request"), ensure_ascii=False)

        reply = await self.handle_dict(payload)
        if reply is None:
            return None
        return json.dumps(reply, ensure_ascii=False)

    async def handle_dict(self, req: dict[str, Any]) -> dict[str, Any] | None:
        if req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            return _jsonrpc_error(req.get("id"), -32600, "Invalid Request")

        method: str = req["method"]
        req_id = req.get("id")

        if method.startswith("notifications/") or "id" not in req or req_id is None:
            return None

        params = req.get("params")
        if params is not None and not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params")
        params = params or {}

        if method == "initialize":
            requested_ver = params.get("protocolVersion")
            version = (
                requested_ver
                if isinstance(requested_ver, str) and requested_ver in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            self.logger.info("MCP initialize protocolVersion=%s", version)
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            self.logger.info("MCP tools/list -> %d tools", len(TOOLS))
            return _jsonrpc_result(req_id, {"tools": TOOLS})

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str) or not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, -32602, "Invalid tool name or arguments")

            if tool_name not in {t["name"] for t in TOOLS}:
                return _jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")

            self.logger.info("tools/call %s args=%s", tool_name, json.dumps(arguments, ensure_ascii=False))
            try:
                result_obj = await asyncio.to_thread(_execute_tool, tool_name, arguments)
            except ValueError as exc:
                return _jsonrpc_error(req_id, -32602, str(exc))
            except Exception as exc:
                self.logger.exception("Tool execution failed: %s", tool_name)
                result_obj = {"ok": False, "error": str(exc)}

            is_error = not bool(result_obj.get("ok", False))
            return _jsonrpc_result(
                req_id,
                {
                    "content": [
                        {"type": "text", "text": json.dumps(result_obj, ensure_ascii=False)}
                    ],
                    "isError": is_error,
                },
            )

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def _acquire_single_instance_mutex() -> int | None:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if handle and kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def _load_endpoint() -> str:
    load_dotenv(ENV_PATH, override=False)
    endpoint = (os.environ.get("MCP_ENDPOINT") or "").strip()
    return endpoint


def _validate_endpoint(endpoint: str) -> str | None:
    if not endpoint:
        return (
            f"未找到 MCP_ENDPOINT。请先复制 {BASE_DIR / '.env.example'} 为 {ENV_PATH}，"
            "并填入 xiaozhi.me 控制台里的 MCP 接入点链接 (wss://...)。"
        )
    if "YOUR_TOKEN_HERE" in endpoint or not (
        endpoint.startswith("wss://") or endpoint.startswith("ws://")
    ):
        return f"MCP_ENDPOINT 格式无效或仍是占位符，请检查 {ENV_PATH} 中的 wss:// 链接。"
    return None


async def run_websocket_loop(endpoint: str, logger: logging.Logger) -> None:
    dispatcher = McpDispatcher(logger)
    backoff = 2.0
    max_backoff = 60.0
    safe_url = redact_endpoint(endpoint)

    while True:
        try:
            logger.info("Connecting to xiaozhi.me MCP endpoint: %s", safe_url)
            async with websockets.connect(
                endpoint,
                open_timeout=15,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=10,
            ) as ws:
                logger.info("Connected to MCP endpoint successfully.")
                backoff = 2.0
                async for raw_msg in ws:
                    if isinstance(raw_msg, bytes):
                        raw_msg = raw_msg.decode("utf-8", errors="replace")
                    reply = await dispatcher.handle_raw(raw_msg)
                    if reply is not None:
                        await ws.send(reply)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            delay = min(max_backoff, backoff) + random.uniform(0.0, 1.5)
            logger.warning("WebSocket disconnected (%s); reconnecting in %.1fs...", exc, delay)
            await asyncio.sleep(delay)
            backoff = min(max_backoff, backoff * 2.0)


async def run_stdio_loop(logger: logging.Logger) -> None:
    dispatcher = McpDispatcher(logger)
    loop = asyncio.get_running_loop()
    logger.info("Running in stdio MCP mode.")
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        reply = await dispatcher.handle_raw(stripped)
        if reply is not None:
            sys.stdout.write(reply + "\n")
            sys.stdout.flush()


async def run_self_test() -> int:
    logger = setup_logger(enable_console=False)
    dispatcher = McpDispatcher(logger)

    input_size = ctypes.sizeof(win_control.INPUT)
    assert input_size in (28, 40), f"Unexpected sizeof(INPUT): {input_size}"

    redacted = redact_endpoint("wss://api.xiaozhi.me/mcp/?token=secret123456789&a=1")
    assert "secret123456789" not in redacted and "a=1" in redacted, f"Redaction failed: {redacted}"

    init_resp = json.loads(
        await dispatcher.handle_raw(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26"},
                }
            )
        )
        or "{}"
    )
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["serverInfo"]["name"] == SERVER_NAME

    notif_resp = await dispatcher.handle_raw(
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    )
    assert notif_resp is None

    ping_resp = json.loads(
        await dispatcher.handle_raw(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}))
        or "{}"
    )
    assert ping_resp["result"] == {}

    list_raw = await dispatcher.handle_raw(
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    )
    assert list_raw is not None
    list_resp = json.loads(list_raw)
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == ["pc_media_control", "pc_volume", "pc_power", "pc_open"], tool_names
    schema_bytes = len(list_raw.encode("utf-8"))

    # Non-destructive pc_open resolution checks (never launches GUI windows)
    open_checks = [
        ("微信", True, "shortcut", "微信"),
        ("音乐", True, "shortcut", "网易云音乐"),
        ("画板子", True, "shortcut", "嘉立创EDA(专业版)"),
        ("b站", True, "url", "https://www.bilibili.com"),
        ("计算器", True, "builtin", "计算器"),
        ("卸载微信", False, None, None),
        ("不存在的随机软件xyz123", False, None, None),
    ]
    resolved_summary = {}
    for query, exp_ok, exp_kind, exp_label in open_checks:
        res = win_control.resolve_open_target(query)
        assert res["ok"] is exp_ok, (query, res)
        if exp_ok:
            assert res["kind"] == exp_kind, (query, res)
            assert res["label"] == exp_label, (query, res)
            resolved_summary[query] = res["label"]

    vol_resp = json.loads(
        await dispatcher.handle_raw(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "pc_volume", "arguments": {"action": "get"}},
                }
            )
        )
        or "{}"
    )
    assert vol_resp["result"]["isError"] is False, vol_resp
    vol_payload = json.loads(vol_resp["result"]["content"][0]["text"])
    assert vol_payload["ok"] is True and isinstance(vol_payload["volume"], int)

    bad_tool = json.loads(
        await dispatcher.handle_raw(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool", "arguments": {}},
                }
            )
        )
        or "{}"
    )
    assert bad_tool["error"]["code"] == -32602

    bad_param = json.loads(
        await dispatcher.handle_raw(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "pc_volume", "arguments": {"action": "set", "level": 999}},
                }
            )
        )
        or "{}"
    )
    assert bad_param["error"]["code"] == -32602

    print(f"sizeof(INPUT)={input_size}")
    print(f"redacted={redacted}")
    print(f"tools={tool_names}, tools/list_bytes={schema_bytes}")
    print(f"open_resolved={json.dumps(resolved_summary, ensure_ascii=False)}")
    print(f"current_volume={vol_payload['volume']}%, muted={vol_payload['muted']}")
    print("ALL SELF-TESTS PASSED")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Windows PC MCP Endpoint for xiaozhi.me")
    parser.add_argument("--stdio", action="store_true", help="Run over stdin/stdout instead of WebSocket.")
    parser.add_argument("--self-test", action="store_true", help="Run non-destructive protocol and Win32 self-tests.")
    args = parser.parse_args()

    if args.self_test:
        return asyncio.run(run_self_test())

    if args.stdio:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        logger = setup_logger(enable_console=False)
        try:
            asyncio.run(run_stdio_loop(logger))
        except KeyboardInterrupt:
            pass
        return 0

    logger = setup_logger(enable_console=True)
    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle is None:
        logger.info("Another pc_mcp instance is already running; exiting cleanly.")
        return 0

    endpoint = _load_endpoint()
    err = _validate_endpoint(endpoint)
    if err:
        logger.error(err)
        ctypes.windll.kernel32.CloseHandle(mutex_handle)
        return 1

    web_srv = pc_web.start_web_server(logger)
    try:
        asyncio.run(run_websocket_loop(endpoint, logger))
    except KeyboardInterrupt:
        logger.info("Stopped by user.")
    finally:
        if web_srv is not None:
            web_srv.shutdown()
        ctypes.windll.kernel32.CloseHandle(mutex_handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
