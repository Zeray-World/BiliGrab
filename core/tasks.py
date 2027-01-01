# -*- coding: utf-8 -*-
"""下载任务模型与调度器。"""
import os
import threading
import time
import uuid
from pathlib import Path

from yt_dlp.utils import DownloadCancelled

from . import config, downloader


def _err_text(e):
    text = str(e) or e.__class__.__name__
    text = text.replace("ERROR: ", "").strip()
    return text[:300]


class Task:
    def __init__(self, kind, bvid="", page=1, cid=None, title="", part="", uploader="",
                 total_pages=1, quality="1080", bitrate="320", tid=None, created=None):
        self.id = tid or uuid.uuid4().hex[:10]
        self.kind = kind
        self.bvid = bvid
        self.page = int(page or 1)
        self.cid = cid
        self.title = title or bvid
        self.part = part or ""
        self.uploader = uploader or ""
        self.pic = ""
        self.total_pages = int(total_pages or 1)
        self.quality = str(quality or "1080")
        self.bitrate = str(bitrate or "320")
        self.created = created or time.time()

        self.status = "queued"       # queued / downloading / paused / done / error / canceled
        self.progress = 0.0
        self.speed = 0
        self.eta = None
        self.downloaded = 0
        self.total = 0
        self.filepath = ""
        self.error = ""
        self.phase = ""
        self.size = 0

        self.paused = False
        self.cancelled = False
        self._running = False
        self._resume_pending = False
        self._resume_hook = None  # 由 TaskManager 注入：运行中的暂停任务需等并发空位放行
        self._cond = threading.Condition()
        self._fractions = {}
        self._streams = 1
        self._last_emit = 0.0
        self._emit = None

    # ---------- 状态 ----------
    def set_emit(self, cb):
        self._emit = cb

    def to_dict(self):
        return {
            "id": self.id, "kind": self.kind, "bvid": self.bvid, "page": self.page, "cid": self.cid,
            "title": self.title, "part": self.part, "uploader": self.uploader,
            "total_pages": self.total_pages, "quality": self.quality, "bitrate": self.bitrate,
            "status": self.status, "progress": round(self.progress, 1), "speed": self.speed or 0,
            "eta": self.eta, "downloaded": self.downloaded or 0, "total": self.total or 0,
            "filepath": self.filepath, "error": self.error, "phase": self.phase,
            "size": self.size, "created": self.created,
        }

    def notify(self, force=False):
        if self._emit is None:
            return
        now = time.time()
        if not force and now - self._last_emit < 0.22:
            return
        self._last_emit = now
        self._emit({"type": "task", "task": self.to_dict()})

    def set_status(self, status):
        self.status = status
        self.notify(force=True)

    # ---------- 控制 ----------
    def pause(self):
        if self.status in ("queued", "downloading"):
            with self._cond:
                self.paused = True
                self._resume_pending = False
            self.status = "paused"
            self.speed = 0
            self.notify(force=True)

    def _unpause_now(self):
        with self._cond:
            self.paused = False
            self._resume_pending = False
            self._cond.notify_all()
        self.status = "downloading" if self._running else "queued"
        self.notify(force=True)

    def resume(self):
        if self.status != "paused":
            return
        # 运行中的线程不能直接自行放行：交由调度器按并发上限分配名额后再解除 gate
        if self._running and self._resume_hook is not None:
            self._resume_hook(self)
            return
        self._unpause_now()
        if self._resume_hook is not None:
            self._resume_hook(self)

    def cancel(self):
        with self._cond:
            self.cancelled = True
            self.paused = False
            self._resume_pending = False
            self._cond.notify_all()
        if not self._running and self.status in ("queued", "paused"):
            self.status = "canceled"
            self.notify(force=True)

    def reset_for_retry(self):
        with self._cond:
            self.cancelled = False
            self.paused = False
            self._resume_pending = False
            self._cond.notify_all()
        self.progress = 0.0
        self.speed = 0
        self.eta = None
        self.error = ""
        self.phase = ""
        self.downloaded = 0
        self.total = 0
        self._fractions = {}
        self.status = "queued"
        self.notify(force=True)

    # ---------- yt-dlp 钩子 ----------
    def gate(self):
        """暂停时阻塞当前下载线程；被取消时抛出异常终止下载。"""
        with self._cond:
            while self.paused and not self.cancelled:
                self._cond.wait(timeout=0.3)
            if self.cancelled:
                raise DownloadCancelled("用户取消")

    def check_cancel(self):
        if self.cancelled:
            raise DownloadCancelled("用户取消")

    def hook(self, d):
        self.gate()
        info = d.get("info_dict") or {}
        reqs = info.get("requested_formats") or []
        self._streams = max(1, len(reqs))
        status = d.get("status")
        key = os.path.basename(d.get("tmpfilename") or "") or str(info.get("format_id") or "stream")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            dl = d.get("downloaded_bytes") or 0
            frac = min(1.0, dl / total) if total else 0.0
            self._fractions[key] = frac
            self.progress = min(99.0, sum(self._fractions.values()) * 100.0 / self._streams)
            self.speed = d.get("speed") or 0
            self.eta = d.get("eta")
            self.downloaded = dl
            self.total = total
            self.phase = "下载中"
            self.notify()
        elif status == "finished":
            self._fractions[key] = 1.0
            self.progress = max(self.progress, min(99.0, sum(self._fractions.values()) * 100.0 / self._streams))
            self.speed = 0
            self.eta = None
            self.phase = "合并中"
            self.notify(force=True)

    def pp_hook(self, d):
        self.gate()
        if d.get("status") == "started":
            self.phase = "处理中"
            self.notify(force=True)


