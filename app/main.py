# -*- coding: utf-8 -*-
"""FastAPI 控制台"""
import asyncio
import hashlib
import hmac
import os
import platform
import time
from contextlib import asynccontextmanager

import telethon
from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import ed2ksearch, msapi
from .config import Config
from .engine import Engine
from .store import Store

DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
APP_USER = os.environ.get("APP_USER", "admin")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "admin123")
APP_VERSION = os.environ.get("APP_VERSION", "dev")
APP_BUILD = os.environ.get("APP_BUILD", "unknown")
STARTED_AT = time.strftime("%Y-%m-%d %H:%M:%S")
COOKIE = "tgm_auth"
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

cfg = Config()
store = Store()
engine = Engine(cfg, store)


def token():
    return hmac.new(b"tg-mirror", f"{APP_USER}:{APP_PASSWORD}".encode(), hashlib.sha256).hexdigest()


def authed(req: Request) -> bool:
    return req.cookies.get(COOKIE) == token()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await engine.client_get()
    except Exception as e:
        engine.log(f"启动连接失败（可稍后在页面配置）：{e}")
    retry_task = asyncio.create_task(engine.auto_retry_loop())
    if cfg.raw().get("auto_start"):
        try:
            await engine.start_live()
        except Exception as e:
            engine.log(f"自动启动监听失败：{e}")
    yield
    await engine.stop_live()
    retry_task.cancel()


app = FastAPI(title="TG Mirror", lifespan=lifespan)


@app.get("/api/health")
async def health():
    return {"ok": True, "version": APP_VERSION}


@app.get("/api/version")
async def version():
    return {
        "version": APP_VERSION,
        "build": APP_BUILD,
        "started_at": STARTED_AT,
        "python": platform.python_version(),
        "telethon": getattr(telethon, "__version__", "?"),
    }


@app.post("/api/ed2k/search")
async def ed2k_search(req: Request, body: dict = Body(...)):
    """115 ed2k 全网搜索兜底：内容寻址，同一文件全网同一 hash"""
    guard(req)
    kw = (body.get("keyword") or "").strip()
    if not kw:
        raise HTTPException(400, "keyword 必填")
    cookie = cfg.raw().get("ed2k_cookie") or ""
    res = await asyncio.to_thread(ed2ksearch.search, kw, cookie)
    picked = ed2ksearch.pick(res.get("ed2k", []), body.get("season"))
    return {
        "ok": bool(res.get("ok")),
        "error": res.get("error"),
        "raw_count": res.get("count", 0),
        "count": len(picked),
        "results": picked,
    }


@app.post("/api/ms/test")
async def ms_test(req: Request, body: dict = Body(default={})):
    """测试 MediaScout 账号能否登录 + q 搜索是否可用"""
    guard(req)
    c = cfg.raw()
    user = (body.get("user") or c.get("ms_user") or "").strip()
    pwd = (body.get("pass") or c.get("ms_pass") or "").strip()
    return await asyncio.to_thread(msapi.probe, user, pwd)


@app.post("/api/ms/search")
async def ms_search(req: Request, body: dict = Body(...)):
    """按片名直接搜，用于页面排查某部剧能不能拿到直链"""
    guard(req)
    kw = (body.get("keyword") or "").strip()
    if not kw:
        raise HTTPException(400, "keyword 必填")
    c = cfg.raw()
    r = await asyncio.to_thread(
        msapi.lookup, kw, body.get("season") or "",
        c.get("ms_user") or "", c.get("ms_pass") or "",
        int(c.get("ms_max_links") or 5), 0)
    if not r:
        return {"ok": False, "count": 0, "results": []}
    links = (r.get("share_links") or []) + (r.get("ed2k") or []) + (r.get("magnet") or [])
    return {"ok": True, "count": len(links), "results": links}


@app.get("/api/ms/global")
async def ms_global(req: Request, q: str = ""):
    """搜索页：MediaScout 全站关键字搜索，返回原始条目列表"""
    guard(req)
    kw = (q or "").strip()
    if not kw:
        return {"ok": True, "count": 0, "data": []}
    c = cfg.raw()
    return await asyncio.to_thread(
        msapi.search_items, kw,
        c.get("ms_user") or "", c.get("ms_pass") or "")


