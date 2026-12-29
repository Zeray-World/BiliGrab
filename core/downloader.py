# -*- coding: utf-8 -*-
"""yt-dlp 下载封装：视频 / MP3 / 弹幕 XML / 封面。"""
import hashlib
import re
import shutil
from pathlib import Path

import requests
import yt_dlp
from yt_dlp.utils import DownloadCancelled

from . import config

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def ffmpeg_dir():
    exe = shutil.which("ffmpeg")
    if exe:
        return str(Path(exe).parent)
    local = config.APP_DIR / "bin"
    if (local / "ffmpeg.exe").is_file() or (local / "ffmpeg").is_file():
        return str(local)
    return None


def sanitize(name):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", str(name)).strip(" .")
    return name[:80] or "未命名"


class _Logger:
    def __init__(self):
        self.errors = []

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        self.errors.append(str(msg))


def base_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "windowsfilenames": True,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 20,
        "logger": _Logger(),
    }
    ff = ffmpeg_dir()
    if ff:
        opts["ffmpeg_location"] = ff
    ck = config.write_cookie_file()
    if ck:
        opts["cookiefile"] = str(ck)
    return opts


def _page_url(bvid, page, total_pages):
    url = "https://www.bilibili.com/video/%s" % bvid
    if total_pages and total_pages > 1 and page and page > 1:
        url += "?p=%d" % page
    return url


def _suffix(task):
    return " - P%d" % task.page if task.total_pages > 1 else ""


def _asset_tag(task, *extra):
    """按完整视频/分P/标题等身份计算短指纹，避免 sanitize 截断后不同任务撞名。"""
    parts = [getattr(task, "bvid", ""), getattr(task, "id", ""), getattr(task, "title", "")]
    parts.extend(extra)
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def _final_path(ydl, info):
    try:
        rd = info.get("requested_downloads") or []
        if rd and rd[0].get("filepath"):
            return str(rd[0]["filepath"])
    except Exception:
        pass
    try:
        return str(ydl.prepare_filename(info))
    except Exception:
        return ""


def probe_formats(bvid, page=1):
    """返回该视频可用的清晰度高度列表（降序）。"""
    opts = base_opts()
    opts["skip_download"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(_page_url(bvid, page, 2 if page > 1 else 1), download=False)
    if info.get("_type") == "playlist":
        entries = list(info.get("entries") or [])
        info = entries[0] if entries else {}
    heights = set()
    for f in info.get("formats") or []:
        h = f.get("height")
        vc = f.get("vcodec")
        if h and vc and vc != "none":
            heights.add(int(h))
    return sorted(heights, reverse=True)


def run_video(task):
    d = config.download_dir()
    # 多P时 yt-dlp 的条目标题本身已带 "p02 分P名"，无需再拼后缀
    tmpl = "%(title)s.%(ext)s"
    q = str(task.quality or "best")
    if q in ("best", "0", ""):
        fmt = "bv*[vcodec^=avc1]+ba/bv*+ba/b"
    else:
        fmt = (
            "bv*[height<=%s][vcodec^=avc1]+ba/bv*[height<=%s]+ba/b[height<=%s]"
            % (q, q, q)
        )
    opts = base_opts()
    opts.update({
        "format": fmt,
        "merge_output_format": "mp4",
        "overwrites": True,
        "outtmpl": {"default": str(d / tmpl)},
        "progress_hooks": [task.hook],
        "postprocessor_hooks": [task.pp_hook],
    })
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(_page_url(task.bvid, task.page, task.total_pages), download=True)
        task.filepath = _final_path(ydl, info)
    if task.cancelled:
        raise DownloadCancelled("用户取消")


def run_audio(task):
    d = config.download_dir()
    tmpl = "%(title)s.%(ext)s"
    opts = base_opts()
    opts.update({
        "format": "ba/b",
        "overwrites": True,
        "outtmpl": {"default": str(d / tmpl)},
        "progress_hooks": [task.hook],
        "postprocessor_hooks": [task.pp_hook],
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": str(task.bitrate or "320"),
        }],
    })
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(_page_url(task.bvid, task.page, task.total_pages), download=True)
        path = _final_path(ydl, info)
        if path and not path.lower().endswith(".mp3"):
            path = str(Path(path).with_suffix(".mp3"))
        task.filepath = path
    if task.cancelled:
        raise DownloadCancelled("用户取消")


def run_danmaku(task, bili_client):
    data = bili_client.danmaku(task.cid)
    # 请求等待期间若被暂停，必须在此阻塞，恢复后才允许写盘；取消则由 gate 抛出
    task.gate()
    d = config.download_dir()
    name = "%s - %s%s_%s.xml" % (
        sanitize(task.title), getattr(task, "bvid", ""), _suffix(task),
        _asset_tag(task, getattr(task, "page", 1), getattr(task, "cid", "")),
    )
    path = d / name
    task.progress = 50.0
    task.notify(force=True)
    task.gate()
    path.write_bytes(data)
    task.total = len(data)
    task.downloaded = len(data)
    task.filepath = str(path)


def run_cover(task):
    d = config.download_dir()
    name = "%s - %s - 封面_%s.jpg" % (
        sanitize(task.title), getattr(task, "bvid", ""), _asset_tag(task, getattr(task, "pic", "")),
    )
    path = d / name
    r = requests.get(
        task.pic,
        headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"},
        timeout=30,
        stream=True,
    )
    r.raise_for_status()
    total = int(r.headers.get("content-length") or 0)
    got = 0
    task.total = total
    task.gate()
    with open(path, "wb") as f:
        for chunk in r.iter_content(64 * 1024):
            task.gate()
            if not chunk:
                continue
            f.write(chunk)
            got += len(chunk)
            task.downloaded = got
            if total:
                task.progress = min(99.0, got * 100.0 / total)
            task.notify()
    task.gate()
    task.filepath = str(path)