class TaskManager:
    def __init__(self, on_event, bili_client):
        self.on_event = on_event
        self.bili = bili_client
        self.lock = threading.RLock()
        self.tasks = {}
        self.order = []
        self.running = {}
        self.max_concurrent = max(1, int(config.load().get("max_concurrent") or 2))
        self._load_done()

    # ---------- 事件 ----------
    def _emit(self, payload):
        if payload.get("type") == "task":
            tid = payload["task"]["id"]
            with self.lock:
                if tid not in self.tasks:
                    return
        try:
            self.on_event(payload)
        except Exception:
            pass

    # ---------- 已完成任务持久化 ----------
    def _load_done(self):
        for d in config.get_done():
            try:
                t = Task(
                    kind=d.get("kind") or "video", bvid=d.get("bvid") or "", page=d.get("page") or 1,
                    cid=d.get("cid"), title=d.get("title") or "", part=d.get("part") or "",
                    uploader=d.get("uploader") or "", total_pages=d.get("total_pages") or 1,
                    quality=d.get("quality") or "", bitrate=d.get("bitrate") or "",
                    tid=d.get("id"), created=d.get("created"),
                )
            except Exception:
                continue
            t.status = "done"
            t.progress = 100.0
            t.filepath = d.get("filepath") or ""
            t.size = d.get("size") or 0
            t.total = t.size
            t.downloaded = t.size
            self.tasks[t.id] = t
            self.order.append(t.id)

    def _persist_done(self, task):
        item = task.to_dict()
        for k in ("speed", "eta", "phase", "error"):
            item.pop(k, None)
        with self.lock:
            items = [x for x in config.get_done() if x.get("id") != task.id]
            items.insert(0, item)
            config.save_done(items)

    # ---------- 创建 ----------
    def add(self, task):
        task.set_emit(self._emit)
        task._resume_hook = self._request_resume
        with self.lock:
            self.tasks[task.id] = task
            self.order.append(task.id)
        task.notify(force=True)
        self._pump()
        return task

    def add_download(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("下载参数必须是字典")
        bvid = payload.get("bvid") or ""
        title = payload.get("title") or bvid
        uploader = payload.get("uploader") or ""
        pic = payload.get("pic") or ""
        quality = str(payload.get("quality") or "1080")
        bitrate = str(payload.get("bitrate") or "320")
        pages = payload.get("pages") or []
        total_pages = int(payload.get("total_pages") or len(pages) or 1)
        want_video = bool(payload.get("want_video"))
        want_audio = bool(payload.get("want_audio"))
        want_danmaku = bool(payload.get("want_danmaku"))
        want_cover = bool(payload.get("want_cover"))
        if not bvid:
            raise ValueError("缺少视频 BV 号")
        if not (want_video or want_audio or want_danmaku or want_cover):
            raise ValueError("请至少勾选一种下载内容")
        if not pages:
            raise ValueError("请至少选择一个分P")
        added = 0
        for pg in pages:
            if not isinstance(pg, dict):
                raise ValueError("分P参数格式错误")
            try:
                page_num = int(pg.get("page") or 1)
            except (TypeError, ValueError):
                raise ValueError("分P页码必须是整数")
            common = dict(
                bvid=bvid, page=page_num, cid=pg.get("cid"), title=title,
                part=pg.get("part") or "", uploader=uploader, total_pages=total_pages,
            )
            if want_video:
                self.add(Task(kind="video", quality=quality, **common))
                added += 1
            if want_audio:
                self.add(Task(kind="audio", bitrate=bitrate, **common))
                added += 1
            if want_danmaku:
                self.add(Task(kind="danmaku", **common))
                added += 1
        if want_cover:
            t = Task(
                kind="cover", bvid=bvid, page=1, cid=None, title=title, part="",
                uploader=uploader, total_pages=total_pages,
            )
            t.pic = pic
            self.add(t)
            added += 1
        return added

    # ---------- 调度 ----------
    def _request_resume(self, task):
        """处理继续请求：运行中的线程先登记等待名额，未运行的排队任务直接回到 queued。"""
        with self.lock:
            if task.cancelled or task.status != "paused":
                return
            if task._running and task.id in self.running:
                task._resume_pending = True
            else:
                task._unpause_now()
        self._pump()

    def _pump(self):
        with self.lock:
            active = sum(1 for t in self.running.values()
                         if not t.paused and not t.cancelled)
            # 优先把并发空位分给已在运行、正等待恢复的原任务；名额不够前保持 paused=True
            for tid in list(self.order):
                if active >= self.max_concurrent:
                    break
                t = self.running.get(tid)
                if (t is not None and t.paused and t._resume_pending
                        and not t.cancelled):
                    t._unpause_now()
                    active += 1
            for tid in list(self.order):
                if active >= self.max_concurrent:
                    break
                t = self.tasks.get(tid)
                if not t or t.status != "queued" or tid in self.running:
                    continue
                self.running[tid] = t
                t._running = True
                active += 1
                threading.Thread(target=self._worker, args=(t,), daemon=True).start()

    def _worker(self, task):
        try:
            task.set_status("paused" if task.paused else "downloading")
            if task.kind == "video":
                downloader.run_video(task)
            elif task.kind == "audio":
                downloader.run_audio(task)
            elif task.kind == "danmaku":
                downloader.run_danmaku(task, self.bili)
            elif task.kind == "cover":
                downloader.run_cover(task)
            if task.cancelled:
                raise DownloadCancelled("用户取消")
            # 下载函数返回后若恰逢暂停，也必须停在 paused，绝不带着 paused=True 进入 done
            task.gate()
            task.progress = 100.0
            task.speed = 0
            task.eta = None
            task.phase = ""
            try:
                if task.filepath and Path(task.filepath).is_file():
                    task.size = Path(task.filepath).stat().st_size
                    task.total = task.size
                    task.downloaded = task.size
            except Exception:
                pass
            task.set_status("done")
            self._persist_done(task)
            if config.load().get("open_folder_after") and task.kind == "video" and task.filepath:
                try:
                    os.startfile(str(Path(task.filepath).parent))
                except Exception:
                    pass
        except DownloadCancelled:
            task.speed = 0
            task.eta = None
            task.phase = ""
            task.set_status("canceled")
        except Exception as e:
            task.speed = 0
            task.eta = None
            task.phase = ""
            if task.cancelled:
                task.set_status("canceled")
            else:
                task.error = _err_text(e)
                task.set_status("error")
        finally:
            task._running = False
            with self.lock:
                self.running.pop(task.id, None)
            self._pump()

    # ---------- 操作 ----------
    def snapshot(self):
        with self.lock:
            return [self.tasks[i].to_dict() for i in self.order if i in self.tasks]

    def action(self, tid, action):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return False
            if action == "pause":
                t.pause()
                self._pump()
            elif action == "resume":
                t.resume()
                self._pump()
            elif action == "cancel":
                t.cancel()
            elif action == "retry":
                if t.status in ("error", "canceled"):
                    t.reset_for_retry()
                    self._pump()
            elif action == "remove":
                return self.remove(tid)
            return True

    def remove(self, tid):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return False
            was_done = t.status == "done"
            if t._running or t.status in ("queued", "downloading", "paused"):
                t.cancel()
            self.tasks.pop(tid, None)
            try:
                self.order.remove(tid)
            except ValueError:
                pass
        if was_done:
            with self.lock:
                config.save_done([x for x in config.get_done() if x.get("id") != tid])
        self._emit({"type": "task_removed", "id": tid})
        self._pump()
        return True

    def all_action(self, action):
        with self.lock:
            ids = list(self.order)
        if action == "start_all":
            for tid in ids:
                t = self.tasks.get(tid)
                if t and t.status == "paused":
                    t.resume()
            self._pump()
        elif action == "pause_all":
            for tid in ids:
                t = self.tasks.get(tid)
                if t and t.status in ("queued", "downloading"):
                    t.pause()
            self._pump()
        elif action == "clear_done":
            for tid in ids:
                t = self.tasks.get(tid)
                if t and t.status == "done":
                    self.remove(tid)
        elif action == "clear_active":
            for tid in ids:
                t = self.tasks.get(tid)
                if t and t.status != "done":
                    self.remove(tid)
        return True
