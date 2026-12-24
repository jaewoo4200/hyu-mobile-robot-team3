"""이 컴퓨터의 같은 망 주소 (SPEC 16.7) — 시뮬레이터가 "부모 앱(휴대폰) 주소"를 보여 주는 데 쓴다.

- 바깥으로 아무것도 보내지 않는다: UDP 소켓의 connect 는 패킷을 보내지 않고 운영체제가 고를 출발 주소만 정한다.
- 우선순위: env PUBLIC_BASE_URL → 요청 호스트(localhost 가 아닐 때 — 그 주소로 이미 열렸다) → 이 컴퓨터의 IPv4.
- 휴대폰이 노트북과 같은 망일 때만 열린다(이 모듈은 그것까지 확인하지 않는다).
- 다만 서버가 127.0.0.1 에만 묶여 있는지는 확인한다(reachable): 찾아낸 자기 주소·포트에 닿지 않으면 주소를 주지 않고
  note "loopback_only" 를 붙인다 — 열리지 않는 주소를 안내하지 않는다.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import time
from typing import Optional
from urllib.parse import urlsplit

PAGES = {"parent_url": "/parent/", "temi_url": "/temi/", "sim_url": "/sim/"}
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", "testserver"})
# 경로 탐색용 주소(사설 대역의 끝). 보내는 것이 없으므로 닿지 않아도 된다.
PROBE_ADDR = ("10.255.255.255", 1)
_HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
REACH_TIMEOUT_SEC = 0.2          # 자기 주소로의 TCP 연결 확인 — 바로 성공하거나 거절된다
REACH_CACHE_SEC = 30.0
NOTE_LOOPBACK_ONLY = "loopback_only"   # 서버가 이 컴퓨터에서만 열려 있다(--host 0.0.0.0 으로 띄워야 휴대폰에서 열린다)
_reach_cache: dict[tuple[str, int], tuple[float, bool]] = {}


def local_ipv4() -> Optional[str]:
    """이 컴퓨터가 같은 망에서 쓰는 IPv4. 알 수 없으면(망 없음·루프백뿐) None. 패킷을 보내지 않는다."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(PROBE_ADDR)
            ip = s.getsockname()[0]
    except OSError:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.version != 4 or addr.is_loopback or addr.is_unspecified or addr.is_link_local:
        return None
    return ip


def _safe_host(host: Optional[str]) -> Optional[str]:
    """화면에 그대로 보여도 되는 호스트 이름·IPv4 만 (요청 Host 헤더는 믿을 수 없는 값이다)."""
    h = (host or "").strip()
    return h if h and _HOST_RE.fullmatch(h) else None


def _public_base() -> Optional[tuple[str, str]]:
    """env PUBLIC_BASE_URL → (호스트, 'http://호스트:포트'). http(s) 주소가 아니면 무시."""
    raw = (os.getenv("PUBLIC_BASE_URL") or "").strip()
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    host = _safe_host(parts.hostname)
    if parts.scheme not in ("http", "https") or not host:
        return None
    return host, f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def clear_reach_cache() -> None:
    _reach_cache.clear()


def reachable(ip: str, port: int) -> bool:
    """이 컴퓨터의 (ip, port)에 TCP 로 닿는가 — 서버가 127.0.0.1 에만 묶여 있으면 같은 망 주소로는 열리지 않는다.
    자기 주소로의 연결이라 패킷이 바깥으로 나가지 않고, 바로 성공하거나 거절된다. 결과는 REACH_CACHE_SEC 동안 기억한다."""
    key = (ip, int(port))
    now = time.monotonic()
    hit = _reach_cache.get(key)
    if hit and now - hit[0] < REACH_CACHE_SEC:
        return hit[1]
    try:
        with socket.create_connection(key, timeout=REACH_TIMEOUT_SEC):
            ok = True
    except OSError:
        ok = False
    _reach_cache[key] = (now, ok)
    return ok


def _empty(note: Optional[str] = None) -> dict[str, Optional[str]]:
    out: dict[str, Optional[str]] = {"ip": None, **{k: None for k in PAGES}}
    return {**out, "note": note} if note else out


def info(request_host: Optional[str], port: Optional[int], scheme: str = "http") -> dict[str, Optional[str]]:
    """/api/health 의 lan = {ip, parent_url, temi_url, sim_url} (SPEC 16.7). 주소를 모르면 모두 None.
    요청이 localhost 로 와서 이 컴퓨터의 주소를 찾아 쓸 때는, 그 주소·포트에 실제로 닿는지 확인한다 — 서버가 127.0.0.1 에만
    묶여 있으면(개발 실행) 휴대폰에서 열리지 않는 주소를 보여 주지 않고 모두 None + note "loopback_only"."""
    base = _public_base()
    if base:
        host, root = base
    else:
        req = _safe_host(request_host)
        from_request = bool(req and req.lower() not in LOCAL_HOSTS)
        host = req if from_request else local_ipv4()
        if not host:
            return _empty()
        if not from_request and port and not reachable(host, int(port)):
            return _empty(NOTE_LOOPBACK_ONLY)
        scheme = scheme if scheme in ("http", "https") else "http"
        root = f"{scheme}://{host}" + (f":{int(port)}" if port else "")
    return {"ip": host, **{k: root + path for k, path in PAGES.items()}}
