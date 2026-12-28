# -*- coding: utf-8 -*-
"""
镜像引擎：Telethon userbot
  · live   实时监听源频道，新消息立刻搬
  · backfill 历史回填（可限量）
  · retry  之前没解析出链接的补链（edit 原消息）
链接来源：telegra.ph 公开资源页，不需要任何会员。
"""
import asyncio
import os
import re
import time
from collections import deque

from telethon import TelegramClient, events
from telethon.errors import (FloodWaitError, PhoneCodeInvalidError, PhoneCodeExpiredError,
                             SessionPasswordNeededError)

from . import ed2ksearch, msapi, telegraph
from .config import DATA_DIR

SEND_TEXT_MAX = 4000
CAPTION_MAX = 1000


_TAGS = {"inline": "正文直链", "msq": "msq直链", "ed2ksearch": "ed2k全网搜"}


def _tag_of(r):
    """链接来源标签，用于日志"""
    if not r:
        return "无"
    return _TAGS.get(r.get("source"), "资源页")


def parse_meta(text):
    t = text or ""
    m = re.search(r"影视：\s*([^\n｜]+)", t)
    raw_title = m.group(1).strip() if m else None
    title = re.split(r"[（(]", raw_title)[0].strip() if raw_title else None
    season = re.search(r"季集：\s*([^\n｜]+)", t)
    quality = re.search(r"质量：\s*([^\n｜]+)", t)
    size = re.search(r"大小：\s*([^\n｜]+)", t)
    tmdb = re.search(r"ID[：:]\s*(\d+)", t)
    return {
        "title": title,
        "raw_title": raw_title,
        "season": season.group(1).strip() if season else None,
        "quality": quality.group(1).strip() if quality else None,
        "size": size.group(1).strip() if size else None,
        "tmdb_id": tmdb.group(1).strip() if tmdb else None,
    }


