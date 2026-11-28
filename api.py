"""
NetOps 服务：FastAPI RESTful（限流/TTL缓存/X-Request-Id幂等）
运行：uvicorn api:app --host 0.0.0.0 --port 8002
"""
import hashlib
import time
import uuid
from collections import OrderedDict
from threading import Lock

from fastapi import FastAPI, Request, HTTPException, Header
from pydantic import BaseModel, Field

import config
from agents import diagnose

app = FastAPI(title='NetOps 网络故障排查Agent服务', version='1.0.0')

_rate_lock = Lock()
_windows: dict[str, list[float]] = {}


def check_rate_limit(ip: str):
    now = time.time()
    with _rate_lock:
        arr = [t for t in _windows.get(ip, []) if now - t < 60]
        if len(arr) >= config.RATE_LIMIT_PER_MIN:
            raise HTTPException(429, f'超过每分钟{config.RATE_LIMIT_PER_MIN}次上限')
        arr.append(now)
        _windows[ip] = arr


_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_cache_lock = Lock()


def cache_get(key):
    with _cache_lock:
        item = _cache.get(key)
        if item and time.time() - item[0] < config.CACHE_TTL_SECONDS:
            _cache.move_to_end(key)
            return item[1]
        if item:
            _cache.pop(key, None)
        return None


def cache_put(key, val):
    with _cache_lock:
        _cache[key] = (time.time(), val)
        while len(_cache) > config.CACHE_MAX_ITEMS:
            _cache.popitem(last=False)


_idem: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_idem_lock = Lock()


class DiagnoseReq(BaseModel):
    symptom: str = Field(min_length=4, max_length=1000)
    devices: list[str] = Field(default_factory=list, max_length=20)


@app.get('/health')
def health():
    return {'status': 'ok', 'service': 'netops'}


@app.post('/diagnose')
def run_diagnose(req: DiagnoseReq, request: Request, x_request_id: str | None = Header(default=None)):
    check_rate_limit(request.client.host)
    rid = x_request_id or str(uuid.uuid4())

    with _idem_lock:
        hit = _idem.get(rid)
        if hit and time.time() - hit[0] < config.CACHE_TTL_SECONDS:
            return {'request_id': rid, 'idempotent_replay': True, **hit[1]}

    ck = hashlib.md5((req.symptom + '||' + ','.join(req.devices)).encode('utf-8')).hexdigest()
    cached = cache_get(ck)
    if cached is not None:
        result = {'request_id': rid, 'cache': 'hit', **cached}
    else:
        out = diagnose(req.symptom, req.devices)
        cache_put(ck, out)
        result = {'request_id': rid, 'cache': 'miss', **out}

    with _idem_lock:
        _idem[rid] = (time.time(), result)
        while len(_idem) > config.CACHE_MAX_ITEMS:
            _idem.popitem(last=False)
    return result
