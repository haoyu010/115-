# -*- coding: utf-8 -*-
"""
115 ed2k 全网搜索：ED2K 是内容寻址的，同一个文件在全网只有一个 MD4 hash。
所以只要用「片名 + 集数」在全网搜到同名文件，拿到的 ed2k 链接
和频道会员墙后面那条是同一个 —— 不需要会员。

依赖：一个已登录的 115 Cookie（webapi 搜索接口要鉴权）。
"""
import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

ED2K_RE = re.compile(r"ed2k://\|file\|[^\r\n|]{1,320}\|\d+\|[0-9A-Fa-f]{32}(?:\|/|\|h=[A-Z0-9]+\|/)")
SIZE_RE = re.compile(r"\|(\d+)\|")

ENDPOINTS = [
    "https://webapi.115.com/search/ed2k?search_value={kw}&keyword={kw}&page={p}&limit=30",
    "https://115.com/?ct=search&ac=ed2k&keyword={kw}&page={p}",
    "https://webapi.115.com/search/ed2k?keyword={kw}&page={p}",
]


def _get(url, cookie, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Cookie": cookie,
        "Referer": "https://115.com/",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    })
    r = urllib.request.urlopen(req, timeout=timeout)
    return r.status, r.read().decode("utf-8", "replace")


def _size_of(link, default=None):
    m = SIZE_RE.search(link)
    return int(m.group(1)) if m else default


def search(keyword, cookie, page=1):
    if not cookie:
        return {"ok": False, "error": "未配置 115 Cookie（配置页填写）", "ed2k": []}
    last_err = None
    for tpl in ENDPOINTS:
        url = tpl.format(kw=urllib.parse.quote(keyword), p=page)
        try:
            st, body = _get(url, cookie)
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:80]}"
            continue
        links = list(dict.fromkeys(ED2K_RE.findall(body)))
        if not links:
            try:
                links = list(dict.fromkeys(ED2K_RE.findall(json.dumps(json.loads(body), ensure_ascii=False))))
            except Exception:
                pass
        if links:
            return {"ok": True, "count": len(links), "ed2k": links, "via": url}
        # 接口返回了但内容里没有 ed2k，可能是未登录
        if '"state"' in body and "false" in body[:200].lower() and "login" in body.lower():
            last_err = "115 Cookie 已失效（需要重新登录 115 后复制 Cookie）"
    return {"ok": False, "error": last_err or "未搜到 ed2k（该片可能还没被 ed2k 索引）", "ed2k": []}


def pick(links, season=None, min_size=200 * 1024 * 1024):
    """按集数 + 体积筛出可信条目"""
    out = []
    ep = None
    if season:
        m = re.search(r"E(\d+)", season.upper())
        if m:
            ep = f"E{int(m.group(1)):02d}"
    for l in links:
        name = urllib.parse.unquote(l.split("|")[2]) if l.count("|") >= 3 else l
        if min_size and (_size_of(l) or 0) < min_size:
            continue
        if ep:
            norm = re.sub(r"[.\s\-_]", "", name.upper())
            if ep not in norm and f"E{int(ep[1:])}" not in norm:
                continue
        out.append({"ed2k": l, "name": name, "size": _size_of(l)})
    out.sort(key=lambda x: -(x["size"] or 0))
    return out
