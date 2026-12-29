# -*- coding: utf-8 -*-
"""一键修复并自检：09 弹幕/封面撞名覆盖、44 暂停仍写盘完成、45 恢复暂停突破并发上限。

放在项目根目录运行：python -B 一键修复.py
旧代码幂等补齐修复后自检；已修代码跳过修改直接自检。测试使用临时目录，不改仓库配置/完成记录。
"""
import ast
import gc
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
DL_FILE = ROOT / "core" / "downloader.py"
TASKS_FILE = ROOT / "core" / "tasks.py"
sys.path.insert(0, str(ROOT))

RUN_DANMAKU = r'''def run_danmaku(task, bili_client):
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
'''

RUN_COVER = r'''def run_cover(task):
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
'''

TASK_RESUME_METHODS = r'''    def pause(self):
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
'''

PUMP_BLOCK = r'''    def _request_resume(self, task):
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
'''

ACTION_METHOD = r'''    def action(self, tid, action):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return False
            if action == "pause":
                t.pause()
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
'''


def _one(text, old, new, label):
    if text.count(old) != 1:
        raise RuntimeError(f"{label} 锚点数量异常：{text.count(old)}")
    return text.replace(old, new, 1)


def _replace_method(src, cls_name, method_name, repl):
    tree = ast.parse(src)
    cls_nodes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name]
    methods = [n for n in cls_nodes[0].body if isinstance(n, ast.FunctionDef) and n.name == method_name] if len(cls_nodes) == 1 else []
    if len(methods) != 1:
        raise RuntimeError(f"{cls_name}.{method_name} 定位失败")
    n = methods[0]
    lines = src.splitlines(keepends=True)
    return "".join(lines[:n.lineno - 1]) + repl.rstrip("\n") + "\n\n" + "".join(lines[n.end_lineno:])


def _replace_func(src, name, repl):
    tree = ast.parse(src)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(nodes) != 1:
        raise RuntimeError(f"{name} 函数定位失败")
    n = nodes[0]
    lines = src.splitlines(keepends=True)
    return "".join(lines[:n.lineno - 1]) + repl.rstrip("\n") + "\n\n\n" + "".join(lines[n.end_lineno:])


