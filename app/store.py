# -*- coding: utf-8 -*-
"""SQLite 存储：镜像记录 / 去重 / 统计"""
import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "mirror.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS mirror(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  src TEXT NOT NULL,
  src_msg INTEGER NOT NULL,
  dst_msg INTEGER,
  title TEXT,
  date TEXT,
  season TEXT,
  quality TEXT,
  size TEXT,
  links TEXT,
  page TEXT,
  status TEXT,
  ts TEXT,
  UNIQUE(src, src_msg)
);
CREATE INDEX IF NOT EXISTS idx_mirror_ts ON mirror(ts DESC);
CREATE INDEX IF NOT EXISTS idx_mirror_status ON mirror(status);
"""


class Store:
    def __init__(self, path=DB_PATH):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def _q(self, sql, args=(), one=False):
        with self._lock:
            cur = self._conn.execute(sql, args)
            rows = cur.fetchall()
            self._conn.commit()
        if one:
            return dict(rows[0]) if rows else None
        return [dict(r) for r in rows]

    def seen(self, src, src_msg):
        r = self._q("SELECT status FROM mirror WHERE src=? AND src_msg=?", (src, src_msg), one=True)
        return r["status"] if r else None

    def add(self, rec):
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO mirror
                   (src,src_msg,dst_msg,title,date,season,quality,size,links,page,status,ts)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rec.get("src"), rec.get("src_msg"), rec.get("dst_msg"), rec.get("title"), rec.get("date"),
                 rec.get("season"), rec.get("quality"), rec.get("size"),
                 json.dumps(rec.get("links") or [], ensure_ascii=False),
                 rec.get("page"), rec.get("status"), time.strftime("%Y-%m-%d %H:%M:%S")))
            self._conn.commit()

    def set_status(self, src, src_msg, status, links=None, dst_msg=None, page=None):
        with self._lock:
            sets = ["status=?"]
            args = [status]
            if links is not None:
                sets.append("links=?")
                args.append(json.dumps(links, ensure_ascii=False))
            if dst_msg is not None:
                sets.append("dst_msg=?")
                args.append(dst_msg)
            if page is not None:
                sets.append("page=?")
                args.append(page)
            args.extend([src, src_msg])
            self._conn.execute(f"UPDATE mirror SET {', '.join(sets)} WHERE src=? AND src_msg=?", args)
            self._conn.commit()

    def get_by_id(self, rec_id):
        r = self._q("SELECT * FROM mirror WHERE id=?", (rec_id,), one=True)
        if not r:
            return None
        try:
            r["links"] = json.loads(r["links"] or "[]")
        except Exception:
            r["links"] = []
        return r

    def get_by_srcmsg(self, src, src_msg):
        r = self._q("SELECT * FROM mirror WHERE src=? AND src_msg=?", (src, src_msg), one=True)
        if not r:
            return None
        try:
            r["links"] = json.loads(r["links"] or "[]")
        except Exception:
            r["links"] = []
        return r

    def _where(self, q=None, status=None):
        sql = " WHERE 1=1"
        args = []
        if q:
            sql += " AND (title LIKE ? OR page LIKE ? OR links LIKE ? OR season LIKE ?)"
            args += [f"%{q}%"] * 4
        if status == "send_error":
            sql += " AND status LIKE 'send_error%'"
        elif status:
            sql += " AND status=?"
            args.append(status)
        return sql, args

    def list(self, limit=50, offset=0, q=None, status=None):
        w, args = self._where(q=q, status=status)
        sql = f"SELECT * FROM mirror{w} ORDER BY id DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        rows = self._q(sql, args)
        for r in rows:
            try:
                r["links"] = json.loads(r["links"] or "[]")
            except Exception:
                r["links"] = []
        return rows

    def count(self, status=None, q=None):
        w, args = self._where(q=q, status=status)
        return self._q(f"SELECT COUNT(*) c FROM mirror{w}", args, one=True)["c"]

    def stats(self):
        rows = self._q("SELECT status, COUNT(*) c FROM mirror GROUP BY status")
        return {r["status"]: r["c"] for r in rows}

    def pending_retry(self, limit=200):
        return self._q("SELECT * FROM mirror WHERE status='no_links' AND dst_msg IS NOT NULL LIMIT ?", (limit,))

    def recent_ts(self, n=7):
        return self._q(
            "SELECT substr(ts,1,10) d, COUNT(*) c FROM mirror GROUP BY d ORDER BY d DESC LIMIT ?", (n,))

    def daily(self, n=7):
        """连续 n 天（含空天），按日期升序"""
        rows = self._q(
            "SELECT substr(ts,1,10) d, COUNT(*) c FROM mirror WHERE ts >= date('now','localtime',?) GROUP BY d",
            (f"-{n} day",))
        have = {r["d"]: r["c"] for r in rows}
        today = time.localtime()
        out = []
        for i in range(n - 1, -1, -1):
            t = time.mktime((today.tm_year, today.tm_mon, today.tm_mday - i, 12, 0, 0, 0, 0, -1))
            d = time.strftime("%Y-%m-%d", time.localtime(t))
            out.append({"d": d, "label": d[5:], "c": have.get(d, 0)})
        return out

    def latest(self):
        rows = self._q("SELECT * FROM mirror ORDER BY id DESC LIMIT 1")
        if not rows:
            return None
        r = rows[0]
        try:
            r["links"] = json.loads(r["links"] or "[]")
        except Exception:
            r["links"] = []
        return r

    def recent(self, n=5):
        rows = self._q("SELECT * FROM mirror ORDER BY id DESC LIMIT ?", (n,))
        for r in rows:
            try:
                r["links"] = json.loads(r["links"] or "[]")
            except Exception:
                r["links"] = []
        return rows

    def today_count(self):
        return self._q("SELECT COUNT(*) c FROM mirror WHERE substr(ts,1,10)=date('now','localtime')",
                       one=True)["c"]

    def week_count(self):
        return self._q("SELECT COUNT(*) c FROM mirror WHERE ts >= date('now','localtime','-7 day')",
                       one=True)["c"]

    def err_count(self):
        return self._q("SELECT COUNT(*) c FROM mirror WHERE status LIKE 'send_error%'", one=True)["c"]

    def titles(self, n=12):
        """最近的片名列表（用于「正在搬运」卡片墙）"""
        rows = self._q(
            """SELECT title, season, quality, size, status, MAX(ts) ts FROM mirror
               WHERE title IS NOT NULL AND title != '' GROUP BY title
               ORDER BY ts DESC LIMIT ?""", (n,))
        for r in rows:
            cnt = self._q("SELECT COUNT(*) c FROM mirror WHERE title=?", (r["title"],), one=True)["c"]
            r["count"] = cnt
        return rows
