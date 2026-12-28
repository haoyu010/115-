# -*- coding: utf-8 -*-
"""
Telegraph 公开资源页解析（零会员拿 115/ED2K）

该体系给每部片子建 telegra.ph 页，slug = <片名>-<MM-DD>（同日同片名再建 -2/-3）
页面正文直接放 115 分享链接 / ED2K。页面日期常比频道发布早 1 天，故试 date / -1 / +1。
"""
import datetime
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SHARE_HOSTS = ("115cdn.com", "115.com", "pan.quark.cn", "alipan.com",
               "www.aliyundrive.com", "cloud.189.cn", "123pan.com", "pan.baidu.com")

# ---------- 通用资源链接提取（不依赖 telegra.ph，任何频道正文都能用） ----------
ED2K_RE = re.compile(r"ed2k://\|file\|[^\r\n|]{1,320}\|\d+\|[0-9A-Fa-f]{32}(?:\|/|\|h=[A-Z0-9]+\|/)")
MAGNET_RE = re.compile(r"magnet:\?[^\s<>\"')\]]{10,2000}")
SHARE_RE = re.compile(
    r"https?://(?:115cdn\.com|115\.com|pan\.quark\.cn|alipan\.com|www\.aliyundrive\.com"
    r"|cloud\.189\.cn|123pan\.com|pan\.baidu\.com)/[^\s<>\"')]+")
# 网盘提取码：紧跟链接的 4 位码
PWD_RE = re.compile(r"(?:提取码|密码|访问码)[:：\s]*([A-Za-z0-9]{4})")


def extract_links(text):
    """从任意文本里抽资源链接，返回去重结果"""
    t = text or ""
    ed2k = list(dict.fromkeys(ED2K_RE.findall(t)))
    magnet = list(dict.fromkeys(MAGNET_RE.findall(t)))
    share = list(dict.fromkeys(SHARE_RE.findall(t)))
    return {
        "share_links": share,
        "ed2k": ed2k,
        "magnet": magnet,
        "total": len(share) + len(ed2k) + len(magnet),
        "source": "inline",
        "url": None,
    }


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "ignore")


def slugify(title):
    s = re.sub(r"\s+", "-", (title or "").strip())
    s = re.sub(r"[^\w\u4e00-\u9fff\-\.]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def shift(date_mmdd, days):
    mm, dd = date_mmdd.split("-")
    yr = datetime.date.today().year
    try:
        dt = datetime.date(yr, int(mm), int(dd)) + datetime.timedelta(days=days)
    except ValueError:
        dt = datetime.date(2024, int(mm), int(dd)) + datetime.timedelta(days=days)
    return dt.strftime("%m-%d")


_RES_RE = re.compile(r"(\d{3,4})\s*[pP]")


def _res_of(text):
    m = _RES_RE.search(text or "")
    return m.group(1) if m else None


def _size_mb(text):
    m = re.search(r"([\d.]+)\s*(GB|MB)", text or "", re.I)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v * 1024 if m.group(2).upper() == "GB" else v


def page_ok(r, quality="", size=""):
    """兜底资源页校验，防止拿到前一天的旧页/对不上号的合集页：
      1) 页面写了画质 → 分辨率必须跟消息的「质量」一致（2160P/1080P...）
      2) 页面只有 1 个文件 → 文件大小要跟消息的「大小」差不多
      3) 老模板页（没 文件/画质 字段）只能按新鲜度判：页面创建超过 24h 当旧页扔掉
    """
    if not r:
        return False
    page_q = _res_of(r.get("quality") or "")
    msg_q = _res_of(quality or "")
    if page_q and msg_q and page_q != msg_q:
        return False
    files = r.get("files") or ""
    m = re.match(r"\s*(\d+)\s*个", files)
    if m and m.group(1) == "1":
        a, b = _size_mb(files), _size_mb(size)
        if a and b and abs(a - b) > max(200.0, a * 0.25):
            return False
    if not (r.get("files") or r.get("quality")):
        dt = r.get("dt")
        if dt and (time.time() - dt) > 24 * 3600:
            return False
    return True


def _probe(base, date, depth=3):
    for k in range(1, depth + 1):
        slug = f"{base}-{date}" if k == 1 else f"{base}-{date}-{k}"
        url = "https://telegra.ph/" + urllib.parse.quote(slug, safe="-._~")
        try:
            code, html = _get(url)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            return None
        except Exception:
            return None
        if code == 200 and "tl_article_content" in html:
            links = re.findall(
                r'href="(https?://(?:' + "|".join(h.replace(".", r"\.") for h in SHARE_HOSTS) + r')/[^"]+)"',
                html)
            ed2k = re.findall(r'(ed2k://\|file\|[^<>"\s]+)', html)
            tt = re.search(r"<title>(.*?)</title>", html)
            body = re.sub(r"<[^>]+>", " ", html)
            size = re.search(r"文件：([^<]+)", body)
            dtt = re.search(r'"datetime":\s*(\d+)', html)
            qual = re.search(r"画质：\s*(\d{3,4}[pP])", body)
            return {
                "url": url,
                "slug": slug,
                "page_title": tt.group(1) if tt else "",
                "share_links": list(dict.fromkeys(links)),
                "ed2k": list(dict.fromkeys(ed2k)),
                "files": size.group(1).strip() if size else None,
                "quality": qual.group(1) if qual else None,
                "dt": int(dtt.group(1)) if dtt else None,
            }
    return None


def try_page(title, date_mmdd, quality="", size=""):
    base = slugify(title)
    if not base or not date_mmdd:
        return None
    for d in (date_mmdd, shift(date_mmdd, -1), shift(date_mmdd, 1)):
        r = _probe(base, d)
        if not r:
            continue
        if page_ok(r, quality, size):
            return r
    return None


def links_block(r):
    if not r:
        return ""
    parts = []
    for u in r.get("share_links", []):
        pw = re.search(r"password=([A-Za-z0-9]+)", u)
        parts.append(f"📥 网盘分享：{u}" + (f"（提取码 {pw.group(1)}）" if pw else ""))
    for e in r.get("ed2k", [])[:5]:
        parts.append(f"🧲 ED2K：{e}")
    for e in r.get("magnet", [])[:3]:
        parts.append(f"🧲 磁力：{e}")
    n_more = max(0, len(r.get("ed2k", [])) - 5) + max(0, len(r.get("magnet", [])) - 3)
    if n_more:
        parts.append(f"🧲 其余 {n_more} 条见资源页")
    if r.get("url"):
        parts.append(f"📄 资源页：{r['url']}")
    return "\n".join(parts)
