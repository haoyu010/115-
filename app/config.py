# -*- coding: utf-8 -*-
"""配置持久化：/app/data/config.json"""
import json
import os
import threading

DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
PATH = os.path.join(DATA_DIR, "config.json")

DEFAULTS = {
    "api_id": "",
    "api_hash": "",
    "phone": "",
    "sources": ["Ms20260601"],
    "target": "",
    "delay": 2.5,
    "with_photo": True,
    "resolve_links": True,
    "strip_mark": "🔒 链接已隐藏",
    "auto_start": True,
    "auto_retry": True,
    "retry_interval": 1800,
    "poll_interval": 20,
    "ed2k_cookie": "",
    # MediaScout 资源搜索（q 接口，按片名直取明文直链）
    "ms_user": "",
    "ms_pass": "",
    "ms_enabled": True,
    "ms_max_links": 5,
}

SECRET_KEYS = ("api_hash", "ed2k_cookie", "ms_pass")


class Config:
    def __init__(self, path=PATH):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            self._write(dict(DEFAULTS))

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            raw = {}
        return {**DEFAULTS, **raw}

    def _write(self, data):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def get(self, masked=False):
        with self._lock:
            d = self._read()
        if masked:
            d = dict(d)
            for k in SECRET_KEYS:
                if d.get(k):
                    d[k] = "***" + d[k][-4:]
        return d

    def raw(self):
        with self._lock:
            return self._read()

    def update(self, patch):
        with self._lock:
            d = self._read()
            for k, v in (patch or {}).items():
                if k in DEFAULTS:
                    d[k] = v
            self._write(d)
            return d
