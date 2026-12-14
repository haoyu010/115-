const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let dash = null;
let recOffset = 0, recLimit = 20, recTotal = 0, recStatus = "", recQuery = "";
let lastLogId = 0, curView = "home", timer = {}, logLevel = "all", allLogs = [];

function copyText(str) {
  if (!str) return false;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(str).catch(() => fallbackCopy(str));
    return true;
  }
  return fallbackCopy(str);
}

function fallbackCopy(str) {
  try {
    const ta = document.createElement("textarea");
    ta.value = str;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (e) { return false; }
}

/* ================= 基础 ================= */
async function api(path, method = "GET", body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers["Content-Type"] = "application/json";
    opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch (e) { }
  if (!r.ok) throw new Error((data && (data.error || data.detail)) || ("HTTP " + r.status));
  return data;
}

function toast(msg, ok = true) {
  const t = $("#toast");
  t.textContent = msg;
  t.style.background = ok ? "#0f172a" : "#b91c1c";
  t.classList.add("show");
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.remove("show"), 2200);
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function relTime(ts) {
  if (!ts) return "—";
  const d = new Date(ts.replace(/-/g, "/"));
  const diff = (Date.now() - d.getTime()) / 1000;
  if (isNaN(diff)) return ts.slice(11, 16);
  if (diff < 60) return "刚刚";
  if (diff < 3600) return Math.floor(diff / 60) + " 分钟前";
  if (diff < 86400) return Math.floor(diff / 3600) + " 小时前";
  if (diff < 86400 * 7) return Math.floor(diff / 86400) + " 天前";
  return ts.slice(5, 10);
}

function initialOf(title) {
  const t = (title || "?").replace(/[《》【】\s]/g, "");
  return t.slice(0, 1) || "?";
}

function statusTag(status) {
  if (status === "hit") return '<span class="dotTag ok">已带链接</span>';
  if (status === "no_links") return '<span class="dotTag warn">待补链</span>';
  if (!status) return '<span class="dotTag">—</span>';
  return '<span class="dotTag err">失败</span>';
}

/* ================= 登录 ================= */
function showLogin(show) {
  $("#loginPage").classList.toggle("hidden", !show);
  $("#shell").classList.toggle("hidden", show);
  if (show) setTimeout(() => $("#loginPwd").focus(), 120);
}

$("#loginBtn").onclick = async () => {
  const user = $("#loginUser").value.trim() || "admin";
  const pwd = $("#loginPwd").value;
  try {
    await api("/api/auth", "POST", { user, password: pwd });
    $("#loginErr").textContent = "";
    showLogin(false);
    boot();
  } catch (e) {
    $("#loginErr").textContent = e.message;
  }
};
$("#loginPwd").addEventListener("keydown", e => { if (e.key === "Enter") $("#loginBtn").click(); });
$("#loginUser").addEventListener("keydown", e => { if (e.key === "Enter") $("#loginPwd").focus(); });

/* ================= 导航 ================= */
function switchView(v) {
  curView = v;
  $$(".navLink").forEach(a => a.classList.toggle("active", a.dataset.view === v));
  $$(".view").forEach(s => s.classList.toggle("hidden", s.id !== "view-" + v));
  if (v === "records") loadRecords();
  if (v === "config") fillConfig(dash ? dash.config : null);
  if (v === "logs") loadLogs();
}
$$("[data-view]").forEach(el => el.onclick = () => switchView(el.dataset.view));

/* ================= 首页 ================= */
async function loadDash() {
  dash = await api("/api/dashboard");
  if (dash.version) $("#verLabel").textContent = "v" + dash.version;
  renderHero(dash.latest);
  renderStats(dash);
  renderFlow(dash);
  renderSubWall(dash.titles || []);
  renderFeed(dash.recent || []);
  renderCtrl(dash.engine);
  renderStateChip(dash);
  $("#navCount").textContent = dash.kpi.total || 0;
}

function renderStateChip(d) {
  const chip = $("#stateChip");
  const ok = !!(d.me && d.engine.connected);
  chip.classList.toggle("on", ok);
  $("#stateText").textContent = ok ? (d.me.username ? "@" + d.me.username : "已连接") : "未连接";

  const lchip = $("#liveChip");
  const live = !!d.engine.live;
  lchip.classList.toggle("on", live);
  $("#liveChipText").textContent = live ? "实时同步中" : "未监听";

  const banner = $("#liveBanner");
  if (banner) banner.classList.toggle("hidden", !ok || live);
}

function renderHero(latest) {
  if (!latest) {
    $("#heroInitial").textContent = "—";
    $("#heroTitle").textContent = "还没有搬运记录";
    $("#heroDesc").textContent = "在配置页填好目标频道后，点右侧「回填最近 N 条」即可开始把源频道内容搬过来，链接会自动从 telegra.ph 解析。";
    $("#heroStatus").outerHTML = '<span class="dotTag" id="heroStatus">等待首条</span>';
    $("#heroTime").textContent = "—";
    $("#heroBadges").innerHTML = "";
    $("#heroLinks").innerHTML = "";
    return;
  }
  const st = latest.status;
  const tag = st === "hit" ? ["ok", "已带链接"] : st === "no_links" ? ["warn", "待补链"] : ["err", "失败"];
  $("#heroStatus").outerHTML = `<span class="dotTag ${tag[0]}" id="heroStatus">${tag[1]}</span>`;
  $("#heroTime").textContent = relTime(latest.ts);
  $("#heroInitial").textContent = initialOf(latest.title);
  $("#heroTitle").textContent = (latest.title || "未识别片名") + (latest.season ? " · " + latest.season : "");
  $("#heroDesc").textContent = latest.page
    ? "资源页：" + latest.page
    : "这条没有解析到公开资源页，可点「补链」重试（telegra.ph 可能稍后才建页）。";
  const badges = [];
  if (latest.season) badges.push(latest.season);
  if (latest.quality) badges.push(latest.quality);
  if (latest.size) badges.push(latest.size);
  $("#heroBadges").innerHTML = badges.map(b => `<span>${esc(b)}</span>`).join("");
  const links = (latest.links || []).slice(0, 3);
  $("#heroLinks").innerHTML = links.length
    ? links.map(u => `<div class="linkLine"><a href="${esc(u)}" target="_blank" rel="noreferrer">${esc(shortLink(u))}</a><button class="copyBtn" data-c="${esc(u)}">复制</button></div>`).join("")
    : '<div class="dim" style="font-size:12px">无直链</div>';
  bindCopy();
  $("#btnHeroOpen").onclick = () => {
    if (latest.page) {
      window.open(latest.page, "_blank", "noreferrer");
      return;
    }
    recQuery = latest.title || "";
    recOffset = 0; recStatus = "";
    $("#fSearch").value = recQuery;
    $$("#segStatus .seg").forEach(s => s.classList.toggle("active", s.dataset.st === ""));
    switchView("records");
  };
  $("#btnHeroCopy").onclick = () => {
    const first = (latest.links || [])[0];
    if (!first) return toast("这条没有链接", false);
    copyText(first);
    toast("已复制链接");
  };
}

function shortLink(u) {
  if (!u) return "";
  return u.length > 74 ? u.slice(0, 74) + "…" : u;
}

function renderStats(d) {
  const k = d.kpi;
  $("#stRate").textContent = k.hit_rate;
  $("#stRateFoot").textContent = `${k.hit} 条带链接 / ${k.total} 条`;
  $("#stToday").textContent = k.today;
  $("#stTodayFoot").textContent = d.engine.progress.running
    ? `进行中 ${d.engine.progress.done}/${d.engine.progress.total}`
    : `累计 ${k.total} 条`;
  $("#stHit").textContent = k.hit;
  const daily = d.daily || [];
  $("#stWeek").textContent = k.week_sum + " 次";
  const max = Math.max(1, ...daily.map(x => x.c));
  $("#sparkBars").innerHTML = daily.map(x =>
    `<i style="height:${Math.max(4, Math.round(x.c / max * 54))}px" title="${x.d} · ${x.c} 条"></i>`).join("");
  $("#sparkAxis").innerHTML = daily.map(x => `<span>${x.label}</span>`).join("");
}

function renderFlow(d) {
  const srcs = (d.config.sources || []);
  $("#flowSrcCount").textContent = srcs.length + " 个源";
  $("#flowSrc").textContent = srcs.join(", ") || "未配置";
  const k = d.kpi;
  $("#flowResolve").textContent = d.config.resolve_links ? "已启用" : "已关闭";
  $("#flowResolveFoot").textContent = d.config.resolve_links ? "telegra.ph 免会员公开页" : "只转发正文";
  $("#flowTotal").textContent = k.total;
  $("#flowTarget").textContent = d.config.target || "目标未设置";
  const busy = d.engine.progress.running;
  $("#flowQueue").textContent = busy ? "运行中" : "平稳";
  $("#flowQueueFoot").textContent = `待补链 ${k.miss} · 失败 ${k.err}`;
}

function renderSubWall(titles) {
  const wall = $("#subWall");
  if (!titles.length) {
    wall.innerHTML = '<div class="dim" style="font-size:12.5px;padding:8px 2px">还没有搬过片子，回填后这里会出现卡片墙。</div>';
    return;
  }
  wall.innerHTML = titles.map(t => {
    const pct = Math.min(100, 30 + (t.count || 1) * 8);
    const st = t.status === "hit" ? "就绪" : t.status === "no_links" ? "待补" : "失败";
    return `<div class="subCard" data-title="${esc(t.title)}">
      <div class="subMedia">
        <b>${esc(initialOf(t.title))}</b>
        <span class="badge">${esc(st)}</span>
      </div>
      <div class="subInfo">
        <div class="subName" title="${esc(t.title)}">${esc(t.title)}</div>
        <div class="subMeta"><span>${esc(t.season || t.quality || "—")}</span><span>${t.count} 条</span></div>
        <div class="subBar"><i style="width:${pct}%"></i></div>
      </div>
    </div>`;
  }).join("");
  $$(".subCard").forEach(c => c.onclick = () => {
    recQuery = c.dataset.title; recOffset = 0; recStatus = "";
    $("#fSearch").value = recQuery;
    $$(".seg").forEach(s => s.classList.toggle("active", s.dataset.st === ""));
    switchView("records");
  });
}

function renderFeed(recent) {
  const box = $("#feed");
  if (!recent.length) {
    box.innerHTML = '<div class="dim" style="font-size:12.5px;padding:10px 2px">暂无流水</div>';
    return;
  }
  box.innerHTML = recent.map(r => {
    const cls = r.status === "hit" ? "badge-ok" : r.status === "no_links" ? "badge-warn" : "badge-err";
    const txt = r.status === "hit" ? "完成" : r.status === "no_links" ? "待补链" : "失败";
    const n = (r.links || []).length;
    return `<div class="feedItem clickable" data-title="${esc(r.title || "")}">
      <div class="feedIcon">${esc(initialOf(r.title))}</div>
      <div class="feedMain">
        <div class="feedName">${esc(r.title || "未识别")}${r.season ? " · " + esc(r.season) : ""}</div>
        <div class="feedMeta">${esc(r.size || r.quality || "")}${r.size || r.quality ? " · " : ""}${n} 条链接</div>
      </div>
      <div class="feedRight"><span class="${cls}">${txt}</span><div class="dim" style="margin-top:2px">${relTime(r.ts)}</div></div>
    </div>`;
  }).join("");
  $$("#feed .feedItem").forEach(el => el.onclick = () => {
    if (!el.dataset.title) return;
    recQuery = el.dataset.title; recOffset = 0; recStatus = "";
    $("#fSearch").value = recQuery;
    $$("#segStatus .seg").forEach(s => s.classList.toggle("active", s.dataset.st === ""));
    switchView("records");
  });
}

function renderCtrl(eng) {
  const p = eng.progress || {};
  $("#progPhase").textContent = p.running ? (p.phase || "运行中") : (eng.retrying ? "补链中" : "空闲");
  $("#progNum").textContent = `${p.done || 0} / ${p.total || 0}`;
  const pct = p.total ? Math.min(100, Math.round(p.done / p.total * 100)) : 0;
  $("#progFill").style.width = pct + "%";
  $("#progHit").textContent = p.hits || 0;
  $("#progMiss").textContent = p.miss || 0;
  const live = !!eng.live;
  $("#liveTag").className = "dotTag " + (live ? "ok" : "warn");
  $("#liveTag").textContent = live ? "监听中" : "未启动";
  $("#btnLiveStart").disabled = live;
  $("#btnLiveStop").disabled = !live;
  const lm = $("#liveMeta");
  if (lm) {
    lm.textContent = live
      ? `推送 + 轮询双保险 · 上次轮询 ${eng.last_poll_at || "刚启动"} · 本次已同步 ${eng.live_count || 0} 条`
      : "推送 + 轮询双保险，当前未启动";
  }
}

/* ================= 记录 ================= */
async function loadRecords() {
  const url = `/api/records?limit=${recLimit}&offset=${recOffset}` +
    (recQuery ? `&q=${encodeURIComponent(recQuery)}` : "") +
    (recStatus ? `&status=${recStatus}` : "");
  const d = await api(url);
  recTotal = d.total;
  const body = $("#recBody");
  if (!d.rows.length) {
    body.innerHTML = "";
    $("#recEmpty").classList.remove("hidden");
  } else {
    $("#recEmpty").classList.add("hidden");
    body.innerHTML = d.rows.map(r => {
      const st = r.status === "hit" ? '<span class="dotTag ok">已带链接</span>'
        : r.status === "no_links" ? '<span class="dotTag warn">待补链</span>'
          : `<span class="dotTag err">${esc((r.status || "").slice(0, 12))}</span>`;
      const links = (r.links || []).map(u =>
        `<div class="linkLine"><a href="${esc(u)}" target="_blank" rel="noreferrer" title="${esc(u)}">${esc(shortLink(u))}</a><button class="copyBtn" data-c="${esc(u)}">复制</button></div>`
      ).join("");
      const page = r.page ? `<div class="linkLine"><a href="${esc(r.page)}" target="_blank" rel="noreferrer">📄 资源页</a></div>` : "";
      const act = (r.status === "no_links" && r.dst_msg)
        ? `<button class="retryBtn" data-rid="${r.id}">补链</button>`
        : '<span class="dim">—</span>';
      return `<tr>
        <td class="c-cover"><div class="coverThumb">${esc(initialOf(r.title))}</div></td>
        <td><div class="recName">${esc(r.title || "未识别")}</div><div class="recSrc">${esc(r.src)}/${r.src_msg}</div></td>
        <td>${r.season ? `<span class="chip">${esc(r.season)}</span>` : '<span class="dim">—</span>'}</td>
        <td>${r.quality ? `<span class="chip q">${esc(r.quality)}</span>` : '<span class="dim">—</span>'}</td>
        <td>${st}</td>
        <td>${links || page || '<span class="dim">—</span>'}</td>
        <td class="c-time dim">${esc((r.ts || "").slice(5, 16))}</td>
        <td class="c-act">${act}</td>
      </tr>`;
    }).join("");
    bindCopy();
    $$(".retryBtn").forEach(b => b.onclick = async () => {
      b.disabled = true;
      b.textContent = "…";
      try {
        const res = await api(`/api/records/${b.dataset.rid}/retry`, "POST");
        toast(res.ok ? "补链成功！" : "暂未找到新链接", res.ok);
        loadRecords();
        loadDash().catch(() => { });
      } catch (e) {
        toast(e.message, false);
        b.disabled = false;
        b.textContent = "补链";
      }
    });
  }
  const pageNum = Math.floor(recOffset / recLimit) + 1;
  const maxPage = Math.max(1, Math.ceil(recTotal / recLimit));
  $("#pageInfo").textContent = `共 ${recTotal} 条 · 第 ${pageNum}/${maxPage} 页`;
  $("#btnPrev").disabled = recOffset <= 0;
  $("#btnNext").disabled = recOffset + recLimit >= recTotal;
}

function bindCopy() {
  $$(".copyBtn").forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    copyText(b.dataset.c || "");
    const old = b.textContent;
    b.textContent = "✓";
    setTimeout(() => b.textContent = old, 900);
    toast("已复制");
  });
}