def apply_fixes():
    dl = DL_FILE.read_text(encoding="utf-8")
    tsrc = TASKS_FILE.read_text(encoding="utf-8")
    changed = []

    if "import hashlib\n" not in dl:
        dl = _one(dl, "import re\n", "import hashlib\nimport re\n", "hashlib 导入")
        changed.append("downloader 导入")
    if "def _asset_tag(" not in dl:
        anchor = 'def _suffix(task):\n    return " - P%d" % task.page if task.total_pages > 1 else ""\n'
        helper = anchor + '\n\ndef _asset_tag(task, *extra):\n    """按完整视频/分P/标题等身份计算短指纹，避免 sanitize 截断后不同任务撞名。"""\n    parts = [getattr(task, "bvid", ""), getattr(task, "id", ""), getattr(task, "title", "")]\n    parts.extend(extra)\n    raw = "|".join(str(p or "") for p in parts)\n    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]\n'
        dl = _one(dl, anchor, helper, "_asset_tag 辅助函数")
        changed.append("文件名短指纹")
    if "_asset_tag(task, getattr" not in dl:
        dl = _replace_func(dl, "run_danmaku", RUN_DANMAKU)
        dl = _replace_func(dl, "run_cover", RUN_COVER)
        changed.append("弹幕/封面唯一命名与 gate 暂停")

    if "self._resume_pending = False\n        self._resume_hook" not in tsrc:
        tsrc = _one(
            tsrc,
            "        self._running = False\n        self._cond = threading.Condition()\n",
            "        self._running = False\n        self._resume_pending = False\n        self._resume_hook = None  # 由 TaskManager 注入：运行中的暂停任务需等并发空位放行\n        self._cond = threading.Condition()\n",
            "Task 调度字段",
        )
        # 一次替换 pause 到 resume 区间，避免旧 resume 后定义覆盖新实现
        tree = ast.parse(tsrc)
        cls_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Task")
        span_methods = [n for n in cls_node.body if isinstance(n, ast.FunctionDef) and n.name in ("pause", "resume")]
        if sorted(n.name for n in span_methods) != ["pause", "resume"]:
            raise RuntimeError("pause/resume 方法定位异常")
        start_line = min(n.lineno for n in span_methods) - 1
        end_line = max(n.end_lineno for n in span_methods)
        lines = tsrc.splitlines(keepends=True)
        tsrc = "".join(lines[:start_line]) + TASK_RESUME_METHODS.rstrip("\n") + "\n\n" + "".join(lines[end_line:])
        old_reset = "            self.cancelled = False\n            self.paused = False\n            self._cond.notify_all()\n        self.progress = 0.0"
        new_reset = "            self.cancelled = False\n            self.paused = False\n            self._resume_pending = False\n            self._cond.notify_all()\n        self.progress = 0.0"
        tsrc = _one(tsrc, old_reset, new_reset, "reset_for_retry 字段重置")
        # cancel 同时清理 _resume_pending
        tsrc = _one(
            tsrc,
            "            self.cancelled = True\n            self.paused = False\n            self._cond.notify_all()\n",
            "            self.cancelled = True\n            self.paused = False\n            self._resume_pending = False\n            self._cond.notify_all()\n",
            "cancel 唤醒字段",
        )
        tsrc = _one(
            tsrc,
            "        task.set_emit(self._emit)\n",
            "        task.set_emit(self._emit)\n        task._resume_hook = self._request_resume\n",
            "add 注入恢复钩子",
        )
        tsrc = _replace_method(tsrc, "TaskManager", "_pump", PUMP_BLOCK)
        tsrc = _one(
            tsrc,
            '            if task.cancelled:\n                raise DownloadCancelled("用户取消")\n            task.progress = 100.0\n',
            '            if task.cancelled:\n                raise DownloadCancelled("用户取消")\n            # 下载函数返回后若恰逢暂停，也必须停在 paused，绝不带着 paused=True 进入 done\n            task.gate()\n            task.progress = 100.0\n',
            "_worker 完成前 gate",
        )
        tsrc = _replace_method(tsrc, "TaskManager", "action", ACTION_METHOD)
        tsrc = _one(
            tsrc,
            '                if t and t.status in ("queued", "downloading"):\n                    t.pause()\n        elif action == "clear_done":',
            '                if t and t.status in ("queued", "downloading"):\n                    t.pause()\n            self._pump()\n        elif action == "clear_done":',
            "pause_all 调度刷新",
        )
        changed.append("Task/TaskManager 暂停与并发调度")

    ast.parse(dl)
    ast.parse(tsrc)
    if changed:
        DL_FILE.write_text(dl, encoding="utf-8")
        TASKS_FILE.write_text(tsrc, encoding="utf-8")
        print("[一键修复] 已应用：" + "、".join(changed))
    else:
        print("[一键修复] 三条修复均已存在，跳过修改")


