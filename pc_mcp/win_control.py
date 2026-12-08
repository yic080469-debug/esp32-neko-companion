"""Windows PC media, master volume, power, and safe app/URL launch helpers."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import uuid
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Iterator

# Virtual-Key codes for Windows media keys
_MEDIA_VK = {
    "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
    "next": 0xB0,        # VK_MEDIA_NEXT_TRACK
    "prev": 0xB1,        # VK_MEDIA_PREV_TRACK
    "stop": 0xB2,        # VK_MEDIA_STOP
}

_INPUT_KEYBOARD = 1
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002

_HWND_BROADCAST = 0xFFFF
_WM_SYSCOMMAND = 0x0112
_SC_MONITORPOWER = 0xF170
_MONITOR_OFF = 2
_SMTO_ABORTIFHUNG = 0x0002

_CLSCTX_ALL = 23
_E_RENDER = 0
_E_CONSOLE = 0

_S_OK = 0
_S_FALSE = 1
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106 signed 32-bit

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    # MOUSEINPUT must be present so sizeof(INPUT) == 40 on 64-bit Windows.
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, guid_str: str) -> _GUID:
        return cls.from_buffer_copy(uuid.UUID(guid_str).bytes_le)


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioEndpointVolume = _GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")


def _vtbl_fn(ptr: ctypes.c_void_p, index: int, restype: object, *argtypes: object):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


@contextmanager
def _com_initialized() -> Iterator[None]:
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.restype = ctypes.c_long
    hr = ole32.CoInitializeEx(None, 0)
    if hr not in (_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE):
        raise OSError(f"CoInitializeEx failed: 0x{hr & 0xFFFFFFFF:08X}")
    try:
        yield
    finally:
        if hr in (_S_OK, _S_FALSE):
            ole32.CoUninitialize()


@contextmanager
def _endpoint_volume() -> Iterator[ctypes.c_void_p]:
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.restype = ctypes.c_long

    with _com_initialized():
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        vol_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDeviceEnumerator),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IMMDeviceEnumerator),
                ctypes.byref(enum_ptr),
            )
            if hr != 0:
                raise OSError(f"CoCreateInstance(MMDeviceEnumerator) failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IMMDeviceEnumerator::GetDefaultAudioEndpoint = index 4
            get_ep = _vtbl_fn(
                enum_ptr,
                4,
                ctypes.c_long,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
            )
            hr = get_ep(enum_ptr, _E_RENDER, _E_CONSOLE, ctypes.byref(dev_ptr))
            if hr != 0:
                raise OSError(f"GetDefaultAudioEndpoint failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IMMDevice::Activate = index 3
            activate = _vtbl_fn(
                dev_ptr,
                3,
                ctypes.c_long,
                ctypes.POINTER(_GUID),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )
            hr = activate(
                dev_ptr,
                ctypes.byref(_IID_IAudioEndpointVolume),
                _CLSCTX_ALL,
                None,
                ctypes.byref(vol_ptr),
            )
            if hr != 0:
                raise OSError(f"IMMDevice::Activate(IAudioEndpointVolume) failed: 0x{hr & 0xFFFFFFFF:08X}")

            yield vol_ptr
        finally:
            for ptr in (vol_ptr, dev_ptr, enum_ptr):
                if ptr.value:
                    _vtbl_fn(ptr, 2, ctypes.c_ulong)(ptr)


def _read_volume_state(vol_ptr: ctypes.c_void_p) -> tuple[int, bool]:
    level = ctypes.c_float()
    muted = wintypes.BOOL()
    # IAudioEndpointVolume::GetMasterVolumeLevelScalar = index 9, GetMute = index 15
    hr1 = _vtbl_fn(vol_ptr, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(
        vol_ptr, ctypes.byref(level)
    )
    if hr1 != 0:
        raise OSError(f"GetMasterVolumeLevelScalar failed: 0x{hr1 & 0xFFFFFFFF:08X}")
    hr2 = _vtbl_fn(vol_ptr, 15, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(
        vol_ptr, ctypes.byref(muted)
    )
    if hr2 != 0:
        raise OSError(f"GetMute failed: 0x{hr2 & 0xFFFFFFFF:08X}")
    return max(0, min(100, round(level.value * 100))), bool(muted.value)


def _set_volume_scalar(vol_ptr: ctypes.c_void_p, percent: int) -> None:
    clamped = max(0, min(100, int(percent)))
    # IAudioEndpointVolume::SetMasterVolumeLevelScalar = index 7
    hr = _vtbl_fn(
        vol_ptr, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p
    )(vol_ptr, ctypes.c_float(clamped / 100.0), None)
    if hr != 0:
        raise OSError(f"SetMasterVolumeLevelScalar failed: 0x{hr & 0xFFFFFFFF:08X}")


def _set_mute(vol_ptr: ctypes.c_void_p, mute: bool) -> None:
    # IAudioEndpointVolume::SetMute = index 14
    hr = _vtbl_fn(
        vol_ptr, 14, ctypes.c_long, wintypes.BOOL, ctypes.c_void_p
    )(vol_ptr, wintypes.BOOL(1 if mute else 0), None)
    if hr != 0:
        raise OSError(f"SetMute failed: 0x{hr & 0xFFFFFFFF:08X}")


def send_media_action(action: str) -> dict:
    """Send a global Windows media key event."""
    if action not in _MEDIA_VK:
        return {
            "ok": False,
            "error": f"不支持的媒体动作 '{action}'，可选: play_pause, next, prev, stop",
        }

    vk = _MEDIA_VK[action]
    down = INPUT(type=_INPUT_KEYBOARD)
    down.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=_KEYEVENTF_EXTENDEDKEY, time=0, dwExtraInfo=None)

    up = INPUT(type=_INPUT_KEYBOARD)
    up.ki = _KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=_KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP,
        time=0,
        dwExtraInfo=None,
    )

    inputs = (INPUT * 2)(down, up)
    sent = ctypes.windll.user32.SendInput(2, ctypes.byref(inputs), ctypes.sizeof(INPUT))
    if sent != 2:
        err = ctypes.GetLastError()
        return {"ok": False, "action": action, "error": f"SendInput 仅发送 {sent}/2 个事件 (err={err})"}

    labels = {
        "play_pause": "已切换播放/暂停",
        "next": "已切换到下一首",
        "prev": "已切换到上一首",
        "stop": "已停止媒体播放",
    }
    return {"ok": True, "action": action, "message": labels[action]}


def control_volume(action: str, level: int | None = None, step: int = 10) -> dict:
    """Read or adjust Windows master audio volume and mute state."""
    valid_actions = {"get", "set", "up", "down", "mute", "unmute", "toggle_mute"}
    if action not in valid_actions:
        return {
            "ok": False,
            "error": f"不支持的音量动作 '{action}'，可选: {', '.join(sorted(valid_actions))}",
        }

    step = max(1, min(50, int(step)))

    try:
        with _endpoint_volume() as vol_ptr:
            current_vol, current_muted = _read_volume_state(vol_ptr)

            if action == "set":
                if level is None:
                    return {"ok": False, "error": "action='set' 时必须提供 level (0-100)"}
                target = max(0, min(100, int(level)))
                _set_volume_scalar(vol_ptr, target)
            elif action == "up":
                target = min(100, current_vol + step)
                _set_volume_scalar(vol_ptr, target)
            elif action == "down":
                target = max(0, current_vol - step)
                _set_volume_scalar(vol_ptr, target)
            elif action == "mute":
                _set_mute(vol_ptr, True)
            elif action == "unmute":
                _set_mute(vol_ptr, False)
            elif action == "toggle_mute":
                _set_mute(vol_ptr, not current_muted)

            final_vol, final_muted = _read_volume_state(vol_ptr)
            return {
                "ok": True,
                "action": action,
                "volume": final_vol,
                "muted": final_muted,
            }
    except Exception as exc:
        return {"ok": False, "action": action, "error": str(exc)}


def _run_shutdown_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["shutdown", *args],
        capture_output=True,
        text=True,
        creationflags=_CREATE_NO_WINDOW,
        check=False,
    )


def control_power(action: str, minutes: int = 30) -> dict:
    """Lock Windows PC, turn off display, or schedule/cancel shutdown."""
    valid_actions = {"lock", "screen_off", "shutdown_schedule", "shutdown_cancel"}
    if action not in valid_actions:
        return {
            "ok": False,
            "error": f"不支持的电源动作 '{action}'，可选: {', '.join(sorted(valid_actions))}",
        }

    if action == "lock":
        ok = bool(ctypes.windll.user32.LockWorkStation())
        if not ok:
            return {"ok": False, "action": action, "error": f"LockWorkStation 失败 (err={ctypes.GetLastError()})"}
        return {"ok": True, "action": action, "message": "电脑已锁屏"}

    if action == "screen_off":
        result = ctypes.c_ulong(0)
        ok = ctypes.windll.user32.SendMessageTimeoutW(
            _HWND_BROADCAST,
            _WM_SYSCOMMAND,
            _SC_MONITORPOWER,
            _MONITOR_OFF,
            _SMTO_ABORTIFHUNG,
            1000,
            ctypes.byref(result),
        )
        if not ok:
            return {"ok": False, "action": action, "error": f"息屏指令发送失败 (err={ctypes.GetLastError()})"}
        return {"ok": True, "action": action, "message": "已发送熄灭显示器指令"}

    if action == "shutdown_schedule":
        mins = max(1, min(720, int(minutes)))
        seconds = mins * 60
        proc = _run_shutdown_cmd(["/s", "/t", str(seconds)])
        if proc.returncode == 1190:
            _run_shutdown_cmd(["/a"])
            proc = _run_shutdown_cmd(["/s", "/t", str(seconds)])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
            return {"ok": False, "action": action, "error": f"定时关机设置失败: {detail}"}
        return {
            "ok": True,
            "action": action,
            "minutes": mins,
            "message": f"已设定 {mins} 分钟后自动关机",
        }

    # shutdown_cancel
    proc = _run_shutdown_cmd(["/a"])
    if proc.returncode == 0:
        return {"ok": True, "action": action, "message": "已取消定时关机"}
    if proc.returncode == 1116:
        return {"ok": True, "action": action, "message": "当前没有待执行的定时关机"}
    detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
    return {"ok": False, "action": action, "error": f"取消定时关机失败: {detail}"}


_BASE_DIR = Path(__file__).resolve().parent
_APPS_CONFIG_PATH = _BASE_DIR / "apps.json"
_APPS_LOCAL_CONFIG_PATH = _BASE_DIR / "apps.local.json"

_EXCLUDED_SHORTCUT_KEYWORDS = (
    "卸载",
    "uninstall",
    "remove",
    "reset",
    "error reporter",
    "updater",
    "更新工具",
    "日志",
    "readme",
    "manual",
    "documentation",
)

_BUILTIN_ALLOWLIST = {
    "calc": ("计算器", "calc.exe"),
    "notepad": ("记事本", "notepad.exe"),
    "mspaint": ("画图", "mspaint.exe"),
    "explorer": ("文件资源管理器", "explorer.exe"),
    "taskmgr": ("任务管理器", "taskmgr.exe"),
    "ms-settings:": ("系统设置", "ms-settings:"),
}


def _norm_key(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _load_app_config() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    websites: dict[str, str] = {}
    app_aliases: dict[str, str] = {}
    custom_paths: dict[str, str] = {}

    for path in (_APPS_CONFIG_PATH, _APPS_LOCAL_CONFIG_PATH):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for k, v in (data.get("websites") or {}).items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                websites[_norm_key(k)] = v.strip()
        for k, v in (data.get("app_aliases") or {}).items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                app_aliases[_norm_key(k)] = v.strip()
        for k, v in (data.get("custom_paths") or {}).items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                custom_paths[_norm_key(k)] = v.strip()

    return websites, app_aliases, custom_paths


def _scan_shortcuts() -> list[tuple[str, Path]]:
    roots = [
        os.environ.get("APPDATA", "") and str(Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"),
        os.environ.get("USERPROFILE", "") and str(Path(os.environ["USERPROFILE"]) / "Desktop"),
        os.environ.get("ProgramData", "") and str(Path(os.environ["ProgramData"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"),
        os.environ.get("PUBLIC", "") and str(Path(os.environ["PUBLIC"]) / "Desktop"),
    ]
    seen: set[str] = set()
    shortcuts: list[tuple[str, Path]] = []

    for root in roots:
        if not root:
            continue
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        for lnk in root_path.rglob("*.lnk"):
            stem = lnk.stem.strip()
            if not stem:
                continue
            stem_l = stem.lower()
            if any(bad in stem_l for bad in _EXCLUDED_SHORTCUT_KEYWORDS):
                continue
            if stem_l in seen:
                continue
            seen.add(stem_l)
            shortcuts.append((stem, lnk))

    return shortcuts


def _resolve_builtin(builtin_key: str) -> tuple[str, str] | None:
    if builtin_key == "wt":
        exe = shutil.which("wt.exe") or "powershell.exe"
        return ("Windows 终端", exe)
    return _BUILTIN_ALLOWLIST.get(builtin_key)


def _match_shortcut(query: str, shortcuts: list[tuple[str, Path]]) -> tuple[str, Path] | None:
    q = _norm_key(query)
    if not q:
        return None

    exact: list[tuple[str, Path]] = []
    prefix: list[tuple[str, Path]] = []
    substr: list[tuple[str, Path]] = []

    for stem, path in shortcuts:
        stem_l = stem.lower()
        if stem_l == q:
            exact.append((stem, path))
        elif stem_l.startswith(q):
            prefix.append((stem, path))
        elif q in stem_l:
            substr.append((stem, path))

    if exact:
        return exact[0]
    if prefix:
        prefix.sort(key=lambda item: len(item[0]))
        return prefix[0]
    if substr:
        substr.sort(key=lambda item: len(item[0]))
        return substr[0]
    return None


def resolve_open_target(target: str) -> dict:
    """Resolve an app name, alias, or URL safely without launching it."""
    raw = (target or "").strip()
    if not raw:
        return {"ok": False, "error": "target 不能为空"}

    if raw.lower().startswith(("http://", "https://")):
        return {"ok": True, "kind": "url", "label": raw, "launch": raw}

    websites, app_aliases, custom_paths = _load_app_config()
    shortcuts = _scan_shortcuts()

    def _resolve_query(q_raw: str) -> dict | None:
        q = _norm_key(q_raw)
        if not q:
            return None

        if q in websites:
            url = websites[q]
            return {"ok": True, "kind": "url", "label": url, "launch": url}

        if q in custom_paths:
            custom_val = custom_paths[q]
            if custom_val.lower().startswith(("http://", "https://")):
                return {"ok": True, "kind": "url", "label": custom_val, "launch": custom_val}
            custom_path = Path(custom_val)
            if custom_path.exists():
                return {"ok": True, "kind": "path", "label": custom_path.stem or custom_val, "launch": str(custom_path)}
            return {"ok": False, "error": f"自定义路径不存在: {custom_val}"}

        search_term = q
        if q in app_aliases:
            alias_target = app_aliases[q]
            if alias_target.startswith("builtin:"):
                builtin_key = alias_target[len("builtin:") :]
                resolved_builtin = _resolve_builtin(builtin_key)
                if resolved_builtin:
                    label, launch_exe = resolved_builtin
                    return {"ok": True, "kind": "builtin", "label": label, "launch": launch_exe}
            else:
                search_term = alias_target

        matched = _match_shortcut(search_term, shortcuts)
        if matched:
            stem, path = matched
            return {"ok": True, "kind": "shortcut", "label": stem, "launch": str(path)}
        return None

    resolved = _resolve_query(raw)
    if resolved is not None:
        return resolved

    if raw.startswith("打开") and len(raw) > 2:
        fallback = _resolve_query(raw[2:].strip())
        if fallback is not None:
            return fallback

    return {"ok": False, "error": f"未找到已安装的软件或常用网站: {raw}"}


def open_target(target: str) -> dict:
    """Safely launch a resolved Windows application shortcut, allowlisted tool, or URL."""
    resolved = resolve_open_target(target)
    if not resolved.get("ok"):
        return resolved

    try:
        os.startfile(resolved["launch"])
    except Exception as exc:
        return {"ok": False, "target": target, "error": f"启动失败: {exc}"}

    return {
        "ok": True,
        "target": target,
        "kind": resolved["kind"],
        "opened": resolved["label"],
        "message": f"已打开 {resolved['label']}",
    }