/* ================= 配置 ================= */
function fillConfig(c) {
  if (!c) return;
  const ae = document.activeElement;
  if (!(ae && (ae.tagName === "INPUT"))) {
    $("#fApiId").value = c.api_id || "";
    $("#fApiHash").placeholder = c.api_hash ? ("已保存 " + c.api_hash) : "填 api_hash";
    $("#fSources").value = (c.sources || []).join(", ");
    $("#fTarget").value = c.target || "";
    $("#fDelay").value = c.delay ?? 2.5;
    if ($("#fPollInterval")) $("#fPollInterval").value = c.poll_interval ?? 20;
    $("#fPhoto").checked = !!c.with_photo;
    $("#fResolve").checked = !!c.resolve_links;
    $("#fAuto").checked = !!c.auto_start;
    $("#fAutoRetry").checked = c.auto_retry !== false;
    $("#fEd2kCookie").placeholder = c.ed2k_cookie
      ? ("已保存 " + c.ed2k_cookie) : "粘贴 115.com 登录后的 Cookie；留空则不启用";
    if ($("#fMsUser")) $("#fMsUser").value = c.ms_user || "";
    if ($("#fMsPass")) $("#fMsPass").placeholder = c.ms_pass ? ("已保存 " + c.ms_pass) : "留空表示不修改";
    if ($("#fMsMax")) $("#fMsMax").value = c.ms_max_links ?? 5;
    if ($("#fMsEnabled")) $("#fMsEnabled").checked = c.ms_enabled !== false;
    if (c.phone) $("#fPhone").value = c.phone;
  }
  const echo = [
    ["源频道", (c.sources || []).join(", ") || "—"],
    ["目标频道", c.target || "未设置"],
    ["解析链接", c.resolve_links ? "开启" : "关闭"],
    ["重传封面", c.with_photo ? "开启" : "关闭"],
    ["发送间隔", (c.delay ?? 2.5) + " 秒"],
    ["轮询兜底", (c.poll_interval ?? 20) + " 秒"],
    ["自动监听", c.auto_start ? "开启" : "关闭"],
    ["自动补链", c.auto_retry !== false ? "开启" : "关闭"],
    ["MediaScout 直链", c.ms_enabled === false ? "关闭" : (c.ms_user ? "开启 · " + c.ms_user : "未配账号")],
  ];
  $("#cfgEcho").innerHTML = echo.map(([k, v]) => `<div class="kvItem"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
  if (dash && dash.me) {
    $("#loginStateText").textContent = `${dash.me.name || ""} @${dash.me.username || dash.me.id}`;
  } else {
    $("#loginStateText").textContent = "未登录";
  }
}

/* ================= 日志 ================= */
function renderLogBox() {
  const box = $("#logBox");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 60;
  const list = logLevel === "err" ? allLogs.filter(l => /失败|error|异常|floodwait/i.test(l.m)) : allLogs;
  box.innerHTML = list.map(l => {
    const cls = /失败|error|异常/i.test(l.m) ? "err"
      : /floodwait|警告/i.test(l.m) ? "warn"
      : /完成|成功|✓|已连接|已启动|命中/.test(l.m) ? "ok" : "";
    return `<span class="t">[${l.t}]</span> <span class="${cls}">${esc(l.m)}</span>`;
  }).join("\n");
  if (atBottom) box.scrollTop = box.scrollHeight;
  $("#logCount").textContent = `#${lastLogId}`;
}

async function loadLogs() {
  try {
    const d = await api(`/api/logs?after=${lastLogId}`);
    if (d.logs && d.logs.length) {
      d.logs.forEach(l => {
        allLogs.push(l);
        lastLogId = Math.max(lastLogId, l.id);
      });
      if (allLogs.length > 800) allLogs = allLogs.slice(-600);
      renderLogBox();
    }
  } catch (e) { }
}

$$("#segLog .seg").forEach(b => b.onclick = () => {
  $$("#segLog .seg").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  logLevel = b.dataset.lvl;
  renderLogBox();
});
$("#btnLogBottom").onclick = () => { const b = $("#logBox"); b.scrollTop = b.scrollHeight; };
$("#btnLogClear").onclick = () => { allLogs = []; renderLogBox(); toast("已清屏"); };

/* ================= 控制 ================= */
$("#btnLogout").onclick = async () => {
  try { await api("/api/logout", "POST"); } catch (e) { }
  clearInterval(timer.dash); clearInterval(timer.log);
  showLogin(true);
};
$("#btnBannerStart").onclick = () => $("#btnLiveStart").click();
$("#liveChip").onclick = () => {
  if (dash && dash.engine && dash.engine.live) $("#btnLiveStop").click();
  else $("#btnLiveStart").click();
};
$("#btnRefreshHero").onclick = async () => {
  try { await loadDash(); toast("已刷新"); } catch (e) { toast(e.message, false); }
};

$("#btnBackfill").onclick = async () => {
  const n = parseInt($("#backfillN").value) || 50;
  try {
    await api("/api/backfill", "POST", { limit: n });
    toast(`已启动回填 ${n} 条`);
    setTimeout(loadDash, 1200);
  } catch (e) { toast(e.message, false); }
};

$("#btnRetry").onclick = async () => {
  try {
    await api("/api/retry", "POST", { limit: 200 });
    toast("已启动补链");
    setTimeout(loadDash, 1200);
  } catch (e) { toast(e.message, false); }
};

$("#btnLiveStart").onclick = async () => {
  try { await api("/api/live/start", "POST"); toast("实时监听已启动"); loadDash(); }
  catch (e) { toast(e.message, false); }
};
$("#btnLiveStop").onclick = async () => {
  try { await api("/api/live/stop", "POST"); toast("已停止"); loadDash(); }
  catch (e) { toast(e.message, false); }
};

$("#btnSave").onclick = async () => {
  const patch = {
    api_id: $("#fApiId").value.trim(),
    sources: $("#fSources").value.split(",").map(s => s.trim()).filter(Boolean),
    target: $("#fTarget").value.trim(),
    delay: parseFloat($("#fDelay").value) || 2.5,
    poll_interval: parseInt($("#fPollInterval").value) || 20,
    with_photo: $("#fPhoto").checked,
    resolve_links: $("#fResolve").checked,
    auto_start: $("#fAuto").checked,
    auto_retry: $("#fAutoRetry").checked,
    ms_enabled: $("#fMsEnabled").checked,
    ms_user: $("#fMsUser").value.trim(),
    ms_max_links: parseInt($("#fMsMax").value) || 5,
  };
  const h = $("#fApiHash").value.trim();
  if (h) patch.api_hash = h;
  const ck = $("#fEd2kCookie").value.trim();
  if (ck) patch.ed2k_cookie = ck;
  const mp = $("#fMsPass").value.trim();
  if (mp) patch.ms_pass = mp;
  try {
    await api("/api/config", "POST", patch);
    $("#fApiHash").value = "";
    $("#fEd2kCookie").value = "";
    $("#fMsPass").value = "";
    $("#cfgMsg").textContent = "✓ 已保存";
    toast("配置已保存");
    await loadDash();
    fillConfig(dash.config);
  } catch (e) { $("#cfgMsg").textContent = "✗ " + e.message; toast(e.message, false); }
};

if ($("#btnMsTest")) $("#btnMsTest").onclick = async () => {
  const msg = $("#msMsg");
  msg.textContent = "测试中…";
  try {
    const body = {
      user: $("#fMsUser").value.trim(),
      pass: $("#fMsPass").value.trim(),
    };
    const r = await api("/api/ms/test", "POST", body);
    if (r.ok) {
      msg.textContent = `✓ 登录成功 · 积分 ${r.credits ?? "?"} · 搜索${r.search_ok ? "命中 " + r.sample + " 条" : "无结果"}`;
      toast("MediaScout 账号可用");
    } else {
      msg.textContent = "✗ " + (r.error || "失败");
      toast(r.error || "失败", false);
    }
  } catch (e) { msg.textContent = "✗ " + e.message; toast(e.message, false); }
};

/* ================= MediaScout 全站搜索 ================= */
let msGData = [], msGType = "all";

function msGRender() {
  const out = $("#msGOut");
  if (!out) return;
  const arr = (msGData || []).filter(x => msGType === "all" || String(x.type) === msGType);
  if (!arr.length) {
    out.innerHTML = '<div class="dim" style="padding:20px 0;font-size:12.5px">没有结果，换个词试试</div>';
    $("#msGCount").textContent = "";
    return;
  }
  $("#msGCount").textContent = `共 ${msGData.length} 条 · 当前分类 ${arr.length} 条`;
  out.innerHTML = arr.map(x => {
    const isE = String(x.type) === "ed2k";
    const chips = [];
    if (x.quality) chips.push(`<span class="chip q">${esc(x.quality)}</span>`);
    if (x.season_episode) chips.push(`<span class="chip">${esc(x.season_episode)}</span>`);
    if (x.size) chips.push(`<span class="chip">${esc(x.size)}</span>`);
    if (x.file_count) chips.push(`<span class="chip">${esc(x.file_count)} 个文件</span>`);
    if (x.sharer) chips.push(`<span class="chip">分享者 ${esc(x.sharer)}</span>`);
    if (x.time) chips.push(`<span class="chip">${esc(x.time)}</span>`);
    return `<div class="mgCard">
      <div class="mgTop"><div class="mgTitle">${esc(x.title || "(无标题)")}</div>
        <span class="mgTag ${isE ? "e" : "s"}">${isE ? "ED2K" : "115 分享"}</span></div>
      <div class="mgMeta">${chips.join("")}</div>
      <div class="linkLine"><a href="${esc(x.link || "")}" target="_blank" rel="noreferrer">${esc(shortLink(x.link || ""))}</a>
        <button class="copyBtn" data-c="${esc(x.link || "")}">复制</button></div>
    </div>`;
  }).join("");
  bindCopy();
}

async function msGlobalSearch() {
  const kw = $("#msGw").value.trim();
  if (!kw) return toast("先填关键词", false);
  const out = $("#msGOut");
  out.innerHTML = '<div class="dim" style="padding:20px 0;font-size:12.5px">搜索中…</div>';
  try {
    const d = await api("/api/ms/global?q=" + encodeURIComponent(kw));
    if (!d.ok) {
      out.innerHTML = `<div class="dim" style="padding:20px 0;font-size:12.5px">${esc(d.error || "搜索失败（检查配置页 MediaScout 账号）")}</div>`;
      return;
    }
    msGData = d.data || [];
    msGType = "all";
    $$("#msGType .seg").forEach(s => s.classList.toggle("active", s.dataset.t === "all"));
    msGRender();
  } catch (e) {
    out.innerHTML = `<div class="dim" style="padding:20px 0;font-size:12.5px">${esc(e.message)}</div>`;
  }
}

if ($("#btnMsGlobal")) $("#btnMsGlobal").onclick = msGlobalSearch;
if ($("#msGw")) $("#msGw").addEventListener("keydown", e => { if (e.key === "Enter") msGlobalSearch(); });
$$("#msGType .seg").forEach(b => b.onclick = () => {
  $$("#msGType .seg").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  msGType = b.dataset.t;
  msGRender();
});

$("#btnSendCode").onclick = async () => {
  try {
    const r = await api("/api/login/send_code", "POST", { phone: $("#fPhone").value.trim() });
    toast(`验证码已发送（${r.type}）`);
  } catch (e) { toast(e.message, false); }
};

$("#btnVerify").onclick = async () => {
  try {
    const r = await api("/api/login/verify", "POST", {
      code: $("#fCode").value.trim(),
      password: $("#f2fa").value || null,
    });
    toast(`登录成功 @${r.username || r.id}`);
    loadDash();
  } catch (e) { toast(e.message, false); }
};

/* ================= 记录页交互 ================= */
$("#fSearch").addEventListener("input", debounce(() => {
  recQuery = $("#fSearch").value.trim();
  recOffset = 0;
  loadRecords();
}, 350));

$$("#segStatus .seg").forEach(b => b.onclick = () => {
  $$("#segStatus .seg").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  recStatus = b.dataset.st;
  recOffset = 0;
  loadRecords();
});

$("#btnRefreshRec").onclick = () => loadRecords();
$("#btnPrev").onclick = () => { if (recOffset > 0) { recOffset = Math.max(0, recOffset - recLimit); loadRecords(); } };
$("#btnNext").onclick = () => { if (recOffset + recLimit < recTotal) { recOffset += recLimit; loadRecords(); } };

$("#quickSearch").addEventListener("keydown", e => {
  if (e.key === "Enter") {
    recQuery = e.target.value.trim();
    recOffset = 0;
    $("#fSearch").value = recQuery;
    switchView("records");
  }
});
document.addEventListener("keydown", e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    $("#quickSearch").focus();
  }
});

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

