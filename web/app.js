/* BiliGrab —— 前端逻辑 */
(function () {
  'use strict';

  const $ = (s, root) => (root || document).querySelector(s);
  const $$ = (s, root) => Array.from((root || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  const S = {
    api: null,
    version: '',
    cfg: {},
    login: { logged_in: false, uname: '', face: '', mid: '', vip: false },
    history: [],
    tasks: {},
    order: [],
    prevStatus: {},
    page: 'home',
    dlTab: 'active',
    detail: null,
    search: null,
    selPages: new Set(),
    opts: { video: true, audio: false, danmaku: false, cover: false, quality: '1080', bitrate: '320' },
    loading: false,
    bg: '',
    appDir: '',
    qr: { key: null, pollTimer: null, active: false },
  };

  /* ---------- 工具 ---------- */
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  }
  function fmtSpeed(n) { return n ? fmtBytes(n) + '/s' : ''; }
  function fmtEta(s) {
    if (s == null || isNaN(s)) return '';
    s = Math.max(0, Math.round(s));
    const m = Math.floor(s / 60), sec = s % 60;
    return m > 0 ? m + '分' + String(sec).padStart(2, '0') + '秒' : sec + '秒';
  }
  function fmtCount(n) {
    n = Number(n) || 0;
    if (n >= 100000000) return (n / 100000000).toFixed(1) + '亿';
    if (n >= 10000) return (n / 10000).toFixed(1) + '万';
    return String(n);
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const mm = String(m).padStart(2, '0'), ss = String(s).padStart(2, '0');
    return h > 0 ? h + ':' + mm + ':' + ss : m + ':' + ss;
  }
  function fmtDate(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  const KIND_LABEL = { video: '视频', audio: 'MP3', danmaku: '弹幕', cover: '封面' };

  function statusText(t) {
    switch (t.status) {
      case 'queued': return '排队中';
      case 'downloading': return t.phase || '下载中';
      case 'paused': return '已暂停';
      case 'done': return '已完成';
      case 'error': return '下载失败';
      case 'canceled': return '已取消';
      default: return t.status || '';
    }
  }
  function taskName(t) {
    return t.total_pages > 1 ? (t.title + ' - P' + t.page + '. ' + (t.part || '')) : t.title;
  }

  function toast(text, level) {
    const el = document.createElement('div');
    el.className = 'toast' + (level === 'error' ? ' error' : '');
    el.textContent = text;
    $('#toasts').appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transition = 'opacity .3s';
      setTimeout(() => el.remove(), 320);
    }, 2600);
  }

  function setLoading(on, text) {
    S.loading = on;
    $('#loading').classList.toggle('hidden', !on);
    if (text) $('#loading-text').textContent = text;
  }

  function applyBg() {
    $('#bg').style.backgroundImage = S.bg ? 'url("' + S.bg + '")' : '';
  }


  /* ---------- 后端事件 ---------- */
  window.__emit = function (msg) {
    if (!msg) return;
    if (msg.type === 'task') onTaskEvent(msg.task);
    else if (msg.type === 'task_removed') {
      delete S.tasks[msg.id];
      delete S.prevStatus[msg.id];
      S.order = S.order.filter((x) => x !== msg.id);
      updateNavBadge();
      updateDisc();
      if (S.page === 'download') renderDownloads();
    }
  };

  function onTaskEvent(t) {
    if (!t || !t.id) return;
    const prev = S.prevStatus[t.id];
    if (!S.tasks[t.id]) S.order.push(t.id);
    S.tasks[t.id] = t;
    S.prevStatus[t.id] = t.status;
    updateNavBadge();
    updateDisc();
    if (S.page === 'download') {
      if (prev !== t.status) renderDownloads();
      else updateTaskRow(t);
    }
  }

  /* ---------- 标题栏 / 导航 ---------- */
  function renderLogin() {
    const st = $('#login-state'), link = $('#login-link');
    if (S.login && S.login.logged_in) {
      st.textContent = (S.login.vip ? '大会员 · ' : '已登录 · ') + S.login.uname;
      link.textContent = '退出登录';
    } else {
      st.textContent = '未登录，可能无法下载720P+';
      link.textContent = '扫码登录';
    }
  }

  function updateNavBadge() {
    let active = 0;
    for (const id of S.order) {
      const t = S.tasks[id];
      if (t && t.status !== 'done') active++;
    }
    const tab = $('.nav-tab[data-page="download"]');
    if (tab) tab.innerHTML = '下载管理' + (active ? '<span class="nav-badge">' + active + '</span>' : '');
  }

  function updateDisc() {
    const disc = $('#disc');
    if (!disc) return;
    let downloading = false;
    for (const id of S.order) {
      const t = S.tasks[id];
      if (t && t.status === 'downloading') { downloading = true; break; }
    }
    disc.classList.toggle('spinning', downloading);
  }

  function switchPage(page) {
    S.page = page;
    $$('.nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.page === page));
    $$('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + page));
    if (page === 'download') renderDownloads();
    if (page === 'settings') renderSettings();
    if (page === 'home') updateDisc();
  }

  /* ---------- 首页 ---------- */
  function renderHome() {
    const body = $('#home-body');
    const titleEl = $('#home-title');
    const btnCover = $('#btn-dl-cover');
    if (S.detail) {
      titleEl.textContent = S.detail.title;
      btnCover.disabled = false;
      body.innerHTML = detailHtml(S.detail);
      syncOptUI();
      updateDisc();
    } else if (S.search) {
      titleEl.textContent = '搜索：' + S.search.keyword;
      btnCover.disabled = true;
      body.innerHTML = searchHtml(S.search);
    } else {
      titleEl.textContent = 'BiliGrab · B站视频下载工具';
      btnCover.disabled = true;
      body.innerHTML = emptyHtml();
    }
  }

  function detailHtml(d) {
    const qs = (d.qualities && d.qualities.length) ? d.qualities : [1080, 720, 480, 360];
    const qOpts = qs.map((h) => '<option value="' + h + '">' + h + 'P</option>').join('');
    const bOpts = ['320', '192', '128'].map((b) => '<option value="' + b + '">' + b + 'kbps</option>').join('');
    const pages = d.pages.map((p) => {
      const checked = S.selPages.has(p.page) ? ' checked' : '';
      const label = d.is_multi ? (p.page + '. ' + p.part) : (p.page + '. ' + (p.part || d.title));
      return '<label class="page-item" data-page="' + p.page + '">' +
        '<input type="checkbox" class="pg-chk" data-page="' + p.page + '"' + checked + '>' +
        '<span class="pi-text" title="' + esc(label) + '">' + esc(label) + '</span>' +
        '<span class="pi-dur">' + fmtDur(p.duration) + '</span>' +
        '</label>';
    }).join('');
    const allChecked = d.pages.length > 0 && d.pages.every((p) => S.selPages.has(p.page));
    const st = d.stat || {};
    const multiHint = d.is_multi ? (' · 共 ' + d.pages.length + ' 个分P，可勾选后批量下载') : '';
    return '' +
      '<div class="left-col">' +
        '<button class="btn primary big" id="btn-batch">批量下载</button>' +
        '<div class="card cover-card">' +
          '<img class="cover" src="' + esc(d.pic) + '" alt="" referrerpolicy="no-referrer">' +
          '<div class="cover-meta">' + fmtDur(d.duration) + ' · ' + d.pages.length + ' 个分P · ' + esc(d.bvid) + '</div>' +
        '</div>' +
        '<div class="hint" id="home-hint">选择分P和下载内容后点击「批量下载」</div>' +
        '<div class="card opts">' +
          '<label class="opt-row"><input type="checkbox" id="opt-video"' + (S.opts.video ? ' checked' : '') + '><span>视频文件</span><select id="opt-quality">' + qOpts + '</select></label>' +
          '<label class="opt-row"><input type="checkbox" id="opt-audio"' + (S.opts.audio ? ' checked' : '') + '><span>MP3音频文件</span><select id="opt-bitrate">' + bOpts + '</select></label>' +
          '<label class="opt-row"><input type="checkbox" id="opt-danmaku"' + (S.opts.danmaku ? ' checked' : '') + '><span>XML弹幕文件</span></label>' +
          '<label class="opt-row"><input type="checkbox" id="opt-cover"' + (S.opts.cover ? ' checked' : '') + '><span>封面图片</span></label>' +
        '</div>' +
        '<div class="card page-list">' +
          '<div class="page-list-head">' +
            '<label><input type="checkbox" id="chk-all"' + (allChecked ? ' checked' : '') + '><span>全选分P</span></label>' +
            '<span id="sel-count">' + S.selPages.size + '/' + d.pages.length + '</span>' +
          '</div>' +
          '<div class="page-items">' + pages + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="main-col">' +
        '<div class="meta-card">' +
          '<div class="meta-lines">' +
            '<div class="meta-title">' + esc(d.title) + '</div>' +
            '<div class="meta-sub">UP主：' + esc(d.uploader) + ' · 发布时间：' + fmtDate(d.pubdate) + ' · 时长：' + fmtDur(d.duration) + '</div>' +
            '<div class="meta-sub">播放 ' + fmtCount(st.view) + ' · 弹幕 ' + fmtCount(st.danmaku) + ' · 点赞 ' + fmtCount(st.like) + ' · 投币 ' + fmtCount(st.coin) + ' · 收藏 ' + fmtCount(st.favorite) + '</div>' +
            '<div class="meta-sub">BV号：' + esc(d.bvid) + multiHint + '</div>' +
          '</div>' +
          '<div class="uploader">' +
            '<div class="avatar-box"><img src="' + esc(d.face) + '" alt="" referrerpolicy="no-referrer"></div>' +
            '<div class="uploader-name" title="' + esc(d.uploader) + '">' + esc(d.uploader) + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="card desc-card">' +
          '<div class="card-title">简介</div>' +
          '<div class="desc">' + esc(d.desc || '（无简介）') + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="disc" id="disc"><img src="' + esc(d.pic) + '" alt="" referrerpolicy="no-referrer"></div>';
  }

  function emptyHtml() {
    const items = S.history.map((h) => '' +
      '<div class="history-item" data-bvid="' + esc(h.bvid) + '">' +
        '<img src="' + esc(h.cover) + '" alt="" referrerpolicy="no-referrer" loading="lazy">' +
        '<div class="hi-info">' +
          '<div class="hi-title">' + esc(h.title) + '</div>' +
          '<div class="hi-sub">' + esc(h.uploader) + ' · ' + fmtDate(h.ts) + '</div>' +
        '</div>' +
        '<button class="hi-del" data-bvid="' + esc(h.bvid) + '" title="删除记录">✕</button>' +
      '</div>').join('');
    return '' +
      '<div class="empty-wrap">' +
        '<div class="card empty-card">' +
          '<div class="empty-title">粘贴 B 站视频地址 / BV 号 / av 号，或输入关键词搜索</div>' +
          '<div class="empty-tips">示例：BV1ziy4zBEV4 · https://www.bilibili.com/video/BV1ziy4zBEV4 · 我的悲伤是水做的</div>' +
        '</div>' +
        '<div class="card history-card">' +
          '<div class="card-title"><span>历史记录</span>' + (S.history.length ? '<button class="link-btn" id="btn-clear-history">清空</button>' : '') + '</div>' +
          '<div class="history-list">' + (items || '<div class="dl-empty">暂无历史记录</div>') + '</div>' +
        '</div>' +
      '</div>';
  }

  function searchHtml(s) {
    const items = (s.results || []).map((r) => '' +
      '<div class="search-item" data-bvid="' + esc(r.bvid) + '">' +
        '<img src="' + esc(r.pic) + '" alt="" referrerpolicy="no-referrer" loading="lazy">' +
        '<div class="si-info">' +
          '<div class="si-title">' + esc(r.title) + '</div>' +
          '<div class="si-sub">UP主：' + esc(r.author) + ' · 时长 ' + esc(r.duration) + ' · 播放 ' + fmtCount(r.play) + ' · 弹幕 ' + fmtCount(r.danmaku) + '</div>' +
        '</div>' +
        '<button class="btn small si-btn">解析</button>' +
      '</div>').join('');
    return '' +
      '<div class="search-wrap">' +
        '<div class="search-head"><span>搜索“' + esc(s.keyword) + '”的结果（' + (s.results || []).length + '）</span><button class="btn small" id="btn-search-back">返回</button></div>' +
        '<div class="search-list">' + (items || '<div class="dl-empty">没有搜索到相关视频</div>') + '</div>' +
      '</div>';
  }

  function syncOptUI() {
    const q = $('#opt-quality'), b = $('#opt-bitrate');
    if (q) { q.value = String(S.opts.quality); q.disabled = !S.opts.video; }
    if (b) { b.value = String(S.opts.bitrate); b.disabled = !S.opts.audio; }
    const cnt = $('#sel-count');
    if (cnt && S.detail) cnt.textContent = S.selPages.size + '/' + S.detail.pages.length;
    const all = $('#chk-all');
    if (all && S.detail) all.checked = S.detail.pages.length > 0 && S.detail.pages.every((p) => S.selPages.has(p.page));
  }

  function onHomeChange(e) {
    const el = e.target;
    const id = el.id;
    if (id === 'opt-video') S.opts.video = el.checked;
    else if (id === 'opt-audio') S.opts.audio = el.checked;
    else if (id === 'opt-danmaku') S.opts.danmaku = el.checked;
    else if (id === 'opt-cover') S.opts.cover = el.checked;
    else if (id === 'opt-quality') S.opts.quality = el.value;
    else if (id === 'opt-bitrate') S.opts.bitrate = el.value;
    else if (id === 'chk-all' && S.detail) {
      if (el.checked) S.detail.pages.forEach((p) => S.selPages.add(p.page));
      else S.selPages.clear();
      $$('.pg-chk').forEach((c) => { c.checked = el.checked; });
    } else if (el.classList.contains('pg-chk')) {
      const pg = Number(el.dataset.page);
      if (el.checked) S.selPages.add(pg); else S.selPages.delete(pg);
    }
    syncOptUI();
  }

  async function onHomeClick(e) {
    const t = e.target;
    if (t.closest('#btn-batch')) { startDownload(false); return; }
    if (t.closest('#btn-dl-cover')) { startDownload(true); return; }
    if (t.closest('#hint-go')) { switchPage('download'); return; }
    if (t.closest('#btn-search-back')) { S.search = null; renderHome(); return; }
    if (t.closest('#btn-clear-history')) {
      const res = await S.api.clear_history();
      S.history = res.history || [];
      renderHome();
      return;
    }
    const del = t.closest('.hi-del');
    if (del) {
      e.stopPropagation();
      const res = await S.api.remove_history(del.dataset.bvid);
      S.history = res.history || [];
      renderHome();
      return;
    }
    const hi = t.closest('.history-item');
    if (hi) { $('#url-input').value = hi.dataset.bvid; doParse(hi.dataset.bvid); return; }
    const si = t.closest('.search-item');
    if (si) { $('#url-input').value = si.dataset.bvid; doParse(si.dataset.bvid); return; }
  }

  /* ---------- 解析 ---------- */
  async function doParse(text) {
    text = (text || '').trim();
    if (!text) { toast('请输入 BV 号、视频链接或关键词'); return; }
    if (S.loading) return;
    setLoading(true, '解析中...');
    try {
      const res = await S.api.parse(text);
      if (!res.ok) { toast(res.error || '解析失败', 'error'); return; }
      if (res.kind === 'search') {
        S.search = { keyword: res.keyword, results: res.results || [] };
        S.detail = null;
        S.selPages = new Set();
        if (!(res.results || []).length) toast('没有搜索到相关视频');
        switchPage('home');
        renderHome();
      } else {
        S.detail = res.detail;
        S.search = null;
        S.selPages = new Set((res.detail.pages || []).map((p) => p.page));
        const qs = res.detail.qualities || [];
        let q = String(S.cfg.default_quality || '1080');
        if (qs.length && !qs.map(String).includes(q)) q = String(qs[0]);
        S.opts.quality = q;
        S.opts.bitrate = String(S.cfg.mp3_bitrate || '320');
        S.history = res.history || S.history;
        $('#url-input').value = res.detail.bvid;
        switchPage('home');
        renderHome();
      }
    } catch (err) {
      toast('解析出错：' + err, 'error');
    } finally {
      setLoading(false);
    }
  }

  let submitting = false;

  async function startDownload(coverOnly) {
    const d = S.detail;
    if (!d) { toast('请先解析视频'); return; }
    if (submitting) return;
    const pages = coverOnly ? [d.pages[0]] : d.pages.filter((p) => S.selPages.has(p.page));
    if (!pages.length) { toast('请至少选择一个分P'); return; }
    const want = coverOnly
      ? { video: false, audio: false, danmaku: false, cover: true }
      : { video: !!S.opts.video, audio: !!S.opts.audio, danmaku: !!S.opts.danmaku, cover: !!S.opts.cover };
    if (!want.video && !want.audio && !want.danmaku && !want.cover) { toast('请至少勾选一种下载内容'); return; }
    submitting = true;
    try {
      const res = await S.api.start_download({
        bvid: d.bvid, title: d.title, uploader: d.uploader, pic: d.pic,
        quality: S.opts.quality, bitrate: S.opts.bitrate,
        want_video: want.video, want_audio: want.audio, want_danmaku: want.danmaku, want_cover: want.cover,
        pages: pages.map((p) => ({ page: p.page, cid: p.cid, part: p.part, duration: p.duration })),
        total_pages: d.pages.length,
      });
      if (!res.ok) { toast(res.error || '创建任务失败', 'error'); return; }
      toast('已创建 ' + res.added + ' 个下载任务');
      const hint = $('#home-hint');
      if (hint) hint.innerHTML = '创建成功，<a class="link-btn" id="hint-go">点击查看</a>';
    } finally {
      submitting = false;
    }
  }

  /* ---------- 下载管理 ---------- */
  function renderDownloads() {
    const active = [], done = [];
    for (const id of S.order) {
      const t = S.tasks[id];
      if (!t) continue;
      (t.status === 'done' ? done : active).push(t);
    }
    $('#dl-tab-active').textContent = '下载中 (' + active.length + ')';
    $('#dl-tab-done').textContent = '已完成 (' + done.length + ')';
    $$('.dl-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === S.dlTab));
    $('#dl-actions').innerHTML = S.dlTab === 'active'
      ? '<button class="btn small" data-all="start_all">全部开始</button>' +
        '<button class="btn small" data-all="pause_all">全部暂停</button>' +
        '<button class="btn small danger" data-all="clear_active">删除全部</button>'
      : '<button class="btn small danger" data-all="clear_done">清空已完成</button>';
    const list = S.dlTab === 'active' ? active : done;
    if (!list.length) {
      $('#dl-list').innerHTML = '<div class="dl-empty">' + (S.dlTab === 'active' ? '没有正在进行的下载任务' : '还没有已完成的任务') + '</div>';
      return;
    }
    $('#dl-list').innerHTML = list.map(taskRowHtml).join('');
  }

  function taskRowHtml(t) {
    const pct = Math.max(0, Math.min(100, Number(t.progress) || 0));
    const sub = [];
    sub.push('<span class="t-status ' + esc(t.status) + '">' + esc(statusText(t)) + '</span>');
    if (t.status === 'downloading' || t.status === 'paused') {
      sub.push('<span class="t-pct">' + pct.toFixed(1) + '%</span>');
      if (t.speed) sub.push('<span class="t-speed">' + fmtSpeed(t.speed) + '</span>');
      if (t.eta != null) sub.push('<span class="t-eta">剩余 ' + fmtEta(t.eta) + '</span>');
      if (t.total) sub.push('<span class="t-size">' + fmtBytes(t.downloaded) + ' / ' + fmtBytes(t.total) + '</span>');
    } else if (t.status === 'done') {
      sub.push('<span class="t-size">' + fmtBytes(t.size || t.total) + '</span>');
      if (t.kind === 'video' && t.quality) sub.push('<span>' + esc(t.quality) + 'P</span>');
      if (t.kind === 'audio' && t.bitrate) sub.push('<span>' + esc(t.bitrate) + 'kbps</span>');
    } else if (t.status === 'error') {
      sub.push('<span class="t-err" title="' + esc(t.error) + '">' + esc(t.error || '未知错误') + '</span>');
    }
    const acts = [];
    if (t.status === 'queued' || t.status === 'downloading') {
      acts.push('<button class="btn small" data-act="pause">暂停</button>');
      acts.push('<button class="btn small" data-act="cancel">取消</button>');
    } else if (t.status === 'paused') {
      acts.push('<button class="btn small" data-act="resume">继续</button>');
      acts.push('<button class="btn small" data-act="cancel">取消</button>');
    } else if (t.status === 'error' || t.status === 'canceled') {
      acts.push('<button class="btn small" data-act="retry">重试</button>');
      acts.push('<button class="btn small" data-act="open_folder">打开文件夹</button>');
      acts.push('<button class="btn small danger" data-act="remove">删除</button>');
    } else if (t.status === 'done') {
      acts.push('<button class="btn small" data-act="open_file">打开文件</button>');
      acts.push('<button class="btn small" data-act="open_folder">打开文件夹</button>');
      acts.push('<button class="btn small danger" data-act="remove">删除</button>');
    }
    const barCls = t.status === 'done' ? ' done' : ((t.status === 'error' || t.status === 'canceled') ? ' err' : '');
    const width = t.status === 'done' ? 100 : pct;
    return '' +
      '<div class="task-row" data-id="' + esc(t.id) + '">' +
        '<div class="task-badge ' + esc(t.kind) + '">' + (KIND_LABEL[t.kind] || esc(t.kind)) + '</div>' +
        '<div class="task-main">' +
          '<div class="task-title" title="' + esc(taskName(t)) + '">' + esc(taskName(t)) + '</div>' +
          '<div class="task-sub">' + sub.join('') + '</div>' +
          '<div class="bar"><div class="bar-inner' + barCls + '" style="width:' + width + '%"></div></div>' +
        '</div>' +
        '<div class="task-actions">' + acts.join('') + '</div>' +
      '</div>';
  }

  function updateTaskRow(t) {
    const row = $('#dl-list .task-row[data-id="' + t.id + '"]');
    if (!row) return;
    const pct = Math.max(0, Math.min(100, Number(t.progress) || 0));
    const st = $('.t-status', row);
    if (st) { st.textContent = statusText(t); st.className = 't-status ' + t.status; }
    if (t.status === 'downloading' || t.status === 'paused') {
      const sub = $('.task-sub', row);
      if (sub) {
        for (const cls of ['t-pct', 't-speed', 't-eta', 't-size']) {
          if (!sub.querySelector('.' + cls)) {
            const el = document.createElement('span');
            el.className = cls;
            sub.appendChild(el);
          }
        }
      }
    }
    const p = $('.t-pct', row); if (p) p.textContent = pct.toFixed(1) + '%';
    const sp = $('.t-speed', row); if (sp) sp.textContent = fmtSpeed(t.speed);
    const et = $('.t-eta', row); if (et) et.textContent = t.eta != null ? '剩余 ' + fmtEta(t.eta) : '';
    const sz = $('.t-size', row); if (sz) sz.textContent = t.total ? fmtBytes(t.downloaded) + ' / ' + fmtBytes(t.total) : '';
    const bar = $('.bar-inner', row); if (bar) bar.style.width = pct + '%';
  }

  /* ---------- 设置 ---------- */
  function renderSettings() {
    $('#set-dir').value = S.cfg.download_dir || '';
    $('#set-concurrent').value = S.cfg.max_concurrent || 2;
    $('#set-quality').value = String(S.cfg.default_quality || '1080');
    $('#set-bitrate').value = String(S.cfg.mp3_bitrate || '320');
    $('#set-open-folder').checked = !!S.cfg.open_folder_after;
    $('#set-bg-hint').textContent = S.cfg.has_custom_bg ? '当前：自定义图片' : '当前：默认背景';
    $('#set-login-text').textContent = (S.login && S.login.logged_in)
      ? (S.login.uname + (S.login.vip ? '（大会员）' : '')) : '未登录';
    $('#set-login-btn').textContent = (S.login && S.login.logged_in) ? '切换账号' : '扫码登录';
    $('#set-logout-btn').style.display = (S.login && S.login.logged_in) ? '' : 'none';
    $('#set-appdir').textContent = S.appDir || '';
  }

  async function saveSettings(patch) {
    const res = await S.api.save_settings(patch);
    if (res && res.ok) S.cfg = res.config;
    else toast((res && res.error) || '保存失败', 'error');
    return res;
  }

  function bindSettings() {
    $('#set-pick-dir').addEventListener('click', async () => {
      const res = await S.api.pick_folder();
      if (res && res.ok) { S.cfg = res.config; renderSettings(); toast('下载目录已更新'); }
      else if (res && res.error) toast(res.error, 'error');
    });
    $('#set-concurrent').addEventListener('change', async (e) => {
      let v = parseInt(e.target.value, 10);
      if (isNaN(v)) v = 2;
      v = Math.max(1, Math.min(8, v));
      await saveSettings({ max_concurrent: v });
      e.target.value = S.cfg.max_concurrent;
    });
    $('#set-quality').addEventListener('change', (e) => saveSettings({ default_quality: e.target.value }));
    $('#set-bitrate').addEventListener('change', (e) => saveSettings({ mp3_bitrate: e.target.value }));
    $('#set-open-folder').addEventListener('change', (e) => saveSettings({ open_folder_after: e.target.checked }));
    $('#set-pick-bg').addEventListener('click', async () => {
      const res = await S.api.pick_image();
      if (res && res.ok) { S.bg = res.bg_url; applyBg(); S.cfg = res.config; renderSettings(); toast('背景图已更新'); }
      else if (res && res.error) toast(res.error, 'error');
    });
    $('#set-reset-bg').addEventListener('click', async () => {
      const res = await S.api.reset_bg();
      if (res && res.ok) { S.bg = res.bg_url; applyBg(); S.cfg = res.config; renderSettings(); toast('已恢复默认背景'); }
    });
    $('#set-login-btn').addEventListener('click', openQr);
    $('#set-logout-btn').addEventListener('click', doLogout);
    $('#set-sessdata-save').addEventListener('click', async () => {
      const val = $('#set-sessdata').value.trim();
      if (!val) { toast('请粘贴 SESSDATA'); return; }
      const res = await S.api.set_sessdata(val);
      if (res && res.ok) {
        S.login = res.login;
        $('#set-sessdata').value = '';
        renderLogin(); renderSettings();
        toast('登录成功：' + (S.login.uname || ''));
      } else {
        toast((res && res.error) || '登录失败', 'error');
      }
    });
    $('#set-open-dir').addEventListener('click', () => S.api.open_app_dir());
    $('#set-clear-history').addEventListener('click', async () => {
      const res = await S.api.clear_history();
      S.history = (res && res.history) || [];
      toast('历史记录已清空');
      if (S.page === 'home' && !S.detail && !S.search) renderHome();
    });
  }

  /* ---------- 扫码登录 ---------- */
  function openQr() {
    $('#modal-qr').classList.remove('hidden');
    startQr();
  }

  function closeQr() {
    S.qr.active = false;
    if (S.qr.pollTimer) { clearInterval(S.qr.pollTimer); S.qr.pollTimer = null; }
    $('#modal-qr').classList.add('hidden');
  }

  async function startQr() {
    if (S.qr.pollTimer) { clearInterval(S.qr.pollTimer); S.qr.pollTimer = null; }
    S.qr.active = true;
    $('#qr-img').removeAttribute('src');
    $('#qr-status').textContent = '正在获取二维码...';
    let res;
    try { res = await S.api.qr_generate(); } catch (e) { res = { ok: false, error: String(e) }; }
    if (!S.qr.active) return;
    if (!res || !res.ok) { $('#qr-status').textContent = (res && res.error) || '获取二维码失败，请检查网络'; return; }
    const key = res.key;
    S.qr.key = key;
    $('#qr-img').src = res.image;
    $('#qr-status').textContent = '请使用 B站 App 扫码登录';
    S.qr.pollTimer = setInterval(async () => {
      if (!S.qr.active || S.qr.key !== key) return;
      let r;
      try { r = await S.api.qr_poll(key); } catch (e) { return; }
      if (!S.qr.active || S.qr.key !== key) return;
      if (!r || !r.ok) { if (r && r.error) $('#qr-status').textContent = r.error; return; }
      if (r.code === 86101) $('#qr-status').textContent = '已生成二维码，等待扫码...';
      else if (r.code === 86090) $('#qr-status').textContent = '已扫码，请在手机上确认登录';
      else if (r.code === 86038) {
        $('#qr-status').textContent = '二维码已过期，请点击刷新';
        clearInterval(S.qr.pollTimer); S.qr.pollTimer = null;
      } else if (r.code === 0) {
        clearInterval(S.qr.pollTimer); S.qr.pollTimer = null;
        S.login = r.login || { logged_in: true, uname: '', vip: false };
        $('#qr-status').textContent = '登录成功';
        renderLogin(); renderSettings();
        toast('登录成功：' + (S.login.uname || ''));
        setTimeout(closeQr, 700);
      }
    }, 2000);
  }

  async function doLogout() {
    await S.api.logout();
    S.login = { logged_in: false, uname: '', face: '', mid: '', vip: false };
    renderLogin(); renderSettings();
    toast('已退出登录');
  }

  /* ---------- 启动 ---------- */
  function bindStatic() {
    $$('.nav-tab').forEach((b) => b.addEventListener('click', () => switchPage(b.dataset.page)));

    $('#btn-min').addEventListener('click', () => S.api.minimize());
    $('#btn-max').addEventListener('click', () => S.api.toggle_maximize());
    $('#btn-close').addEventListener('click', () => S.api.close());
    $('#titlebar').addEventListener('dblclick', (e) => {
      if (e.target.closest('.win-btns') || e.target.closest('.tb-link')) return;
      S.api.toggle_maximize();
    });

    $('#url-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') doParse($('#url-input').value);
    });
    $('#url-clear').addEventListener('click', () => {
      $('#url-input').value = '';
      $('#url-input').focus();
    });

    $('#btn-back-home').addEventListener('click', () => {
      S.detail = null; S.search = null; S.selPages = new Set();
      renderHome();
    });
    $('#btn-dl-cover').addEventListener('click', () => startDownload(true));
    $('#btn-reload').addEventListener('click', () => {
      const v = (S.detail && S.detail.bvid) || $('#url-input').value.trim();
      if (v) doParse(v);
    });
    $('#btn-goto-bili').addEventListener('click', () => {
      const url = S.detail ? ('https://www.bilibili.com/video/' + S.detail.bvid) : 'https://www.bilibili.com/';
      S.api.open_url(url);
    });
    $('#login-link').addEventListener('click', () => {
      if (S.login && S.login.logged_in) doLogout(); else openQr();
    });

    $$('.dl-tab').forEach((b) => b.addEventListener('click', () => {
      S.dlTab = b.dataset.tab;
      renderDownloads();
    }));
    $('#dl-actions').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-all]');
      if (!btn) return;
      const res = await S.api.all_action(btn.dataset.all);
      if (res && !res.ok) toast(res.error || '操作失败', 'error');
    });
    $('#dl-list').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-act]');
      if (!btn) return;
      const row = e.target.closest('.task-row');
      if (!row) return;
      const res = await S.api.task_action(row.dataset.id, btn.dataset.act);
      if (res && !res.ok) toast(res.error || '操作失败', 'error');
    });

    $('#home-body').addEventListener('change', onHomeChange);
    $('#home-body').addEventListener('click', onHomeClick);

    bindSettings();

    $('#qr-close').addEventListener('click', closeQr);
    $('#qr-refresh').addEventListener('click', startQr);
    $('#modal-qr').addEventListener('click', (e) => {
      if (e.target.id === 'modal-qr') closeQr();
    });
  }

  let booted = false;

  async function boot() {
    if (booted) return;
    if (!window.pywebview || !window.pywebview.api) return;
    booted = true;
    S.api = window.pywebview.api;
    bindStatic();
    try {
      const b = await S.api.get_boot();
      S.version = b.version || '1.0.0';
      S.cfg = b.config || {};
      S.login = b.login || { logged_in: false, uname: '', face: '', mid: '', vip: false };
      S.history = b.history || [];
      S.bg = b.bg_url || '';
      S.appDir = b.app_dir || '';
      (b.tasks || []).forEach((t) => {
        S.tasks[t.id] = t;
        S.order.push(t.id);
        S.prevStatus[t.id] = t.status;
      });
      $('#tb-ver').textContent = S.version;
      applyBg();
      renderLogin();
      renderHome();
      renderSettings();
      updateNavBadge();
      updateDisc();
    } catch (e) {
      toast('初始化失败：' + e, 'error');
    }
  }

  window.addEventListener('pywebviewready', () => setTimeout(boot, 120));
  if (window.pywebview && window.pywebview.api) setTimeout(boot, 120);

  /* 调试钩子：便于自动化测试驱动界面 */
  window.__app = {
    state: S,
    parse: doParse,
    switchPage: switchPage,
    startDownload: startDownload,
    renderHome: renderHome,
    renderDownloads: renderDownloads,
  };
})();
