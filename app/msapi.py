# -*- coding: utf-8 -*-
"""MediaScout 资源搜索：按片名拿明文直链

解决的问题：频道正文里的链接被 `🔒 链接已隐藏` 挡住，资源页经常没写。
MediaScout 的 q 搜索接口返回全站链接，不校验 unlocked、不扣积分：

  GET /api/user/resources/1?q=<片名>

只用标准库 urllib，不引入额外依赖。
返回结构对齐 telegraph.resolve()：
  {"share_links": [...], "ed2k": [...], "magnet": [...], "total": n, "url": None, "source": "msq"}
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://39.106.169.21:6161"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 缺任一指纹头都会被服务端当未登录拒掉
HEADER_BASE = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
    "Referer": BASE + "/",
    "Origin": BASE,
    "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

_cache: dict[tuple, tuple[float, dict]] = {}
_clients: dict[tuple, "_Client"] = {}
_lock = threading.Lock()
_down_until = 0.0  # 上游挂了就别一遍遍打（熔断），过一会再试


def _up() -> bool:
    return time.time() >= _down_until


def _trip(sec: int = 60):
    global _down_until
    _down_until = time.time() + sec


class _Client:
    """一个账号一个实例，token 内置自愈"""

    def __init__(self, user: str, pwd: str):
        self.user = user
        self.pwd = pwd
        self.token = ""
        self.fails = 0
        self.last_call = 0.0
        self.min_interval = 2.5

    def headers(self) -> dict:
        h = dict(HEADER_BASE)
        if self.token:
            h["Cookie"] = f"user_token={self.token}"
        return h

    @staticmethod
    def _post_json(url: str, payload: dict, headers: dict, timeout: float):
        data = json.dumps(payload).encode("utf-8")
        h = dict(headers)
        h["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=h, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read().decode("utf-8", "replace")

    @staticmethod
    def _get_json(url: str, headers: dict, timeout: float):
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")

    def login(self, force: bool = False) -> str:
        if self.token and not force:
            return self.token
        if self.fails:
            time.sleep(min(15 * (2 ** (self.fails - 1)), 20))
        try:
            st, hdrs, body = self._post_json(
                f"{BASE}/api/user/login",
                {"username": self.user, "password": self.pwd},
                self.headers(), 20)
            if st == 200:
                d = json.loads(body or "{}")
                tok = ""
                for sc in hdrs.get_all("Set-Cookie") or []:
                    m = re.search(r"user_token=([A-Za-z0-9_\-]+)", sc or "")
                    if m:
                        tok = m.group(1)
                        break
                if d.get("ok") and tok:
                    self.token = tok
                    self.fails = 0
                    return tok
        except Exception:
            pass
        self.fails += 1
        self.token = ""
        return ""

    def get(self, path: str, timeout: float = 20):
        if not self.token:
            self.login()
        if not self.token:
            return None
        try:
            st, body = self._get_json(BASE + path, self.headers(), timeout)
            if st != 200:
                return None
            return json.loads(body or "null")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                if self.login(force=True):
                    try:
                        st, body = self._get_json(BASE + path, self.headers(), timeout)
                        if st == 200:
                            return json.loads(body or "null")
                    except Exception:
                        return None
            return None
        except Exception:
            return None

    def throttle(self):
        gap = time.time() - self.last_call
        if gap < self.min_interval:
            time.sleep(self.min_interval - gap)
        self.last_call = time.time()


def _client(user: str, pwd: str) -> _Client:
    key = (user, pwd)
    with _lock:
        c = _clients.get(key)
        if c is None:
            c = _Client(user, pwd)
            _clients[key] = c
        return c


def _ep_of(season: str):
    m = re.search(r"[Ee](\d{1,4})", season or "")
    return int(m.group(1)) if m else None


def _match_ep(item: dict, ep: int | None) -> bool:
    if ep is None:
        return True
    # 只认 filename 里的 SxxEyy 这种写法，不能被哈希/码率里的 e2 误伤
    link = item.get("link") or ""
    fn = link.split("|")[2] if link.startswith("ed2k://") and link.count("|") >= 4 else link
    return bool(re.search(rf"(?i)(?:^|[^0-9a-z])S\d{{1,2}}[._ ]?E0*{ep}(?!\d)", fn or item.get("title") or ""))


def _dedupe_check(picked: list[dict]) -> list[dict]:
    """上游数据里有一批坏条目：多个不同集共用同一个 ed2k hash+size。发现就丢掉。"""
    hs = {}
    for it in picked:
        link = it.get("link") or ""
        if link.startswith("ed2k://") and link.count("|") >= 5:
            parts = link.split("|")
            hs.setdefault(parts[4].lower(), []).append(it)
    if not hs:
        return picked
    if len(hs) == 1 and len(picked) >= 2:
        return []  # 全是一样的 hash -> 上游脏数据
    # 同 hash 出现在多个条目上（不同文件名）-> 这组全是假数据，剔除；只信 hash 唯一的条目
    bad = set()
    for h, group in hs.items():
        names = set((g.get("link") or "").split("|")[2].strip().lower() for g in group)
        if len(group) > 1 and len(names) > 1:
            bad.add(h)
    if bad:
        picked = [it for it in picked
                  if (it.get("link") or "").count("|") < 5
                  or (it.get("link") or "").split("|")[4].lower() not in bad]
    return picked
    return picked


def _match_title(item: dict, title: str) -> bool:
    """防上游 q 搜索被污染：条目至少要跟片名沾边"""
    t = re.sub(r"\s+", "", title or "")
    if not t:
        return True
    name = re.sub(r"\s+", "", (item.get("link") or "") + " " + (item.get("title") or ""))
    return t[:4] in name


def _score(item: dict) -> int:
    q = (item.get("quality") or "").lower()
    s = 0
    if "2160" in q or "4k" in q:
        s += 100
    if "1080" in q:
        s += 50
    if "hdr" in q:
        s += 10
    if (item.get("link") or "").startswith("ed2k://"):
        s += 5
    return s


def _bucket(items: list[dict]):
    share, ed2k, magnet = [], [], []
    for it in items:
        link = (it.get("link") or "").strip()
        if not link:
            continue
        if link.startswith("ed2k://"):
            ed2k.append(link)
        elif link.startswith("magnet:"):
            magnet.append(link)
        elif link.startswith("http"):
            share.append(link)
    return share, ed2k, magnet


def lookup(title: str, season: str = "", user: str = "", pwd: str = "",
           max_links: int = 5, ttl: int = 1800) -> dict | None:
    """按片名搜索，返回与 telegraph.resolve 同形状的结果；无结果返回 None"""
    if not (title and user and pwd):
        return None
    ep = _ep_of(season)
    ck = (title.strip().casefold(), ep, user)
    now = time.time()
    hit = _cache.get(ck)
    if hit and (now - hit[0]) < ttl:
        return hit[1] or None

    cl = _client(user, pwd)
    cl.throttle()
    d = cl.get("/api/user/resources/1?q=" + urllib.parse.quote(title))
    items = (d or {}).get("data", []) or []
    items = [it for it in items if _match_title(it, title)]
    if not items:
        _cache[ck] = (now, None)
        return None

    picked = [it for it in items if _match_ep(it, ep)] if ep else items
    if not picked:
        picked = items
    picked = sorted(picked, key=_score, reverse=True)[:max_links]
    picked = _dedupe_check(picked)

    share, ed2k, magnet = _bucket(picked)
    total = len(share) + len(ed2k) + len(magnet)
    if not total:
        _cache[ck] = (now, None)
        return None
    res = {
        "share_links": share,
        "ed2k": ed2k,
        "magnet": magnet,
        "total": total,
        "url": None,
        "source": "msq",
    }
    _cache[ck] = (now, res)
    return res


def lookup_by_tmdb(tmdb_id: str, season: str = "", user: str = "", pwd: str = "",
                   max_links: int = 5, ttl: int = 1800) -> dict | None:
    """走 /api/user/resources/<tmdb_id> 按 TMDB 编号直接拿链接（不走被污染的全站 q 搜索）"""
    tid = str(tmdb_id or "").strip()
    if not (tid and user and pwd):
        return None
    ep = _ep_of(season)
    ck = ("__tmdb__", tid, ep, user)
    now = time.time()
    hit = _cache.get(ck)
    if hit and (now - hit[0]) < ttl:
        return hit[1] or None

    cl = _client(user, pwd)
    cl.throttle()
    d = cl.get("/api/user/resources/" + urllib.parse.quote(tid))
    items = (d or {}).get("data", []) or []
    if not items:
        _cache[ck] = (now, None)
        return None

    picked = [it for it in items if _match_ep(it, ep)] if ep else items
    if not picked:
        picked = items
    picked = sorted(picked, key=_score, reverse=True)[:max_links]
    picked = _dedupe_check(picked)

    share, ed2k, magnet = _bucket(picked)
    total = len(share) + len(ed2k) + len(magnet)
    if not total:
        _cache[ck] = (now, None)
        return None
    res = {
        "share_links": share,
        "ed2k": ed2k,
        "magnet": magnet,
        "total": total,
        "url": None,
        "source": "msq",
    }
    _cache[ck] = (now, res)
    return res


def probe(user: str, pwd: str) -> dict:
    """配置页「测试账号」：验证登录 + 搜索是否可用"""
    if not (user and pwd):
        return {"ok": False, "error": "未填写账号或密码"}
    cl = _client(user, pwd)
    tok = cl.login(force=True)
    if not tok:
        return {"ok": False, "error": "登录失败（账号密码错误或接口不可达）"}
    me = cl.get("/api/user/me")
    credits = (me or {}).get("user", {}).get("credits")
    r = lookup("庆余年", "S01E01", user, pwd, max_links=3, ttl=0)
    return {
        "ok": True,
        "credits": credits,
        "search_ok": bool(r),
        "sample": r["total"] if r else 0,
    }


def search_items(keyword: str, user: str = "", pwd: str = "", ttl: int = 30) -> dict:
    """页面「搜索」页：全站关键字搜索，返回原始条目（含 title/type/size/quality/.../link）"""
    kw = (keyword or "").strip()
    if not (kw and user and pwd):
        return {"ok": False, "count": 0, "data": [], "error": "没配 MediaScout 账号（去配置页填）"}
    ck = ("__search__", kw.casefold(), user)
    now = time.time()
    hit = _cache.get(ck)
    if hit and (now - hit[0]) < ttl:
        return hit[1] or {"ok": True, "count": 0, "data": []}
    if not _up():
        return {"ok": False, "count": 0, "data": [],
                "error": "上游 MediaScout 暂时没响应，稍等再试"}
    cl = _client(user, pwd)
    cl.throttle()
    d = None
    for attempt in range(3):
        d = cl.get("/api/user/resources/1?q=" + urllib.parse.quote(kw))
        if isinstance(d, dict):
            break
        _trip(60)
        time.sleep(1.5)
    if not isinstance(d, dict):
        return {"ok": False, "count": 0, "data": [],
                "error": "上游 MediaScout 无响应（39.106.169.21:6161 连上就断），稍等再试"}
    items = d.get("data") or []
    res = {
        "ok": True,
        "count": len(items),
        "data": items,
        "unlocked": d.get("unlocked"),
        "cost": d.get("cost"),
    }
    _cache[ck] = (now, res)
    return res
