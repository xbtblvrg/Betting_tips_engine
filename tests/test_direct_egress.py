import json
import socket
import urllib.error
import urllib.request

import httpx
import pytest

from betting_engine import direct_egress as de


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / 'direct_egress.json'
    monkeypatch.setattr(de, 'CONFIG', path)
    monkeypatch.setattr(de, '_config_cache', (0.0, ()))
    monkeypatch.setattr(de, '_iface_cache', (0.0, None))

    def write(hosts):
        path.write_text(json.dumps({'direct_hosts': hosts}))
        monkeypatch.setattr(de, '_config_cache', (0.0, ()))
    return write


def test_missing_or_empty_config_changes_nothing(config):
    assert de.direct_hosts() == ()
    assert de.httpx_mounts() == {}
    config([])
    assert de.httpx_mounts() == {}
    assert not de.is_direct('https://site.api.espn.com/x')


def test_only_listed_hosts_are_direct(config):
    config(['site.api.espn.com', ' SITE.API.ESPN.COM '])
    assert de.direct_hosts() == ('site.api.espn.com',)
    assert de.is_direct('https://site.api.espn.com/apis/x?y=1')
    assert not de.is_direct('https://odds-data.stake.com/odds/x')
    assert not de.is_direct('https://evil.site.api.espn.com.example/x')


def test_mounts_cover_only_listed_hosts(config):
    if not de._AVAILABLE or de.sys.platform != 'darwin':
        pytest.skip('direct transport only on macOS')
    config(['site.api.espn.com'])
    mounts = de.httpx_mounts()
    assert list(mounts) == ['all://site.api.espn.com']
    client = httpx.Client(mounts=mounts)
    assert isinstance(client._transport_for_url(httpx.URL('https://site.api.espn.com/a')), de.DirectTransport)
    assert not isinstance(client._transport_for_url(httpx.URL('https://odds-data.stake.com/a')), de.DirectTransport)


def test_failed_binding_falls_back_to_default_route(monkeypatch):
    calls = []

    class FailingSocket:
        def __init__(self, *a):
            pass
        def setsockopt(self, *a):
            raise OSError(22, 'Invalid argument')
        def close(self):
            calls.append('closed')

    sentinel = object()
    monkeypatch.setattr(de.socket, 'getaddrinfo', lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.0.2.1', 443))])
    monkeypatch.setattr(de.socket, 'socket', FailingSocket)
    monkeypatch.setattr(de.socket, 'if_nametoindex', lambda name: 4)
    monkeypatch.setattr(de.socket, 'create_connection', lambda addr, timeout=None: sentinel)
    assert de._connect('site.api.espn.com', 443, 5, 'en0') is sentinel
    assert calls == ['closed']


def test_no_physical_interface_uses_default_route(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(de.socket, 'getaddrinfo', lambda *a, **k: [])
    monkeypatch.setattr(de.socket, 'create_connection', lambda addr, timeout=None: sentinel)
    assert de._connect('site.api.espn.com', 443, 5, None) is sentinel


def test_interface_detection_skips_vpn_routes(monkeypatch):
    monkeypatch.setattr(de, '_iface_cache', (0.0, None))
    monkeypatch.setattr(de.sys, 'platform', 'darwin')
    table = ('Routing tables\n\nInternet:\nDestination        Gateway            Flags               Netif Expire\n'
             'default            link#33            UCSg                utun11\n'
             'default            192.168.8.1        UGScIg                en0\n')
    monkeypatch.setattr(de.subprocess, 'run', lambda *a, **k: type('R', (), {'stdout': table})())
    monkeypatch.setattr(de.socket, 'if_nametoindex', lambda name: 4)
    assert de.physical_interface() == 'en0'


def test_interface_detection_none_when_only_vpn(monkeypatch):
    monkeypatch.setattr(de, '_iface_cache', (0.0, None))
    monkeypatch.setattr(de.sys, 'platform', 'darwin')
    table = 'default            link#33            UCSg                utun11\n'
    monkeypatch.setattr(de.subprocess, 'run', lambda *a, **k: type('R', (), {'stdout': table})())
    assert de.physical_interface() is None


def test_urlopen_passes_non_direct_hosts_to_urllib(config, monkeypatch):
    config(['site.api.espn.com'])
    seen = []
    monkeypatch.setattr(de.urllib.request, 'urlopen', lambda req, timeout=None: seen.append((req, timeout)) or 'urllib')
    request = urllib.request.Request('https://api-web.nhle.com/v1/score/now')
    assert de.urlopen(request, timeout=7) == 'urllib'
    assert seen == [(request, 7)]


def test_urlopen_maps_http_errors(config, monkeypatch):
    if not de._AVAILABLE or de.sys.platform != 'darwin':
        pytest.skip('direct transport only on macOS')
    config(['site.api.espn.com'])

    class Mock(httpx.MockTransport):
        pass
    monkeypatch.setattr(de, 'DirectTransport', lambda: httpx.MockTransport(lambda r: httpx.Response(403, request=r)))
    with pytest.raises(urllib.error.HTTPError) as caught:
        de.urlopen(urllib.request.Request('https://site.api.espn.com/x'), timeout=3)
    assert caught.value.code == 403
    monkeypatch.setattr(de, 'DirectTransport', lambda: httpx.MockTransport(lambda r: httpx.Response(200, content=b'{"ok":1}', request=r)))
    with de.urlopen('https://site.api.espn.com/x', timeout=3) as resp:
        assert resp.status == 200 and json.loads(resp.read()) == {'ok': 1}
