# -*- coding: utf-8 -*-
"""B站公开接口封装：视频详情、搜索、弹幕、扫码登录。"""
import base64
import html
import io
import re
import threading

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")
AV_RE = re.compile(r"(?<![0-9A-Za-z])av(\d{4,})", re.I)
SHORT_RE = re.compile(r"https?://b23\.tv/[0-9A-Za-z]+")

KEEP_COOKIES = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid", "buvid3")


def https_url(url):
    url = (url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[7:]
    return url


def parse_input(text):
    """把用户输入归类为 video(bvid/aid) / search / invalid。"""
    t = (text or "").strip()
    if not t:
        return "invalid", None
    m = BV_RE.search(t)
    if m:
        return "video", {"bvid": m.group(0)}
    m = AV_RE.search(t)
    if m:
        return "video", {"aid": int(m.group(1))}
    if SHORT_RE.search(t):
        return "short", SHORT_RE.search(t).group(0)
    if re.match(r"^https?://", t):
        return "invalid", None
    return "search", t


class Bili:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Referer": "https://www.bilibili.com/",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.bilibili.com",
        })
        self._warmed = False
        self._login_s = None
        self._lock = threading.Lock()

    # ---------- 基础 ----------
    def apply_cookies(self, cookies):
        for k, v in (cookies or {}).items():
            if k and v:
                self.s.cookies.set(str(k), str(v), domain=".bilibili.com")

    def clear_cookies(self):
        self.s.cookies.clear()

    def _warm(self):
        if self._warmed:
            return
        try:
            self.s.get("https://www.bilibili.com/", timeout=15)
        except Exception:
            pass
        self._warmed = True

    def _get_json(self, url, params=None, timeout=15):
        with self._lock:
            self._warm()
            r = self.s.get(url, params=params, timeout=timeout)
            if r.status_code == 412:
                # 风控：重新访问主页刷新 buvid Cookie 再试一次
                self._warmed = False
                self._warm()
                r = self.s.get(url, params=params, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def resolve_short(self, url):
        with self._lock:
            r = self.s.get(url, timeout=15, allow_redirects=True)
        m = BV_RE.search(r.url or "")
        if m:
            return {"bvid": m.group(0)}
        m = AV_RE.search(r.url or "")
        if m:
            return {"aid": int(m.group(1))}
        raise RuntimeError("短链接解析失败")

    # ---------- 业务 ----------
    def view(self, bvid=None, aid=None):
        params = {"bvid": bvid} if bvid else {"aid": aid}
        j = self._get_json("https://api.bilibili.com/x/web-interface/view", params)
        if j.get("code") != 0 or not j.get("data"):
            raise RuntimeError(j.get("message") or "获取视频信息失败")
        return j["data"]

    def search(self, keyword, page=1):
        j = self._get_json(
            "https://api.bilibili.com/x/web-interface/search/type",
            {"search_type": "video", "keyword": keyword, "page": page},
            timeout=20,
        )
        if j.get("code") != 0:
            raise RuntimeError(j.get("message") or "搜索失败")
        items = (j.get("data") or {}).get("result") or []
        out = []
        for it in items:
            title = html.unescape(re.sub(r"<[^>]+>", "", it.get("title") or ""))
            out.append({
                "bvid": it.get("bvid") or "",
                "title": title.strip(),
                "author": it.get("author") or "",
                "pic": https_url(it.get("pic") or ""),
                "duration": it.get("duration") or "",
                "play": it.get("play") or 0,
                "danmaku": it.get("video_review") or 0,
                "pubdate": it.get("pubdate") or 0,
            })
        return out

    def danmaku(self, cid):
        with self._lock:
            self._warm()
            r = self.s.get("https://comment.bilibili.com/%s.xml" % cid, timeout=25)
        r.raise_for_status()
        return r.content

    def nav(self):
        try:
            j = self._get_json("https://api.bilibili.com/x/web-interface/nav")
        except Exception:
            return {"logged_in": False, "uname": "", "face": "", "mid": "", "vip": False}
        d = j.get("data") or {}
        if j.get("code") == 0 and d.get("isLogin"):
            return {
                "logged_in": True,
                "uname": d.get("uname") or "",
                "face": https_url(d.get("face") or ""),
                "mid": str(d.get("mid") or ""),
                "vip": (d.get("vipStatus") or 0) == 1,
            }
        return {"logged_in": False, "uname": "", "face": "", "mid": "", "vip": False}

    # ---------- 扫码登录 ----------
    def qr_generate(self):
        self._login_s = requests.Session()
        self._login_s.headers.update({"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
        r = self._login_s.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate", timeout=20
        )
        j = r.json()
        if j.get("code") != 0 or not j.get("data"):
            raise RuntimeError(j.get("message") or "获取二维码失败")
        data = j["data"]
        return {"key": data["qrcode_key"], "url": data["url"], "image": _qr_png(data["url"])}

    def qr_poll(self, key):
        s = self._login_s or self.s
        r = s.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": key, "source": "main-fe-header"},
            timeout=20,
        )
        j = r.json()
        d = j.get("data") or {}
        code = d.get("code")
        cookies = None
        if code == 0:
            all_cookies = s.cookies.get_dict()
            for c in r.cookies:
                all_cookies[c.name] = c.value
            cookies = {k: v for k, v in all_cookies.items() if k in KEEP_COOKIES and v}
        return {"code": code, "message": d.get("message") or j.get("message") or "", "cookies": cookies}


def _qr_png(text):
    import qrcode

    qr = qrcode.QRCode(box_size=6, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