class Engine:
    def __init__(self, cfg, store):
        self.cfg = cfg
        self.store = store
        self.session_path = os.path.join(DATA_DIR, "bot")
        self.client = None
        self._lock = asyncio.Lock()
        self.logs = deque(maxlen=800)
        self._log_id = 0
        self.live = False
        self._live_task = None
        self._poll_task = None
        self._live_ents = []
        self._back_task = None
        self._retry_lock = asyncio.Lock()
        self._inflight = set()
        self.live_since = None
        self.last_poll_at = None
        self.live_count = 0
        self.progress = {"running": False, "phase": "", "done": 0, "total": 0, "hits": 0, "miss": 0}
        self._cache = {}
        self._bg = set()
        self._phash = None
        self._phone = None
        self.last_error = None

    # ---------- 日志 ----------
    def log(self, msg):
        self._log_id += 1
        self.logs.append({"id": self._log_id, "t": time.strftime("%H:%M:%S"), "m": str(msg)})
        try:
            print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
        except Exception:
            pass

    def get_logs(self, after=0):
        return [x for x in self.logs if x["id"] > after]

    # ---------- 连接 ----------
    async def client_get(self):
        async with self._lock:
            if self.client is not None and self.client.is_connected():
                return self.client
            c = self.cfg.raw()
            if not c.get("api_id") or not c.get("api_hash"):
                raise RuntimeError("尚未填写 api_id / api_hash")
            self.client = TelegramClient(self.session_path, int(c["api_id"]), str(c["api_hash"]))
            await self.client.connect()
            self.log("已连接 Telegram DC")
            return self.client

    async def is_authorized(self):
        try:
            c = await self.client_get()
            return bool(await c.is_user_authorized())
        except Exception as e:
            self.last_error = str(e)
            return False

    async def me(self):
        try:
            c = await self.client_get()
            if not await c.is_user_authorized():
                return None
            u = await c.get_me()
            return {"id": u.id, "username": u.username, "name": u.first_name, "phone": u.phone}
        except Exception:
            return None

    async def send_code(self, phone):
        c = await self.client_get()
        sent = await c.send_code_request(phone)
        self._phash = sent.phone_code_hash
        self._phone = phone
        self.cfg.update({"phone": phone})
        kind = type(sent.type).__name__
        self.log(f"验证码已发送（{kind}）→ {phone}")
        return {"type": kind, "hash": sent.phone_code_hash}

    async def verify(self, code, password=None):
        c = await self.client_get()
        if not self._phone or not self._phash:
            raise RuntimeError("先发送验证码")
        try:
            await c.sign_in(phone=self._phone, code=code, phone_code_hash=self._phash)
        except SessionPasswordNeededError:
            if not password:
                raise RuntimeError("NEED_2FA")
            await c.sign_in(password=password)
        except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
            raise RuntimeError(f"验证码被拒绝：{e}")
        u = await c.get_me()
        self.log(f"登录成功 {u.id} @{u.username}")
        return {"id": u.id, "username": u.username, "name": u.first_name}

    # ---------- 镜像 ----------
    def _build_text(self, text, block):
        c = self.cfg.raw()
        mark = c.get("strip_mark") or ""
        lines = [ln for ln in (text or "").split("\n") if not mark or mark not in ln]
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip())
        out = f"{body}\n\n━━━━━━━━━━━━━━\n{block}" if block else body
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
        return out[:SEND_TEXT_MAX]

    async def handle(self, msg, dry=False):
        c = self.cfg.raw()
        chat = getattr(msg, "chat", None)
        src = getattr(chat, "username", None) or str(getattr(msg, "chat_id", "?"))
        dedup_key = (src, msg.id)
        if dedup_key in self._inflight or self.store.seen(src, msg.id):
            return "skip"
        self._inflight.add(dedup_key)
        try:
            return await self._handle_inner(msg, c, src, dry=dry)
        finally:
            self._inflight.discard(dedup_key)

    async def _handle_inner(self, msg, c, src, dry=False):
        text = msg.message or ""
        meta = parse_meta(text)
        date_mmdd = msg.date.strftime("%m-%d")

        r = None
        inline = telegraph.extract_links(text)
        if inline["total"]:
            r = inline
        elif c.get("resolve_links") and meta["title"]:
            # 1) MediaScout q 搜索优先：返回明文直链，不扣积分、不校验是否已解锁
            if c.get("ms_enabled", True) and c.get("ms_user") and c.get("ms_pass"):
                try:
                    # 优先用消息里的 TMDB ID 走 /api/user/resources/<id>（全站 q 搜索被污染了）
                    if meta.get("tmdb_id"):
                        r = await asyncio.to_thread(
                            msapi.lookup_by_tmdb, meta["tmdb_id"], meta["season"],
                            c["ms_user"], c["ms_pass"], int(c.get("ms_max_links") or 5))
                        if r:
                            self.log(f"msq(TMDB {meta['tmdb_id']}) 命中 {r['total']} 条：{meta['title']} {meta['season']}")
                    if not r:
                        r = await asyncio.to_thread(
                            msapi.lookup, meta["title"], meta["season"],
                            c["ms_user"], c["ms_pass"], int(c.get("ms_max_links") or 5))
                        if r:
                            self.log(f"msq 命中 {r['total']} 条：{meta['title']} {meta['season']}")
                except Exception as e:
                    self.log(f"msq 异常 {type(e).__name__}: {e}")
            # 2) 资源页兜底
            if not r:
                key = (meta["title"], date_mmdd, meta.get("quality") or "", meta.get("size") or "")
                if key in self._cache:
                    r = self._cache[key]
                else:
                    r = await asyncio.to_thread(
                        telegraph.try_page, meta["title"], date_mmdd,
                        meta.get("quality") or "", meta.get("size") or "")
                    if r:
                        self._cache[key] = r
            # 3) 115 ed2k 全网搜索兜底（内容寻址，同一文件同一 hash）
            if not (r and (r.get("share_links") or r.get("ed2k"))) and c.get("ed2k_cookie"):
                try:
                    res = await asyncio.to_thread(ed2ksearch.search, meta["title"], c["ed2k_cookie"])
                    picked = ed2ksearch.pick(res.get("ed2k", []), meta["season"])
                    if picked:
                        r = {"share_links": [], "ed2k": [p["ed2k"] for p in picked[:5]],
                             "magnet": [], "total": len(picked), "url": None, "source": "ed2ksearch"}
                        self.log(f"ed2k 全网搜命中 {len(picked)} 条：{meta['title']} {meta['season']}")
                except Exception as e:
                    self.log(f"ed2k 搜索异常 {type(e).__name__}: {e}")
        has_links = bool(r and (r.get("share_links") or r.get("ed2k") or r.get("magnet")))
        # 正文自带链接时不再重复追加
        block = "" if (r and r.get("source") == "inline") else telegraph.links_block(r)
        out = self._build_text(text, block)

        if dry:
            src_tag = _tag_of(r) if has_links else "无"
            self.log(f"[dry] {src}/{msg.id} {meta['title']} {date_mmdd} -> {'HIT(' + src_tag + ')' if has_links else 'MISS'}")
            return "dry"

        target = c.get("target")
        if not target:
            raise RuntimeError("尚未设置目标频道")

        try:
            if c.get("with_photo") and msg.photo is not None and len(out) <= CAPTION_MAX:
                sent = await self.client.send_file(target, msg.photo, caption=out)
            else:
                sent = await self.client.send_message(target, out, link_preview=bool(block))
        except FloodWaitError as e:
            self.log(f"floodwait {e.seconds}s，等待")
            await asyncio.sleep(min(e.seconds + 3, 300))
            return "flood"
        except Exception as e:
            self.log(f"发送失败 {src}/{msg.id}: {type(e).__name__}: {e}")
            self.store.add({"src": src, "src_msg": msg.id, "title": meta["title"], "date": date_mmdd,
                            "season": meta["season"], "quality": meta["quality"], "size": meta["size"],
                            "links": [], "page": None, "status": f"send_error:{type(e).__name__}"})
            return "error"

        self.store.add({
            "src": src, "src_msg": msg.id, "dst_msg": sent.id, "title": meta["title"], "date": date_mmdd,
            "season": meta["season"], "quality": meta["quality"], "size": meta["size"],
            "links": ((r.get("share_links") or []) + (r.get("ed2k") or []) + (r.get("magnet") or [])) if r else [],
            "page": (r or {}).get("url"),
            "status": "hit" if has_links else "no_links",
        })
        src_tag = _tag_of(r) if has_links else "·无链接"
        self.log(f"镜像 {src}/{msg.id} -> {target}/{sent.id} {src_tag}")
        if not has_links and meta.get("tmdb_id"):
            # 上游数据可能晚几分钟才上架：别急着放弃，隔一会儿自己再补一轮
            t = asyncio.create_task(self._deferred_retry(src, msg.id))
            self._bg.add(t)
            t.add_done_callback(self._bg.discard)
        await asyncio.sleep(float(c.get("delay") or 2.5))
        return "hit" if has_links else "miss"

    # ---------- 任务 ----------
    async def backfill(self, limit=100):
        if self.progress["running"]:
            raise RuntimeError("已有任务在跑")
        c = await self.client_get()
        if not await c.is_user_authorized():
            raise RuntimeError("未登录")
        self.progress.update({"running": True, "phase": "回填", "done": 0, "total": 0, "hits": 0, "miss": 0})
        srcs = self.cfg.raw().get("sources") or []
        try:
            ents = []
            for s in srcs:
                try:
                    ents.append(await c.get_entity(s))
                    self.log(f"源频道就绪：{s}")
                except Exception as e:
                    self.log(f"源频道 {s} 解析失败：{e}")
            self.progress["total"] = limit * max(1, len(ents))
            for ent in ents:
                msgs = await c.get_messages(ent, limit=limit)
                for m in reversed(msgs):
                    if not (m.message or m.media):
                        continue
                    r = await self.handle(m)
                    self.progress["done"] += 1
                    if r in ("hit", "dry"):
                        self.progress["hits"] += 1
                    elif r == "miss":
                        self.progress["miss"] += 1
        finally:
            self.progress["running"] = False
            self.progress["phase"] = "完成"
            self.log(f"回填结束 done={self.progress['done']} hits={self.progress['hits']}")

    async def _retry_row(self, c, target, row):
        title, date = row.get("title"), row.get("date")
        cfg_raw = self.cfg.raw()
        r = None
        tmdb_id = None
        # 1) 先回源消息看正文自带链接
        try:
            m0 = await c.get_messages(row["src"], ids=row["src_msg"])
            if m0:
                tmdb_id = parse_meta(m0.message or "").get("tmdb_id")
                inline = telegraph.extract_links(m0.message or "")
                if inline["total"]:
                    self.store.set_status(row["src"], row["src_msg"], "hit",
                                          inline["share_links"] + inline["ed2k"] + inline["magnet"])
                    self.log(f"补链(正文) {row['src']}/{row['src_msg']} +{inline['total']} 条")
                    return True
        except Exception:
            pass
        if not title:
            return False
        # 2) MediaScout q 搜索优先（明文直链，不扣积分）
        if cfg_raw.get("ms_enabled", True) and cfg_raw.get("ms_user") and cfg_raw.get("ms_pass"):
            try:
                if tmdb_id:
                    r = await asyncio.to_thread(
                        msapi.lookup_by_tmdb, tmdb_id, row.get("season") or "",
                        cfg_raw["ms_user"], cfg_raw["ms_pass"],
                        int(cfg_raw.get("ms_max_links") or 5))
                    if r:
                        self.log(f"补链 msq(TMDB {tmdb_id}) 命中 {r['total']} 条：{title} {row.get('season') or ''}")
                if not r:
                    r = await asyncio.to_thread(
                        msapi.lookup, title, row.get("season") or "",
                        cfg_raw["ms_user"], cfg_raw["ms_pass"],
                        int(cfg_raw.get("ms_max_links") or 5))
                    if r:
                        self.log(f"补链 msq 命中 {r['total']} 条：{title} {row.get('season') or ''}")
            except Exception as e:
                self.log(f"补链 msq 异常 {type(e).__name__}: {e}")
        # 3) 资源页兜底
        if not r:
            r = await asyncio.to_thread(
                telegraph.try_page, title, date,
                row.get("quality") or "", row.get("size") or "")
        # 4) 115 ed2k 全网搜索兜底
        if not (r and (r.get("share_links") or r.get("ed2k"))) and cfg_raw.get("ed2k_cookie"):
            try:
                res = await asyncio.to_thread(ed2ksearch.search, title, cfg_raw["ed2k_cookie"])
                picked = ed2ksearch.pick(res.get("ed2k", []), row.get("season"))
                if picked:
                    r = {"share_links": [], "ed2k": [p["ed2k"] for p in picked[:5]],
                         "magnet": [], "total": len(picked), "url": None, "source": "ed2ksearch"}
            except Exception as e:
                self.log(f"补链 ed2k 异常 {type(e).__name__}: {e}")
        if not r:
            return False
        block = telegraph.links_block(r)
        if not block:
            return False
        try:
            m = await c.get_messages(target, ids=row["dst_msg"])
            base = ((m.message if m else "") or "").split("\n━━━━━━━━━━━━━━\n")[0]
            new = self._build_text(base, block)
            await c.edit_message(target, row["dst_msg"], new, link_preview=bool(r.get("url")))
            self.store.set_status(
                row["src"], row["src_msg"], "hit",
                r.get("share_links", []) + r.get("ed2k", []) + r.get("magnet", []),
                page=r.get("url"),
            )
            tag = "ed2k全网搜" if r.get("source") == "ed2ksearch" else "资源页"
            self.log(f"补链({tag}) {row['src']}/{row['src_msg']} -> {r.get('url') or 'ed2k'}")
            return True
        except Exception as e:
            self.log(f"补链失败 {row['src']}/{row['src_msg']}: {e}")
            return False

    async def retry_one(self, rec_id):
        row = self.store.get_by_id(rec_id)
        if not row:
            raise RuntimeError("记录不存在")
        if not row.get("dst_msg"):
            raise RuntimeError("该记录尚未成功发送到目标频道，无法补链")
        c = await self.client_get()
        if not await c.is_user_authorized():
            raise RuntimeError("未登录")
        target = self.cfg.raw().get("target")
        if not target:
            raise RuntimeError("尚未设置目标频道")
        ok = await self._retry_row(c, target, row)
        return {"ok": ok, "id": rec_id}

    async def retry_missing(self, limit=200):
        if self._retry_lock.locked():
            self.log("补链任务已在运行，跳过本次触发")
            return 0
        async with self._retry_lock:
            c = await self.client_get()
            target = self.cfg.raw().get("target")
            rows = self.store.pending_retry(limit)
            self.log(f"补链任务：{len(rows)} 条")
            fixed = 0
            for row in rows:
                ok = await self._retry_row(c, target, row)
                if ok:
                    fixed += 1
                    await asyncio.sleep(float(self.cfg.raw().get("delay") or 2.5))
            self.log(f"补链完成 {fixed}/{len(rows)}")
            return fixed

    async def _deferred_retry(self, src, src_msg, delays=(300, 900, 1800)):
        """刚转发的 no_links：上游数据常晚几分钟到半小时才上架，隔一会儿自己再补一次。"""
        for d in delays:
            await asyncio.sleep(d)
            try:
                row = self.store.get_by_srcmsg(src, src_msg)
                if not row or row.get("status") != "no_links":
                    return
                ok = await self.retry_one(row["id"])
                if ok:
                    self.log(f"延迟补链成功 {src}/{src_msg}")
                    return
            except Exception as e:
                self.log(f"延迟补链异常 {src}/{src_msg}: {type(e).__name__}: {e}")

    async def _poll_loop(self):
        """定时轮询兜底：防止未加入公开频道或 Telethon 推送断连导致漏同步"""
        while self.live:
            interval = max(10, int(self.cfg.raw().get("poll_interval") or 20))
            try:
                c = await self.client_get()
                if await c.is_user_authorized():
                    if not self._live_ents:
                        srcs = self.cfg.raw().get("sources") or []
                        ents = []
                        for s in srcs:
                            try:
                                ents.append(await c.get_entity(s))
                            except Exception as e:
                                self.log(f"轮询解析源 {s} 失败：{e}")
                        self._live_ents = ents
                    for ent in list(self._live_ents):
                        if not self.live:
                            break
                        msgs = await c.get_messages(ent, limit=10)
                        for m in reversed(msgs):
                            if not (m.message or m.media):
                                continue
                            r = await self.handle(m)
                            if r in ("hit", "miss"):
                                self.live_count += 1
                    self.last_poll_at = time.strftime("%H:%M:%S")
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.last_error = str(e)
                self.log(f"轮询同步异常 {type(e).__name__}: {e}")
            await asyncio.sleep(interval)

    async def start_live(self):
        if self.live:
            raise RuntimeError("已在监听")
        c = await self.client_get()
        if not await c.is_user_authorized():
            raise RuntimeError("未登录")
        srcs = self.cfg.raw().get("sources") or []
        ents = []
        for s in srcs:
            try:
                ents.append(await c.get_entity(s))
            except Exception as e:
                self.log(f"源频道 {s} 解析失败：{e}")
        if not ents:
            raise RuntimeError("没有可用源频道")
        self._live_ents = ents

        async def _on(ev):
            try:
                r = await self.handle(ev.message)
                if r in ("hit", "miss"):
                    self.live_count += 1
            except Exception as e:
                self.log(f"处理异常: {type(e).__name__}: {e}")

        c.add_event_handler(_on, events.NewMessage(chats=ents))
        self._live_handler = _on
        self.live = True
        self.live_since = time.strftime("%Y-%m-%d %H:%M:%S")
        self._poll_task = asyncio.create_task(self._poll_loop())
        self.log(f"实时监听已启动（推送+轮询双保险）{[getattr(e,'username',None) or e.id for e in ents]}")
        return True

    async def auto_retry_loop(self, interval=None):
        """持续给「待补链」重试。资源页是延迟创建的，多轮重试能把漏掉的补回来。"""
        interval = interval or int(self.cfg.raw().get("retry_interval") or 1800)
        await asyncio.sleep(90)
        while True:
            try:
                c = await self.client_get()
                if await c.is_user_authorized() and self.cfg.raw().get("auto_retry", True):
                    n = await self.retry_missing(200)
                    if n:
                        self.log(f"自动补链 +{n} 条")
            except Exception as e:
                self.log(f"自动补链异常 {type(e).__name__}: {e}")
            await asyncio.sleep(interval)

    async def stop_live(self):
        if not self.live:
            return False
        self.live = False
        if self._poll_task:
            self._poll_task.cancel()
            self._poll_task = None
        try:
            self.client.remove_event_handler(self._live_handler)
        except Exception:
            pass
        self.log("实时监听已停止")
        return True

    def state(self):
        return {
            "live": self.live,
            "live_since": self.live_since,
            "last_poll_at": self.last_poll_at,
            "live_count": self.live_count,
            "retrying": self._retry_lock.locked(),
            "progress": self.progress,
            "connected": bool(self.client and self.client.is_connected()),
            "logs": self._log_id,
            "last_error": self.last_error,
        }
