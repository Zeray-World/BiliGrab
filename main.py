# -*- coding: utf-8 -*-
"""BiliGrab —— B站视频下载工具入口与前后端桥接。"""
import json
import os
import shutil
import sys
import time
import traceback
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

import webview

from core import bili, config, downloader
from core.tasks import TaskManager


def _err_text(e):
    text = str(e) or e.__class__.__name__
    return text.replace("ERROR: ", "").strip()[:300]


class Api:
    def __init__(self):
        # 注意：pywebview 会递归暴露 js_api 的公开属性，非接口成员必须用下划线开头
        self._window = None
        self._maximized = False
        self._bili = bili.Bili()
        self._bili.apply_cookies(config.load().get("cookies"))
        self._manager = TaskManager(on_event=self._emit, bili_client=self._bili)

    # ---------- 事件推送 ----------
    def _emit(self, payload):
        w = self._window
        if not w:
            return
        try:
            w.evaluate_js("window.__emit && window.__emit(%s)" % json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    # ---------- 基础信息 ----------
    def _public_config(self, cfg=None):
        cfg = cfg or config.load()
        return {
            "download_dir": str(config.download_dir()),
            "max_concurrent": int(cfg.get("max_concurrent") or 2),
            "default_quality": str(cfg.get("default_quality") or "1080"),
            "mp3_bitrate": str(cfg.get("mp3_bitrate") or "320"),
            "open_folder_after": bool(cfg.get("open_folder_after")),
            "has_custom_bg": bool(cfg.get("bg_image")),
        }

    def _login_state(self):
        cookies = config.load().get("cookies") or {}
        if not cookies:
            return {"logged_in": False, "uname": "", "face": "", "mid": "", "vip": False}
        state = self._bili.nav()
        if state.get("logged_in"):
            config.update({"user": {
                "uname": state["uname"], "face": state["face"],
                "mid": state["mid"], "vip": state["vip"],
            }})
        return state

    def get_boot(self):
        return {
            "ok": True,
            "version": config.APP_VERSION,
            "config": self._public_config(),
            "login": self._login_state(),
            "history": config.get_history(),
            "tasks": self._manager.snapshot(),
            "bg_url": config.bg_url(),
            "app_dir": str(config.APP_DIR),
        }

    def get_history(self):
        return {"ok": True, "history": config.get_history()}

    # ---------- 解析 ----------
    def _build_detail(self, data, heights):
        owner = data.get("owner") or {}
        stat = data.get("stat") or {}
        pages = []
        for p in data.get("pages") or []:
            pages.append({
                "page": int(p.get("page") or 1),
                "cid": p.get("cid"),
                "part": p.get("part") or ("P%d" % int(p.get("page") or 1)),
                "duration": int(p.get("duration") or 0),
            })
        if not pages:
            pages.append({
                "page": 1, "cid": data.get("cid"),
                "part": data.get("title") or "",
                "duration": int(data.get("duration") or 0),
            })
        if not heights:
            heights = [1080, 720, 480, 360]
        return {
            "bvid": data.get("bvid") or "",
            "aid": data.get("aid"),
            "title": data.get("title") or "",
            "pic": bili.https_url(data.get("pic") or ""),
            "desc": (data.get("desc") or "").strip(),
            "uploader": owner.get("name") or "",
            "face": bili.https_url(owner.get("face") or ""),
            "mid": str(owner.get("mid") or ""),
            "duration": int(data.get("duration") or 0),
            "pubdate": int(data.get("pubdate") or 0),
            "stat": {
                "view": int(stat.get("view") or 0),
                "danmaku": int(stat.get("danmaku") or 0),
                "reply": int(stat.get("reply") or 0),
                "like": int(stat.get("like") or 0),
                "coin": int(stat.get("coin") or 0),
                "favorite": int(stat.get("favorite") or 0),
            },
            "pages": pages,
            "is_multi": len(pages) > 1,
            "qualities": heights,
        }

    def parse(self, text):
        try:
            kind, val = bili.parse_input(text)
            if kind == "short":
                val = self._bili.resolve_short(val)
                kind = "video"
            if kind == "invalid":
                return {"ok": False, "error": "无法识别该链接，请输入 BV/av 号、视频地址或搜索关键词"}
            if kind == "search":
                results = self._bili.search(val)
                return {"ok": True, "kind": "search", "keyword": val, "results": results}
            data = self._bili.view(**val)
            bvid = data.get("bvid") or ""
            heights = []
            try:
                heights = downloader.probe_formats(bvid, 1)
            except Exception:
                heights = []
            detail = self._build_detail(data, heights)
            item = {
                "bvid": bvid,
                "title": detail["title"],
                "uploader": detail["uploader"],
                "cover": detail["pic"],
                "duration": detail["duration"],
                "ts": int(time.time()),
            }
            history = config.add_history(item)
            return {"ok": True, "kind": "video", "detail": detail, "history": history}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    # ---------- 下载 ----------
    def start_download(self, payload):
        try:
            added = self._manager.add_download(payload or {})
            return {"ok": True, "added": added}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def task_action(self, tid, action):
        try:
            if action == "open_folder":
                t = self._manager.tasks.get(tid)
                if t and t.filepath and Path(t.filepath).is_file():
                    os.startfile(str(Path(t.filepath).parent))
                else:
                    os.startfile(str(config.download_dir()))
                return {"ok": True}
            if action == "open_file":
                t = self._manager.tasks.get(tid)
                if t and t.filepath and Path(t.filepath).is_file():
                    os.startfile(t.filepath)
                else:
                    return {"ok": False, "error": "文件不存在，可能已被移动或删除"}
                return {"ok": True}
            ok = self._manager.action(tid, action)
            return {"ok": bool(ok)}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def all_action(self, action):
        try:
            self._manager.all_action(action)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    # ---------- 设置 ----------
    def save_settings(self, patch):
        try:
            allowed = ("download_dir", "max_concurrent", "default_quality", "mp3_bitrate", "open_folder_after")
            p = {}
            for k, v in (patch or {}).items():
                if k in allowed:
                    p[k] = v
            if "max_concurrent" in p:
                try:
                    p["max_concurrent"] = max(1, min(8, int(p["max_concurrent"])))
                except Exception:
                    p.pop("max_concurrent")
            cfg = config.update(p)
            self._manager.max_concurrent = int(cfg.get("max_concurrent") or 2)
            self._manager._pump()
            return {"ok": True, "config": self._public_config(cfg)}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def pick_folder(self):
        try:
            res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
            if not res:
                return {"ok": False, "canceled": True}
            path = res[0] if isinstance(res, (list, tuple)) else res
            cfg = config.update({"download_dir": str(path)})
            return {"ok": True, "config": self._public_config(cfg)}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def pick_image(self):
        try:
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("图片 (*.jpg;*.jpeg;*.png;*.webp;*.bmp)", "所有文件 (*.*)"),
            )
            if not res:
                return {"ok": False, "canceled": True}
            src = Path(res[0] if isinstance(res, (list, tuple)) else res)
            ext = src.suffix.lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"):
                ext = ".jpg"
            dst = config.WEB_DIR / ("bg_custom_%d%s" % (int(time.time()), ext))
            for old in config.WEB_DIR.glob("bg_custom.*"):
                try:
                    old.unlink()
                except Exception:
                    pass
            shutil.copyfile(str(src), str(dst))
            cfg = config.update({"bg_image": dst.name})
            return {"ok": True, "bg_url": config.bg_url(), "config": self._public_config(cfg)}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def reset_bg(self):
        cfg = config.update({"bg_image": ""})
        return {"ok": True, "bg_url": config.bg_url(), "config": self._public_config(cfg)}

    # ---------- 账号 ----------
    def qr_generate(self):
        try:
            r = self._bili.qr_generate()
            return {"ok": True, "key": r["key"], "image": r["image"]}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def qr_poll(self, key):
        try:
            r = self._bili.qr_poll(key)
            if r.get("code") == 0 and r.get("cookies"):
                cookies = {k: v for k, v in r["cookies"].items() if k in bili.KEEP_COOKIES}
                config.update({"cookies": cookies})
                self._bili.clear_cookies()
                self._bili.apply_cookies(cookies)
                config.write_cookie_file()
                login = self._bili.nav()
                if login.get("logged_in"):
                    config.update({"user": {
                        "uname": login["uname"], "face": login["face"],
                        "mid": login["mid"], "vip": login["vip"],
                    }})
                return {"ok": True, "code": 0, "message": "登录成功", "login": login}
            return {"ok": True, "code": r.get("code"), "message": r.get("message") or ""}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def set_sessdata(self, value):
        value = (value or "").strip()
        if not value:
            return {"ok": False, "error": "请输入 SESSDATA"}
        old = dict(config.load().get("cookies") or {})
        cookies = dict(old)
        cookies["SESSDATA"] = value
        config.update({"cookies": cookies})
        self._bili.clear_cookies()
        self._bili.apply_cookies(cookies)
        config.write_cookie_file()
        login = self._bili.nav()
        if not login.get("logged_in"):
            config.update({"cookies": old})
            self._bili.clear_cookies()
            self._bili.apply_cookies(old)
            config.write_cookie_file()
            return {"ok": False, "error": "SESSDATA 无效或已过期"}
        config.update({"user": {
            "uname": login["uname"], "face": login["face"],
            "mid": login["mid"], "vip": login["vip"],
        }})
        return {"ok": True, "login": login}

    def logout(self):
        config.update({"cookies": {}, "user": {"uname": "", "face": "", "mid": "", "vip": False}})
        self._bili.clear_cookies()
        config.write_cookie_file()
        return {"ok": True}

    # ---------- 历史 ----------
    def clear_history(self):
        return {"ok": True, "history": config.clear_history()}

    def remove_history(self, bvid):
        return {"ok": True, "history": config.remove_history(bvid)}

    # ---------- 系统 ----------
    def open_url(self, url):
        try:
            host = urlparse(url or "").hostname or ""
            if not host.endswith("bilibili.com"):
                return {"ok": False}
            webbrowser.open(url)
            return {"ok": True}
        except Exception:
            return {"ok": False}

    def open_app_dir(self):
        try:
            os.startfile(str(config.APP_DIR))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": _err_text(e)}

    def minimize(self):
        try:
            self._window.minimize()
        except Exception:
            pass
        return True

    def toggle_maximize(self):
        try:
            if self._maximized:
                self._window.restore()
            else:
                self._window.maximize()
            self._maximized = not self._maximized
        except Exception:
            pass
        return self._maximized

    def close(self):
        try:
            self._window.destroy()
        except Exception:
            pass
        return True


def _fatal_box(text):
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, "BiliGrab - 启动失败", 0x10)
    except Exception:
        pass


def main():
    api = Api()
    window = webview.create_window(
        "BiliGrab",
        url=str(config.WEB_DIR / "index.html"),
        js_api=api,
        width=1060,
        height=700,
        min_size=(940, 640),
        frameless=True,
        easy_drag=False,
        background_color="#141414",
    )
    api._window = window
    webview.start(gui="edgechromium", debug=("--debug" in sys.argv))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        try:
            (config.APP_DIR / "error.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        _fatal_box("程序启动失败：\n\n" + err[-800:])
        raise
