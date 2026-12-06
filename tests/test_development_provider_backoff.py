import json

from betting_engine.development import (_run_provider_block, _run_observed_quota,
                                        TRANSIENT_PROVIDER_BACKOFF_SECONDS)


def _write(run, rows, name='implementation.providers.json'):
    (run / name).write_text(json.dumps(rows))


def test_quota_observation_is_quota(tmp_path):
    _write(tmp_path, [{'provider': 'codex', 'state': 'failed', 'observation': {'kind': 'quota', 'code': 'usageLimitExceeded'}}])
    assert _run_provider_block(tmp_path) == 'quota'
    assert _run_observed_quota(tmp_path)


def test_all_failed_without_quota_is_transient(tmp_path):
    _write(tmp_path, [{'provider': 'agy', 'state': 'failed', 'exception_type': 'ValueError'},
                      {'provider': 'codex', 'state': 'failed', 'observation': {'kind': 'unknown'}}])
    assert _run_provider_block(tmp_path) == 'all_failed'


def test_any_completed_or_capacity_wait_is_not_blocking(tmp_path):
    _write(tmp_path, [{'provider': 'agy', 'state': 'failed'}, {'provider': 'codex', 'state': 'completed'}])
    assert _run_provider_block(tmp_path) is None
    _write(tmp_path, [{'provider': 'claude', 'state': 'capacity_wait'}])
    assert _run_provider_block(tmp_path) is None


def test_no_provider_records_is_not_blocking(tmp_path):
    assert _run_provider_block(tmp_path) is None


def test_transient_backoff_is_short():
    assert TRANSIENT_PROVIDER_BACKOFF_SECONDS <= 3600


def test_interrupted_worker_stop_is_not_a_provider_failure(tmp_path):
    _write(tmp_path, [{'provider': 'codex', 'state': 'failed', 'exception_type': 'InterruptedError'}])
    assert _run_provider_block(tmp_path) is None