def _wait_for(pred, timeout=3.0, desc="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    raise AssertionError(f"等待超时：{desc}")


class _FakeResp:
    def __init__(self, chunks, content_length=None):
        self._chunks = list(chunks)
        self.headers = {"content-length": str(content_length or sum(len(c) for c in self._chunks))}
    def raise_for_status(self):
        pass
    def iter_content(self, _size):
        return iter(self._chunks)


def run_checks():
    from core import tasks as tm
    from core import downloader as dl

    old_dl_dir = dl.config.download_dir
    old_req_get = dl.requests.get
    old_run_video = tm.downloader.run_video
    old_get_done = tm.config.get_done
    old_save_done = tm.config.save_done
    old_cfg_load = tm.config.load

    tmp = tempfile.mkdtemp(prefix="biligrab_fix_check_")
    try:
        d = Path(tmp)
        dl.config.download_dir = lambda: d
        tm.config.get_done = lambda: []
        tm.config.save_done = lambda _items: None
        tm.config.load = lambda: {"max_concurrent": 1, "open_folder_after": False}

        # ── 09：同名不同 BV、长标题前 80 字相同、封面不同视频均生成独立文件 ──
        t1 = tm.Task(kind="danmaku", bvid="BV_one_1", page=1, cid=11, title="one")
        t2 = tm.Task(kind="danmaku", bvid="BV_two_2", page=1, cid=22, title="one")
        dl.run_danmaku(t1, type("C", (), {"danmaku": lambda self, cid: b"0"})())
        dl.run_danmaku(t2, type("C", (), {"danmaku": lambda self, cid: b"1"})())
        assert t1.filepath != t2.filepath
        assert Path(t1.filepath).read_bytes() == b"0" and Path(t2.filepath).read_bytes() == b"1"

        long1 = "甲" * 80 + "AAAA"
        long2 = "甲" * 80 + "BBBB"
        l1 = tm.Task(kind="danmaku", bvid="BV_long_1", page=1, cid=1, title=long1)
        l2 = tm.Task(kind="danmaku", bvid="BV_long_2", page=1, cid=2, title=long2)
        dl.run_danmaku(l1, type("C", (), {"danmaku": lambda self, cid: b"first"})())
        dl.run_danmaku(l2, type("C", (), {"danmaku": lambda self, cid: b"second"})())
        assert l1.filepath != l2.filepath and Path(l1.filepath).read_bytes() == b"first"

        c1 = tm.Task(kind="cover", bvid="BV_cov_1", title="T")
        c1.pic = "https://img/1.jpg"
        c2 = tm.Task(kind="cover", bvid="BV_cov_2", title="T")
        c2.pic = "https://img/2.jpg"
        dl.requests.get = lambda url, **kw: _FakeResp([b"one0" if "1.jpg" in url else b"one1"])
        dl.run_cover(c1)
        dl.run_cover(c2)
        assert c1.filepath != c2.filepath
        assert Path(c1.filepath).read_bytes() == b"one0" and Path(c2.filepath).read_bytes() == b"one1"

        # ── 44a：弹幕请求返回前暂停 -> 不写盘、不变 done；恢复后正常写盘完成 ──
        mgr1 = tm.TaskManager(on_event=lambda _p: None, bili_client=None)
        mgr1.max_concurrent = 2
        req_started = threading.Event()
        allow_return = threading.Event()
        dm_bytes = b"paused-dm-data"

        class SlowBili:
            def danmaku(self, cid):
                req_started.set()
                allow_return.wait(3)
                return dm_bytes

        mgr1.bili = SlowBili()
        dm_task = tm.Task(kind="danmaku", bvid="BV_pause_dm", cid=99, title="pause_dm")
        mgr1.add(dm_task)
        assert req_started.wait(2), "弹幕请求未开始"
        mgr1.action(dm_task.id, "pause")
        allow_return.set()
        time.sleep(0.2)
        assert dm_task.paused is True and dm_task.status == "paused", f"状态错误：{dm_task.status}"
        assert not list(d.glob("*pause_dm*.xml")), "暂停期间弹幕仍写入了文件"
        mgr1.action(dm_task.id, "resume")
        _wait_for(lambda: dm_task.status == "done", desc="恢复后弹幕完成")
        assert not dm_task.paused and Path(dm_task.filepath).read_bytes() == dm_bytes

        # ── 44b：封面第 1 段与第 2 段之间暂停 -> 第 2 段不写入且不变 done ──
        second_requested = threading.Event()
        allow_second = threading.Event()

        class TwoChunkIter:
            def __init__(self):
                self.i = 0
            def __iter__(self):
                return self
            def __next__(self):
                self.i += 1
                if self.i == 1:
                    return b"CHUNK_1"
                if self.i == 2:
                    second_requested.set()
                    allow_second.wait(3)
                    return b"CHUNK_2"
                raise StopIteration

        class SlowResp(_FakeResp):
            def iter_content(self, _size):
                return TwoChunkIter()

        dl.requests.get = lambda url, **kw: SlowResp([])
        mgr2 = tm.TaskManager(on_event=lambda _p: None, bili_client=None)
        cov_task = tm.Task(kind="cover", bvid="BV_pause_cov", title="pause_cov")
        cov_task.pic = "https://img/pause.jpg"
        mgr2.add(cov_task)
        assert second_requested.wait(2), "封面第 1 段未写入"
        mgr2.action(cov_task.id, "pause")
        allow_second.set()
        time.sleep(0.2)
        assert cov_task.paused is True and cov_task.status == "paused"
        assert cov_task.downloaded == len(b"CHUNK_1"), f"暂停期间封面第 2 段已写入：{cov_task.downloaded}"
        mgr2.action(cov_task.id, "resume")
        _wait_for(lambda: cov_task.status == "done", desc="恢复后封面完成")
        assert Path(cov_task.filepath).read_bytes() == b"CHUNK_1CHUNK_2"

        # ── 45：max_concurrent=1，暂停 A、添加启动 B、恢复 A -> 不得同时活跃 ──
        pass_counts = {}
        finish_ev = {}
        finish_lock = threading.Lock()
        pass_lock = threading.Lock()
        state = {"active": 0, "max_active": 0}
        ev_lock = threading.Lock()

        def get_ev(tid):
            with ev_lock:
                if tid not in finish_ev:
                    finish_ev[tid] = threading.Event()
                return finish_ev[tid]

        def fake_video(task):
            ev = get_ev(task.id)
            while not ev.is_set():
                task.gate()   # 暂停时在此阻塞；只有 gate 放行后才算正在活跃执行
                with pass_lock:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                    pass_counts[task.id] = pass_counts.get(task.id, 0) + 1
                time.sleep(0.01)
                with pass_lock:
                    state["active"] -= 1

        tm.downloader.run_video = fake_video
        mgr3 = tm.TaskManager(on_event=lambda _p: None, bili_client=None)
        mgr3.max_concurrent = 1
        ta = tm.Task(kind="video", bvid="BV_A", title="A")
        tb = tm.Task(kind="video", bvid="BV_B", title="B")
        try:
            mgr3.add(ta)
            _wait_for(lambda: pass_counts.get(ta.id, 0) >= 3, desc="A 开始运行")
            mgr3.action(ta.id, "pause")
            a_after_pause = pass_counts.get(ta.id, 0)
            time.sleep(0.08)
            assert pass_counts.get(ta.id, 0) == a_after_pause, "A 暂停后仍通过 gate"

            mgr3.add(tb)
            _wait_for(lambda: pass_counts.get(tb.id, 0) >= 3, desc="B 在 A 暂停时启动")
            a_before_resume = pass_counts.get(ta.id, 0)
            mgr3.action(ta.id, "resume")
            time.sleep(0.15)
            # 在 B 完成前，A 不得擅自解除 paused 抢并发；并发上限仍为 1
            assert ta.paused is True and ta.status == "paused"
            assert pass_counts.get(ta.id, 0) == a_before_resume, "恢复 A 导致并发突破 1"
            assert state["max_active"] == 1, f"同时活跃下载线程超过 1：{state['max_active']}"

            get_ev(tb.id).set()
            _wait_for(lambda: tb.status == "done", desc="B 完成释放名额")
            a_count_at_slot_free = pass_counts.get(ta.id, 0)
            _wait_for(lambda: pass_counts.get(ta.id, 0) > a_count_at_slot_free, desc="空位释放后 A 恢复通过 gate")
            get_ev(ta.id).set()
            _wait_for(lambda: ta.status == "done", desc="A 完成")
            assert state["max_active"] == 1
        finally:
            get_ev(ta.id).set()
            get_ev(tb.id).set()
            for t in (ta, tb):
                t.cancel()
            time.sleep(0.15)

    finally:
        dl.config.download_dir = old_dl_dir
        dl.requests.get = old_req_get
        tm.downloader.run_video = old_run_video
        tm.config.get_done = old_get_done
        tm.config.save_done = old_save_done
        tm.config.load = old_cfg_load
        gc.collect()
        for _ in range(30):
            try:
                shutil.rmtree(tmp)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                time.sleep(0.1)
        if os.path.exists(tmp):
            raise RuntimeError(f"临时目录清理失败：{tmp}")

    print("[自检通过] 09 文件命名互不覆盖、44 弹幕/封面暂停不写盘不变done、45 恢复暂停严格遵守并发1全部通过")


if __name__ == "__main__":
    apply_fixes()
    run_checks()
