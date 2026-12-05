import sys
import types

import pytest

try:
    from betting_engine import polymarket_executor as pe
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import polymarket_executor as pe


class _FakePolyApiException(Exception):
    def __init__(self, status_code=None, msg="Request exception!"):
        super().__init__(f"PolyApiException[status_code={status_code}, error_message={msg}]")
        self.status_code = status_code


def _install_fake_clob(monkeypatch, behaviours):
    calls = {"n": 0, "creds_set": []}

    class FakeClobClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def create_or_derive_api_creds(self):
            calls["n"] += 1
            outcome = behaviours[min(calls["n"] - 1, len(behaviours) - 1)]
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def set_api_creds(self, creds):
            calls["creds_set"].append(creds)

    pkg = types.ModuleType("py_clob_client_v2")
    client_mod = types.ModuleType("py_clob_client_v2.client")
    client_mod.ClobClient = FakeClobClient
    types_mod = types.ModuleType("py_clob_client_v2.clob_types")
    types_mod.ApiCreds = object
    types_mod.OrderArgsV2 = object
    types_mod.OrderType = object
    pkg.client = client_mod
    pkg.clob_types = types_mod
    monkeypatch.setitem(sys.modules, "py_clob_client_v2", pkg)
    monkeypatch.setitem(sys.modules, "py_clob_client_v2.client", client_mod)
    monkeypatch.setitem(sys.modules, "py_clob_client_v2.clob_types", types_mod)
    return FakeClobClient, calls


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("POLYMARKET_PRIVATE_KEY", "0x" + "11" * 32)
    for var in (
        "POLYMARKET_DRY_RUN",
        "POLYMARKET_BUILDER_API_KEY",
        "POLYMARKET_BUILDER_SECRET",
        "POLYMARKET_BUILDER_PASSPHRASE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("POLYMARKET_CLOB_INIT_ATTEMPTS", "3")
    monkeypatch.setattr(pe.PolymarketAutonomousExecutor, "_cached_clob_clients", {})
    sleeps = []
    monkeypatch.setattr(pe.time, "sleep", lambda s: sleeps.append(s))
    return sleeps


def _make(tmp_path):
    return pe.PolymarketAutonomousExecutor(
        db_path=tmp_path / "engine.sqlite3",
        log_path=tmp_path / "logs" / "orders.jsonl",
        dry_run=False,
        graduated_file=tmp_path / "graduated.json",
    )


def test_transient_request_exception_is_retried_then_goes_live(monkeypatch, tmp_path, env):
    transient = _FakePolyApiException(status_code=None)
    fake_cls, calls = _install_fake_clob(monkeypatch, [transient, transient, "CREDS"])
    ex = _make(tmp_path)
    assert calls["n"] == 3
    assert ex.dry_run is False
    assert isinstance(ex.client, fake_cls)
    assert calls["creds_set"] == ["CREDS"]
    assert len(env) == 2 and env[0] < env[1]


def test_auth_rejection_is_not_retried_and_fails_closed(monkeypatch, tmp_path, env):
    _, calls = _install_fake_clob(monkeypatch, [_FakePolyApiException(status_code=401, msg="Unauthorized")])
    ex = _make(tmp_path)
    assert calls["n"] == 1
    assert ex.dry_run is True
    assert ex.client is None
    assert env == []


def test_persistent_network_outage_is_bounded_and_fails_closed(monkeypatch, tmp_path, env):
    _, calls = _install_fake_clob(monkeypatch, [_FakePolyApiException(status_code=None)])
    ex = _make(tmp_path)
    assert calls["n"] == 3
    assert ex.dry_run is True
    assert ex.client is None
    assert not pe.PolymarketAutonomousExecutor._cached_clob_clients


def test_transient_classification():
    f = pe.PolymarketAutonomousExecutor._is_transient_clob_error
    assert f(_FakePolyApiException(status_code=None)) is True
    assert f(_FakePolyApiException(status_code=503)) is True
    assert f(_FakePolyApiException(status_code=429)) is True
    assert f(_FakePolyApiException(status_code=400)) is False
    assert f(ConnectionError("reset")) is True
    assert f(ValueError("bad key")) is False
