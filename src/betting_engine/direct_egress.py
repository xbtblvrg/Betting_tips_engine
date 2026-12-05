"""Send selected public data hosts around a full-tunnel VPN.

The machine runs a full-tunnel VPN (needed for some execution venues). Some
public sports-data CDNs block VPN exit IPs. Hosts listed in
``config/direct_egress.json`` -> ``direct_hosts`` are connected with the socket bound
to the physical (non-VPN) interface before connect (macOS IP_BOUND_IF), so they
leave through the normal home connection while everything else keeps using the
VPN.

Safety: an empty/missing list, a non-macOS platform, no physical default route
or any binding failure all fall back to the ordinary (VPN) connection, so this
module can never make a request fail that would otherwise have worked.
"""
from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'config' / 'direct_egress.json'
IP_BOUND_IF = 25      # <netinet/in.h>, macOS
IPV6_BOUND_IF = 125   # <netinet6/in6.h>, macOS
_VIRTUAL_PREFIXES = ('utun', 'ipsec', 'ppp', 'tun', 'tap', 'gif', 'stf', 'lo', 'bridge', 'awdl', 'llw')
_IFACE_TTL = 60.0
_CONFIG_TTL = 60.0

_lock = threading.Lock()
_logged_hosts: set = set()
_iface_cache: tuple[float, str | None] = (0.0, None)
_config_cache: tuple[float, tuple[str, ...]] = (0.0, ())


def direct_hosts() -> tuple[str, ...]:
    global _config_cache
    now = time.monotonic()
    with _lock:
        if now - _config_cache[0] < _CONFIG_TTL:
            return _config_cache[1]
    try:
        hosts = json.loads(CONFIG.read_text(encoding='utf-8')).get('direct_hosts') or []
        hosts = tuple(sorted({str(h).strip().lower() for h in hosts if str(h).strip()}))
    except (OSError, ValueError, AttributeError):
        hosts = ()
    with _lock:
        _config_cache = (now, hosts)
    return hosts


def is_direct(url_or_host: str) -> bool:
    host = urllib.parse.urlsplit(url_or_host).hostname if '://' in url_or_host else url_or_host
    host = (host or '').lower()
    return bool(host) and host in direct_hosts()


def physical_interface() -> str | None:
    """Interface of the first non-VPN IPv4 default route (e.g. en0), cached."""
    global _iface_cache
    now = time.monotonic()
    with _lock:
        if now - _iface_cache[0] < _IFACE_TTL:
            return _iface_cache[1]
    iface = None
    if sys.platform == 'darwin':
        try:
            out = subprocess.run(['/usr/sbin/netstat', '-rn', '-f', 'inet'], capture_output=True,
                                 text=True, timeout=3).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[0] == 'default' and parts[1][:1].isdigit():
                    name = parts[-1]
                    if not name.startswith(_VIRTUAL_PREFIXES):
                        socket.if_nametoindex(name)
                        iface = name
                        break
        except (OSError, subprocess.SubprocessError, ValueError):
            iface = None
    with _lock:
        _iface_cache = (now, iface)
    return iface


def _connect(host, port, timeout, iface):
    """Bound connect on every resolved address, then a normal connect as fallback."""
    errors = []
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if iface:
        index = socket.if_nametoindex(iface)
        for family, kind, proto, _, address in infos:
            sock = socket.socket(family, kind, proto)
            try:
                if family == socket.AF_INET:
                    sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, index)
                elif family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, IPV6_BOUND_IF, index)
                sock.settimeout(timeout)
                sock.connect(address)
                return sock
            except OSError as exc:
                errors.append(exc)
                sock.close()
        log.warning('direct egress via %s failed for %s (%s); using default route', iface, host,
                    type(errors[-1]).__name__ if errors else 'no address')
    return socket.create_connection((host, port), timeout=timeout)


try:  # httpcore is an httpx dependency; its stream class is internal.
    import httpcore
    from httpcore._backends.sync import SyncStream as _SyncStream

    class _BoundBackend(httpcore.SyncBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            try:
                _log_route(host.decode() if isinstance(host, bytes) else str(host))
                sock = _connect(host, port, timeout, physical_interface())
            except OSError as exc:
                raise httpcore.ConnectError(str(exc)) from exc
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for option in socket_options or ():
                sock.setsockopt(*option)
            return _SyncStream(sock)

    class DirectTransport(httpx.HTTPTransport):
        """httpx transport whose connections bypass the VPN when possible."""
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._pool = httpcore.ConnectionPool(
                network_backend=_BoundBackend(), ssl_context=httpx.create_ssl_context(),
                max_connections=20, max_keepalive_connections=10, keepalive_expiry=30.0)
    _AVAILABLE = True
except Exception:  # pragma: no cover - library layout changed: keep VPN routing
    DirectTransport = None
    _AVAILABLE = False


def httpx_mounts() -> dict:
    """Mounts for httpx.Client(mounts=...); empty means unchanged behaviour."""
    if not _AVAILABLE or sys.platform != 'darwin':
        return {}
    hosts = direct_hosts()
    if not hosts:
        return {}
    transport = DirectTransport()
    return {f'all://{host}': transport for host in hosts}


class _Response:
    """Minimal urllib-style response for drop-in ``with urlopen(...) as r`` use."""
    def __init__(self, response: httpx.Response):
        self._r = response
        self.status = self.code = response.status_code
        self.headers = response.headers
        self.url = str(response.url)

    def read(self, amount=-1):
        body = self._r.content
        return body if amount is None or amount < 0 else body[:amount]

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _log_route(host: str) -> None:
    if host not in _logged_hosts:
        _logged_hosts.add(host)
        log.info('[DIRECT_EGRESS] %s routed via %s (bypassing VPN)', host, physical_interface() or 'default route')


def urlopen(request, timeout=10):
    """``urllib.request.urlopen`` replacement: direct hosts bypass the VPN."""
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    if not (is_direct(url) and _AVAILABLE and sys.platform == 'darwin'):
        return urllib.request.urlopen(request, timeout=timeout)
    _log_route(urllib.parse.urlsplit(url).hostname or '')
    headers = dict(request.header_items()) if isinstance(request, urllib.request.Request) else {}
    method = request.get_method() if isinstance(request, urllib.request.Request) else 'GET'
    data = request.data if isinstance(request, urllib.request.Request) else None
    with httpx.Client(transport=DirectTransport(), timeout=timeout, follow_redirects=True) as client:
        response = client.request(method, url, headers=headers, content=data)
        response.read()
    if response.status_code >= 400:
        raise urllib.error.HTTPError(url, response.status_code, response.reason_phrase,
                                     response.headers, None)
    return _Response(response)
