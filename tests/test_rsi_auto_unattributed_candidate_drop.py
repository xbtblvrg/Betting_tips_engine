from betting_engine.pipeline_monitor import record_cycle_funnel

SETTINGS = {'market_anchor_mode': 'shadow'}


def _row(cid, **kw):
    row = {'id': cid, 'game_id': 'NHL:' + cid, 'league': 'NHL', 'market': 'moneyline', 'side': 'home'}
    row.update(kw)
    return row


def test_every_unfunded_candidate_receives_a_rejection_code(tmp_path):
    funded = _row('a', expected_roi=0.06, stake=2.0)
    negative = _row('b', expected_roi=-0.02, stake=0.0)
    limited = _row('c', expected_roi=0.05, stake=0.0, allocation_code='event_limit')
    dropped = _row('d', expected_roi=0.04)
    blocked = _row('e', expected_roi=0.03, stake=0.0,
                   decision_readiness={'state': 'blocked', 'errors': ['model_features_missing']})
    candidates = [funded, negative, limited, dropped, blocked]
    summary = record_cycle_funnel(candidates, [funded], [negative, limited, blocked], SETTINGS, data_dir=tmp_path)

    assert summary['unfunded_by_code'] == {
        'non_positive_expected_roi': 1,
        'event_limit': 1,
        'dropped_before_ranking': 1,
        'readiness:model_features_missing': 1,
    }
    assert summary['funded_recommendations_count'] == 1
    assert summary['funded_recommendations_count'] + sum(summary['unfunded_by_code'].values()) == len(candidates)
    assert summary['unattributed_unfunded_count'] == 0
    assert summary['candidate_accounting_gap'] == 0
    # Legacy contract preserved.
    assert summary['blocked_positive_ev_by_code'] == {'event_limit': 1, 'unknown': 1}
    assert summary['total_evaluated_candidates'] == 5


def test_unexplained_positive_ev_rejection_is_surfaced_not_hidden(tmp_path):
    mystery = _row('m', expected_roi=0.08, stake=0.0)
    explicit = _row('n', expected_roi=0.01, stake=0.0, error_code='composite_market_validation_not_established')
    summary = record_cycle_funnel([mystery, explicit], [], [mystery, explicit], SETTINGS, data_dir=tmp_path)
    assert summary['unattributed_unfunded_count'] == 1
    assert summary['attributed_rejection_count'] == 1
    assert summary['unfunded_by_code']['composite_market_validation_not_established'] == 1
    assert summary['funded_recommendations_count'] == 0


def test_malformed_rows_are_counted_not_raised(tmp_path):
    summary = record_cycle_funnel([None, {'expected_roi': 0.1}], [], [], SETTINGS, data_dir=tmp_path)
    assert summary['unfunded_by_code'] == {'invalid_candidate_row': 1, 'dropped_before_ranking_unidentified': 1}
    assert summary['candidate_accounting_gap'] == 0
