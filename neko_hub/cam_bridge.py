"""Host Termux camera and battery HTTP bridge on 127.0.0.1:8092 (stdlib only)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HOST = os.environ.get("CAM_BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("CAM_BRIDGE_PORT", "8092"))

_CAM_LOCK = threading.Lock()
_BATT_LOCK = threading.Lock()


def _run_json_cmd(cmd: list[str], timeout_sec: float) -> tuple[dict | None, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except FileNotFoundError:
        return None, "not_found"
    except Exception as exc:
        return None, str(exc)
    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    try:
        return json.loads(proc.stdout), ""
    except Exception:
        return None, "invalid_json"


def _snap_photo(cam_id: str) -> tuple[bytes | None, str]:
    if not shutil.which("termux-camera-photo"):
        return None, "termux-camera-photo not found in Termux"
    with _CAM_LOCK:
        fd, tmp_path = tempfile.mkstemp(prefix="neko_snap_", suffix=".jpg")
        os.close(fd)
        try:
            proc = subprocess.run(
                ["termux-camera-photo", "-c", cam_id, tmp_path],
                capture_output=True,
                text=True,
                timeout=8.0,
                check=False,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
                return None, f"termux-camera-photo failed: {err}"
            if not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) < 1024:
                return None, "captured image is empty or smaller than 1KB"
            with open(tmp_path, "rb") as fh:
                return fh.read(), ""
        except subprocess.TimeoutExpired:
            return (
                None,
                "termux-camera-photo timed out — please enable Camera & Allow Background Activity/Auto-launch for Termux:API in ColorOS settings",
            )
        except Exception as exc:
            return None, f"camera error: {exc}"
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass


class BridgeHandler(BaseHTTPRequestHandler):
    """Serve /health and /snap on loopback only."""

    def log_message(self, format: str, *args) -> None:
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            cam_bin = bool(shutil.which("termux-camera-photo"))
            batt = None
            api_ready = False
            batt_err = ""
            if shutil.which("termux-battery-status"):
                with _BATT_LOCK:
                    batt, batt_err = _run_json_cmd(["termux-battery-status"], 2.0)
                api_ready = batt is not None
            else:
                batt_err = "termux-battery-status not found"
            self._send_json(
                200,
                {
                    "ok": True,
                    "camera_bin": cam_bin,
                    "termux_api_ready": api_ready,
                    "battery": batt,
                    "termux_api_error": batt_err,
                },
            )
            return

        if parsed.path == "/snap":
            qs = parse_qs(parsed.query)
            cam_id = (qs.get("cam") or ["0"])[0].strip()
            if cam_id not in {"0", "1", "2", "3"}:
                cam_id = "0"
            data, err = _snap_photo(cam_id)
            if data is None:
                self._send_json(503, {"ok": False, "error": err})
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._send_json(404, {"ok": False, "error": "not found"})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), BridgeHandler)
    print(f"[cam_bridge] listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