@app.post("/api/auth")
async def auth(resp: Response, password: str = Body(..., embed=True), user: str = Body("admin", embed=True)):
    if user != APP_USER or password != APP_PASSWORD:
        raise HTTPException(401, "账号或密码错误")
    resp.set_cookie(COOKIE, token(), httponly=True, samesite="lax", max_age=86400 * 30)
    return {"ok": True, "user": APP_USER}


@app.post("/api/logout")
async def logout(resp: Response):
    resp.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/dashboard")
async def dashboard(req: Request):
    guard(req)
    stats = store.stats()
    total = store.count()
    hit = stats.get("hit", 0)
    miss = stats.get("no_links", 0)
    err = store.err_count()
    daily = store.daily(7)
    return {
        "version": APP_VERSION,
        "build": APP_BUILD,
        "kpi": {
            "total": total,
            "hit": hit,
            "miss": miss,
            "err": err,
            "hit_rate": round(hit / total * 100, 1) if total else 0.0,
            "today": store.today_count(),
            "week": store.week_count(),
            "week_max": max([d["c"] for d in daily] or [0]),
            "week_sum": sum(d["c"] for d in daily),
        },
        "daily": daily,
        "latest": store.latest(),
        "titles": store.titles(12),
        "recent": store.recent(5),
        "config": cfg.get(masked=True),
        "me": await engine.me(),
        "engine": engine.state(),
    }


def guard(req: Request):
    if not authed(req):
        raise HTTPException(401, "未登录")


@app.get("/api/state")
async def state(req: Request):
    guard(req)
    return {
        "config": cfg.get(masked=True),
        "me": await engine.me(),
        "engine": engine.state(),
        "stats": store.stats(),
        "total": store.count(),
        "recent": store.recent_ts(),
    }


@app.post("/api/config")
async def save_config(req: Request, patch: dict = Body(...)):
    guard(req)
    cfg.update(patch)
    return {"ok": True, "config": cfg.get(masked=True)}


@app.post("/api/login/send_code")
async def send_code(req: Request, phone: str = Body(..., embed=True)):
    guard(req)
    try:
        return await engine.send_code(phone)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/login/verify")
async def verify(req: Request, code: str = Body(..., embed=True), password: str = Body(None, embed=True)):
    guard(req)
    try:
        return await engine.verify(code, password)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/live/start")
async def live_start(req: Request):
    guard(req)
    try:
        await engine.start_live()
        return {"ok": True, "live": True}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/live/stop")
async def live_stop(req: Request):
    guard(req)
    await engine.stop_live()
    return {"ok": True, "live": False}


@app.post("/api/backfill")
async def backfill(req: Request, limit: int = Body(100, embed=True)):
    guard(req)
    if engine.progress["running"]:
        raise HTTPException(400, "已有任务在运行")
    asyncio.create_task(engine.backfill(limit))
    return {"ok": True, "started": limit}


@app.post("/api/retry")
async def retry(req: Request, limit: int = Body(100, embed=True)):
    guard(req)
    asyncio.create_task(engine.retry_missing(limit))
    return {"ok": True, "started": limit}


@app.get("/api/records")
async def records(req: Request, limit: int = 30, offset: int = 0, q: str = None, status: str = None):
    guard(req)
    rows = store.list(limit=limit, offset=offset, q=q or None, status=status or None)
    return {"rows": rows, "total": store.count(status or None, q or None)}


@app.post("/api/records/{rec_id}/retry")
async def retry_record(req: Request, rec_id: int):
    guard(req)
    try:
        return await engine.retry_one(rec_id)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/logs")
async def logs(req: Request, after: int = 0):
    guard(req)
    return {"logs": engine.get_logs(after), "state": engine.state()}


@app.get("/api/sources")
async def sources(req: Request):
    guard(req)
    return {"sources": cfg.raw().get("sources") or []}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def _no_cache_static(request: Request, call_next):
    """html/静态文件都不许浏览器拿旧缓存（改版后老 app.js 缓存会导致新按钮没反应）"""
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.get("/")
async def index(req: Request):
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.exception_handler(HTTPException)
async def _http_error(req, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
