# -*- coding: utf-8 -*-
"""MediaScout 资源搜索：按片名拿明文直链

解决的问题：频道正文里的链接被 `🔒 链接已隐藏` 挡住，资源页经常没写。
MediaScout 的 q 搜索接口返回全站链接，不校验 unlocked、不扣积分。

  GET /api/user/resources/1?q=<片名>

返回结构对齐 telegraph.resolve()：
  {"share_links": [...], "ed2k": [...], "magnet": [...], "total": n, "url": None, "source": "msq"}
"""
from __future__ import annotations

import re
import threading
import time
import urllib.parse

import httpx

BASE = "http://39.106.169.21:6161"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 缺任一指纹头都会被服务端当未登录拒掉
HEADER_BASE = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": BASE + "/",
    "Origin": BASE,
    "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

_cache: dict[tuple, tuple[float, dict]] = {}
_clients: dict[tuple, "_Client"] = {}
_lock = threading.Lock()


class _Client:
    """一个账号对应一个实例，token 内置自愈"""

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

    def login(self, force: bool = False) -> str:
        if self.token and not force:
            return self.token
        if self.fails:
            time.sleep(min(15 * (2 ** (self.fails - 1)), 20))
        try:
            with httpx.Client(timeout=20, follow_redirects=True,
                              headers=self.headers()) as c:
                r = c.post(f"{BASE}/api/user/login",
                           json={"username": self.user, "password": self.pwd})
                if r.status_code == 200:
                    d = r.json()
                    tok = c.cookies.get("user_token") or r.cookies.get("user_token")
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
            with httpx.Client(timeout=timeout, follow_redirects=True,
                              headers=self.headers()) as c:
                r = c.get(BASE + path)
                if r.status_code == 401:
                    if self.login(force=True):
                        with httpx.Client(timeout=timeout, follow_redirects=True,
                                          headers=self.headers()) as c2:
                            r = c2.get(BASE + path)
                if r.status_code != 200:
                    return None
                return r.json()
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
    name = (item.get("link") or "") + " " + (item.get("title") or "")
    pat = re.compile(rf"[Ee]0*{ep}(?!\d)")
    return bool(pat.search(name))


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
    if not items:
        _cache[ck] = (now, None)
        return None

    picked = [it for it in items if _match_ep(it, ep)] if ep else items
    if not picked:
        picked = items
    picked = sorted(picked, key=_score, reverse=True)[:max_links]

    share, ed2k, magnet = _bucket(picked)
    if not (share or ed2k or magnet):
        _cache[ck] = (now, None)
        return None
    res = {
        "share_links": share,
        "ed2k": ed2k,
        "magnet": magnet,
        "total": len(share) + len(ed2k) + len(magnet),
        "url": None,
        "source": "msq",
    }
    _cache[ck] = (now, res)
    return res


def probe(user: str, pwd: str) -> dict:
    """配置页「测试」用：验证账号能否登录并搜索"""
    if not (user and pwd):
        return {"ok": False, "error": "未填写账号或密码"}
    cl = _client(user, pwd)
    tok = cl.login(force=True)
    if not tok:
        return {"ok": False, "error": "登录失败（账号密码错误或接口不可达）"}
    d = cl.get("/api/user/me")
    credits = d.get("user", {}).get("credits") if d else None
    r = lookup("庆余年", "S01E01", user, pwd, max_links=3, ttl=0)
    return {
        "ok": True,
        "credits": credits,
        "search_ok": bool(r),
        "sample": r["total"] if r else 0,
    }
