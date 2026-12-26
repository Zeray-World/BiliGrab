# -*- coding: utf-8 -*-
"""便携配置、历史记录、已完成任务的读写（全部存在程序目录下）。"""
import json
import os
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = APP_DIR / "web"
CONFIG_FILE = APP_DIR / "config.json"
HISTORY_FILE = APP_DIR / "history.json"
DONE_FILE = APP_DIR / "done.json"
COOKIE_FILE = APP_DIR / "cookies.txt"
APP_VERSION = "1.0.0"

DEFAULTS = {
    "download_dir": "",
    "max_concurrent": 2,
    "default_quality": "1080",
    "mp3_bitrate": "320",
    "open_folder_after": False,
    "bg_image": "",
    "cookies": {},
    "user": {"uname": "", "face": "", "mid": "", "vip": False},
}

_lock = threading.RLock()
_cache = None


def _read_json(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return fallback


def _write_json(path, data):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load():
    global _cache
    with _lock:
        if _cache is None:
            data = dict(DEFAULTS)
            loaded = _read_json(CONFIG_FILE, {})
            if isinstance(loaded, dict):
                data.update(loaded)
            if not isinstance(data.get("download_dir"), str):
                data["download_dir"] = DEFAULTS["download_dir"]
            try:
                mc = int(data.get("max_concurrent"))
            except (TypeError, ValueError):
                mc = DEFAULTS["max_concurrent"]
            data["max_concurrent"] = max(1, min(8, mc))
            if not isinstance(data.get("cookies"), dict):
                data["cookies"] = {}
            if not isinstance(data.get("user"), dict):
                data["user"] = dict(DEFAULTS["user"])
            _cache = data
        return _cache


def save():
    with _lock:
        if _cache is not None:
            _write_json(CONFIG_FILE, _cache)


def update(patch):
    with _lock:
        data = load()
        for k, v in (patch or {}).items():
            if k in DEFAULTS:
                data[k] = v
        save()
        return dict(data)


def download_dir():
    d = (load().get("download_dir") or "").strip()
    p = Path(d) if d else (Path.home() / "Downloads" / "BiliGrab")
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_cookie_file():
    """把登录 Cookie 写成 yt-dlp 可读的 Netscape 格式；未登录时返回 None。"""
    cookies = load().get("cookies") or {}
    if not cookies:
        try:
            COOKIE_FILE.unlink()
        except FileNotFoundError:
            pass
        return None
    expires = int(time.time()) + 86400 * 30
    lines = ["# Netscape HTTP Cookie File"]
    for k, v in cookies.items():
        if not k or v is None:
            continue
        lines.append("\t".join([".bilibili.com", "TRUE", "/", "TRUE", str(expires), str(k), str(v)]))
    COOKIE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return COOKIE_FILE


def bg_url():
    """返回 web 目录下可直接相对引用的自定义背景图文件名；未设置时返回空串（使用内置渐变背景）。"""
    name = (load().get("bg_image") or "").strip()
    if name and (WEB_DIR / name).is_file():
        return name
    return ""


def get_history():
    data = _read_json(HISTORY_FILE, [])
    return data if isinstance(data, list) else []


def add_history(item):
    with _lock:
        items = [x for x in get_history() if x.get("bvid") != item.get("bvid")]
        items.insert(0, item)
        _write_json(HISTORY_FILE, items[:80])
        return items[:80]


def remove_history(bvid):
    with _lock:
        items = [x for x in get_history() if x.get("bvid") != bvid]
        _write_json(HISTORY_FILE, items)
        return items


def clear_history():
    with _lock:
        _write_json(HISTORY_FILE, [])
        return []


def get_done():
    data = _read_json(DONE_FILE, [])
    return data if isinstance(data, list) else []


def save_done(items):
    with _lock:
        _write_json(DONE_FILE, items[:300])