$("#btnEd2k").onclick = async () => {
  const kw = $("#ed2kKw").value.trim();
  if (!kw) return toast("先填片名", false);
  const out = $("#ed2kOut");
  out.innerHTML = '<div class="dim" style="font-size:12px">搜索中…</div>';
  try {
    const d = await api("/api/ed2k/search", "POST", { keyword: kw, season: $("#ed2kSeason").value.trim() });
    if (!d.ok) {
      out.innerHTML = `<div class="dim" style="font-size:12px">${esc(d.error || "无结果")}</div>`;
      return;
    }
    if (!d.results.length) {
      out.innerHTML = `<div class="dim" style="font-size:12px">全网原始命中 ${d.raw_count} 条，按集数/体积筛完 0 条</div>`;
      return;
    }
    out.innerHTML = d.results.slice(0, 12).map(r => `
      <div class="ed2kRow">
        <span class="nm" title="${esc(r.name)}">${esc(r.name)}</span>
        <span class="sz">${(r.size / 1024 / 1024 / 1024).toFixed(2)} GB</span>
        <button class="copyBtn" data-c="${esc(r.ed2k)}">复制</button>
      </div>`).join("");
    bindCopy();
    toast(`筛出 ${d.count} 条`);
  } catch (e) {
    out.innerHTML = `<div class="dim" style="font-size:12px">${esc(e.message)}</div>`;
  }
};

/* ================= 启动 ================= */
async function boot() {
  try {
    await api("/api/dashboard");
  } catch (e) {
    if (String(e.message).includes("未登录") || String(e.message).includes("401")) {
      showLogin(true);
      return;
    }
  }
  showLogin(false);
  switchView("home");
  await loadDash();
  clearInterval(timer.dash); timer.dash = setInterval(() => { if (curView === "home") loadDash().catch(() => { }); }, 5000);
  clearInterval(timer.log); timer.log = setInterval(() => { if (curView === "logs") loadLogs(); }, 3000);
  loadLogs();
}

boot();
