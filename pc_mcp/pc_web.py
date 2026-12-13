"""Lightweight LAN Web Remote UI for Windows pc_mcp (stdlib ThreadingHTTPServer, port 8095)."""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import win_control

BASE_DIR = Path(__file__).resolve().parent
APPS_JSON_PATH = BASE_DIR / "apps.json"

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>💻 Windows 电脑遥控台 · Neko PC</title>
<style>
:root{--bg:#0b0e17;--card:rgba(22,28,45,.88);--bd:rgba(88,196,221,.22);--txt:#eef4ff;--mut:#8b9bb4;--acc:#58c4dd;--acc2:#a855f7;--ok:#34d399;--err:#f43f5e}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:radial-gradient(circle at 20% 10%,rgba(88,196,221,.13),transparent 42%),var(--bg);color:var(--txt);min-height:100vh;padding:16px 12px 36px}
.wrap{max-width:760px;margin:0 auto}
header{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;background:var(--card);border:1px solid var(--bd);border-radius:16px;margin-bottom:14px}
h1{font-size:17px;background:linear-gradient(90deg,#93e6fb,#c4b5fd);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.hint{font-size:12px;color:var(--mut)}
.card{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:16px;margin-bottom:14px}
.hd{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}
.title{font-size:14px;font-weight:700;color:#bae6fd}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.btn{flex:1;min-width:76px;border:1px solid var(--bd);background:rgba(255,255,255,.06);color:var(--txt);padding:9px 12px;border-radius:10px;font-size:13px;font-weight:600;cursor:pointer}
.btn:hover{background:rgba(255,255,255,.12)}
.btn.sm{flex:0 0 auto;min-width:auto;padding:6px 11px;font-size:12px}
.btn.pri{background:linear-gradient(135deg,#0ea5e9,#8b5cf6);border-color:transparent;color:#fff}
.btn.ok{background:rgba(52,211,153,.18);border-color:rgba(52,211,153,.45);color:#6ee7b7}
.btn.err{background:rgba(244,63,94,.18);border-color:rgba(244,63,94,.45);color:#fda4af}
input[type=range]{width:100%;accent-color:#58c4dd;height:7px}
input[type=text],input[type=number],select{background:rgba(0,0,0,.32);border:1px solid var(--bd);color:var(--txt);padding:7px 10px;border-radius:9px;font-size:13px;outline:none}
.chips{display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:8px}
.chip{display:flex;align-items:center;justify-content:space-between;gap:4px;padding:7px 9px;border-radius:10px;background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.09);font-size:12px}
.chip b{cursor:pointer;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chip .x{cursor:pointer;color:#fda4af;font-weight:700;padding:0 4px}
.toast{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:rgba(15,20,35,.95);border:1px solid var(--acc);color:#fff;padding:8px 16px;border-radius:999px;font-size:12px;opacity:0;pointer-events:none;transition:.2s}
.toast.show{opacity:1}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>💻 Windows 电脑遥控台</h1>
      <div class="hint" id="hostInfo">局域网直连 · 躺床一键遥控</div>
    </div>
    <button class="btn sm" onclick="loadState(true)">刷新</button>
  </header>

  <section class="card">
    <div class="hd">
      <span class="title">🔊 系统主音量 & 媒体控制</span>
      <strong id="volVal" style="color:#58c4dd">--%</strong>
    </div>
    <input type="range" id="volSlider" min="0" max="100" value="50" oninput="document.getElementById('volVal').textContent=this.value+'%'" onchange="setVol(+this.value)" style="margin-bottom:12px">
    <div class="row">
      <button class="btn" id="muteBtn" onclick="toggleMute()">🔇 静音</button>
      <button class="btn" onclick="media('prev','上一曲')">⏮ 上一曲</button>
      <button class="btn pri" onclick="media('play_pause','播放/暂停')">⏯ 播/停</button>
      <button class="btn" onclick="media('next','下一曲')">⏭ 下一曲</button>
    </div>
  </section>

  <section class="card">
    <div class="hd"><span class="title">⏻ 电源 & 锁屏控制</span></div>
    <div class="row" style="margin-bottom:10px">
      <button class="btn" onclick="power('lock',0,'已锁屏')">🔒 立即锁屏</button>
      <button class="btn" onclick="power('screen_off',0,'已关闭显示器')">🖥️ 关闭显示器</button>
    </div>
    <div class="row">
      <input type="number" id="shutMin" min="1" max="720" value="30" style="width:78px">
      <span class="hint">分钟后关机</span>
      <button class="btn sm err" onclick="if(confirm('确定设置定时关机？'))power('shutdown_schedule',+$('shutMin').value||30,'已设定时关机')">⏱️ 定时关机</button>
      <button class="btn sm ok" onclick="power('shutdown_cancel',0,'已取消定时关机')">✅ 取消关机</button>
    </div>
  </section>

  <section class="card">
    <div class="hd"><span class="title">🚀 快捷启动软件 & 网站（apps.json）</span></div>
    <div class="row" style="margin-bottom:10px">
      <input type="text" id="openInput" placeholder="输入任意软件名或网址立即打开..." style="flex:1">
      <button class="btn sm pri" onclick="openTarget($('openInput').value)">打开</button>
    </div>
    <div class="hint" style="margin:6px 0">常用软件</div>
    <div class="chips" id="appsList" style="margin-bottom:12px"></div>
    <div class="hint" style="margin:6px 0">常用网站</div>
    <div class="chips" id="webList" style="margin-bottom:12px"></div>
    <div class="row">
      <select id="addKind"><option value="app_aliases">新增软件别名</option><option value="websites">新增网站</option></select>
      <input type="text" id="addKey" placeholder="名称（如 网易云）" style="width:120px">
      <input type="text" id="addVal" placeholder="目标（软件名或 https://...）" style="flex:1;min-width:140px">
      <button class="btn sm ok" onclick="addEntry()">➕ 添加</button>
    </div>
  </section>
</div>
<div class="toast" id="toast"></div>
<script>
const $=id=>document.getElementById(id);
let appsData={websites:{},app_aliases:{}};
function toast(m){const e=$('toast');e.textContent=m;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),2000);}
async function post(url,body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return r.json();}
async function loadState(notify){
  try{
    const r=await fetch('/api/state'); const d=await r.json();
    $('volSlider').value=d.volume??50; $('volVal').textContent=(d.volume??'--')+'%'+(d.muted?' (静音)':'');
    $('muteBtn').textContent=d.muted?'🔊 取消静音':'🔇 静音';
    $('hostInfo').textContent=`${d.lan_url||location.origin} · MCP 联动在线`;
    appsData={websites:d.websites||{},app_aliases:d.app_aliases||{}};
    renderApps();
    if(notify) toast('状态已刷新');
  }catch(e){toast('刷新失败');}
}
function renderApps(){
  $('appsList').innerHTML=Object.entries(appsData.app_aliases).map(([k,v])=>`<div class="chip"><b title="${v}" onclick="openTarget('${k.replace(/'/g,"\\'")}')">📦 ${k}</b><span class="x" onclick="delEntry('app_aliases','${k.replace(/'/g,"\\'")}')">×</span></div>`).join('');
  $('webList').innerHTML=Object.entries(appsData.websites).map(([k,v])=>`<div class="chip"><b title="${v}" onclick="openTarget('${k.replace(/'/g,"\\'")}')">🌐 ${k}</b><span class="x" onclick="delEntry('websites','${k.replace(/'/g,"\\'")}')">×</span></div>`).join('');
}
async function setVol(v){const d=await post('/api/volume',{action:'set',level:v});toast('电脑音量 '+(d.volume??v)+'%');loadState(false);}
async function toggleMute(){const d=await post('/api/volume',{action:'toggle_mute'});toast(d.muted?'已静音':'已取消静音');loadState(false);}
async function media(action,lbl){await post('/api/media',{action});toast('媒体: '+lbl);}
async function power(action,minutes,lbl){const d=await post('/api/power',{action,minutes});toast(d.ok?lbl:(d.error||'操作失败'));}
async function openTarget(t){t=(t||'').trim();if(!t)return;const d=await post('/api/open',{target:t});toast(d.ok?('已打开: '+t):(d.error||'打开失败'));}
async function addEntry(){
  const kind=$('addKind').value, k=$('addKey').value.trim(), v=$('addVal').value.trim();
  if(!k||!v){toast('请填写名称和目标');return;}
  appsData[kind][k]=v;
  const d=await post('/api/apps/save',appsData);
  if(d.ok){$('addKey').value='';$('addVal').value='';toast('已保存到 apps.json');loadState(false);}else toast('保存失败');
}
async function delEntry(kind,k){
  if(!confirm('删除快捷项「'+k+'」？'))return;
  delete appsData[kind][k];
  const d=await post('/api/apps/save',appsData);
  if(d.ok){toast('已删除');loadState(false);}
}
loadState(false);
</script>
</body>
</html>
"""


def _lan_ip() -> str:
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith(("192.168.", "10.", "172.")):
                return ip
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _load_apps_raw() -> dict[str, Any]:
    if not APPS_JSON_PATH.is_file():
        return {"websites": {}, "app_aliases": {}, "builtin_commands": {}}
    try:
        return json.loads(APPS_JSON_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"websites": {}, "app_aliases": {}, "builtin_commands": {}}


def _save_apps_raw(websites: dict[str, str], app_aliases: dict[str, str]) -> None:
    raw = _load_apps_raw()
    raw["websites"] = {str(k): str(v) for k, v in websites.items() if str(k).strip() and str(v).strip()}
    raw["app_aliases"] = {str(k): str(v) for k, v in app_aliases.items() if str(k).strip() and str(v).strip()}
    APPS_JSON_PATH.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def start_web_server(logger: logging.Logger | None = None, port: int | None = None) -> ThreadingHTTPServer | None:
    bind_port = port or int(os.environ.get("PC_WEB_PORT", "8095"))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            if logger:
                logger.debug("pc_web %s - " + fmt, self.address_string(), *args)

        def _send_json(self, code: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            ln = int(self.headers.get("Content-Length", "0") or 0)
            if ln <= 0 or ln > 65536:
                return {}
            return json.loads(self.rfile.read(ln).decode("utf-8"))

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if self.path == "/api/state":
                vol = win_control.control_volume("get")
                apps = _load_apps_raw()
                self._send_json(200, {
                    "ok": True,
                    "volume": vol.get("volume"),
                    "muted": vol.get("muted"),
                    "lan_url": f"http://{_lan_ip()}:{bind_port}",
                    "websites": apps.get("websites") or {},
                    "app_aliases": apps.get("app_aliases") or {},
                })
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            try:
                body = self._read_json()
                if self.path == "/api/volume":
                    res = win_control.control_volume(
                        str(body.get("action", "get")),
                        body.get("level"),
                        int(body.get("step", 10)),
                    )
                    self._send_json(200, res)
                elif self.path == "/api/media":
                    res = win_control.send_media_action(str(body.get("action", "play_pause")))
                    self._send_json(200, res)
                elif self.path == "/api/power":
                    res = win_control.control_power(
                        str(body.get("action", "")),
                        int(body.get("minutes", 30)),
                    )
                    self._send_json(200, res)
                elif self.path == "/api/open":
                    res = win_control.open_target(str(body.get("target", "")))
                    self._send_json(200, res)
                elif self.path == "/api/apps/save":
                    _save_apps_raw(body.get("websites") or {}, body.get("app_aliases") or {})
                    self._send_json(200, {"ok": True})
                else:
                    self._send_json(404, {"ok": False, "error": "not found"})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", bind_port), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True, name="pc_web_ui")
        t.start()
        if logger:
            logger.info("Windows PC Web Remote UI listening on http://%s:%d", _lan_ip(), bind_port)
        start_cloud_bridge(logger, bind_port)
        return srv
    except OSError as exc:
        if logger:
            logger.warning("pc_web failed to bind port %d: %s", bind_port, exc)
        start_cloud_bridge(logger, bind_port)
        return None


def _execute_pc_command(kind: str, body: dict[str, Any]) -> None:
    if kind == "volume":
        win_control.control_volume(
            str(body.get("action", "get")),
            body.get("level"),
            int(body.get("step", 10)),
        )
    elif kind == "media":
        win_control.send_media_action(str(body.get("action", "play_pause")))
    elif kind == "power":
        win_control.control_power(str(body.get("action", "")), int(body.get("minutes", 30)))
    elif kind == "open":
        win_control.open_target(str(body.get("target", "")))
    elif kind == "apps_save":
        _save_apps_raw(body.get("websites") or {}, body.get("app_aliases") or {})


def start_cloud_bridge(logger: logging.Logger | None = None, bind_port: int = 8095) -> None:
    cloud_url = (os.environ.get("PC_CLOUD_URL") or "").strip().rstrip("/")
    cloud_token = (os.environ.get("PC_CLOUD_TOKEN") or "").strip()
    if not cloud_url or not cloud_token:
        if logger:
            logger.info("pc_cloud_bridge disabled (PC_CLOUD_URL/PC_CLOUD_TOKEN not set)")
        return

    def _loop() -> None:
        endpoint = f"{cloud_url}/api/pc/poll"
        if logger:
            logger.info("pc_cloud_bridge started -> %s", endpoint)
        while True:
            quick_next = False
            try:
                vol = win_control.control_volume("get")
                apps = _load_apps_raw()
                payload = json.dumps({
                    "volume": vol.get("volume"),
                    "muted": vol.get("muted"),
                    "lan_url": f"http://{_lan_ip()}:{bind_port}",
                    "websites": apps.get("websites") or {},
                    "app_aliases": apps.get("app_aliases") or {},
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    endpoint,
                    data=payload,
                    headers={"Content-Type": "application/json", "X-Neko-Token": cloud_token},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                cmds = res.get("commands") or []
                for c in cmds:
                    try:
                        _execute_pc_command(str(c.get("type") or ""), c.get("payload") or {})
                        quick_next = True
                    except Exception as exc:
                        if logger:
                            logger.warning("pc_cloud_bridge cmd error: %s", exc)
            except Exception as exc:
                if logger:
                    logger.debug("pc_cloud_bridge poll error: %s", exc)
            time.sleep(0.5 if quick_next else 3.0)

    threading.Thread(target=_loop, daemon=True, name="pc_cloud_bridge").start()
