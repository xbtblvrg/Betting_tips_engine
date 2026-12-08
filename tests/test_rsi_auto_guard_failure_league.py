from betting_engine.decisions import (
    league_of, guard_failure_record, guard_failure_clusters, _primary_segment_key,
)

GUARD = 'composite_market_validation_not_established'


def test_league_derived_from_game_id_prefix():
    assert league_of({'game_id': 'NBA:401937079'}) == 'NBA'
    assert league_of({'game_id': 'NHL:2026020490', 'league': None}) == 'NHL'
    assert league_of({'game_id': 'NCAA_ICE_HOCKEY:abc'}) == 'NCAA_ICE_HOCKEY'
    assert league_of({'game_id': 'nba:1', 'league': 'wnba'}) == 'WNBA'
    assert league_of({'game_id': '12345:6'}) == ''
    assert league_of({'game_id': 'no_prefix'}) == ''
    assert league_of(None) == ''


def test_guard_record_carries_league():
    rec = guard_failure_record(GUARD, {'id': 't-1', 'game_id': 'NBA:401937079', 'market': 'winner_total'})
    assert rec['league'] == 'NBA'
    assert rec['tip_id'] == 't-1'
    assert rec['guard'] == GUARD
    assert rec['market'] == 'winner_total'


def test_cluster_count_bounded_by_distinct_candidates():
    candidates = [{'id': 'nba-%d' % i, 'game_id': 'NBA:4019370%02d' % i} for i in range(3)]
    candidates.append({'id': 'nhl-0', 'game_id': 'NHL:2026020490'})
    records = []
    for _pass in range(4):
        for side in ('home_over', 'home_under', 'away_over', 'away_under'):
            for cand in candidates:
                records.append(guard_failure_record(GUARD, cand, side=side))
    clusters = guard_failure_clusters(records)
    cluster = clusters[GUARD]
    assert cluster['count'] == len(candidates)
    assert cluster['count'] <= len({c['id'] for c in candidates})
    assert cluster['by_league'] == {'NBA': 3, 'NHL': 1}
    assert cluster['league'] in ('NBA', 'NHL')


def test_cluster_dedupes_records_without_tip_id_by_contract():
    rows = [{'guard': GUARD, 'game_id': 'NBA:1', 'market': 'totals', 'side': 'over', 'line': 210.5}] * 5
    rows.append({'guard': GUARD, 'game_id': 'NBA:1', 'market': 'totals', 'side': 'under', 'line': 210.5})
    cluster = guard_failure_clusters(rows)[GUARD]
    assert cluster['count'] == 2
    assert cluster['by_league'] == {'NBA': 2}


def test_primary_segment_key_unchanged_for_prefix_derivation():
    assert _primary_segment_key({'game_id': 'NBA:1', 'market': 'moneyline'})[0] == 'NBA'
    assert _primary_segment_key({'league': 'nhl', 'game_id': 'NBA:1', 'market': 'totals'})[0] == 'NHL'
    assert _primary_segment_key({'game_id': '99:1', 'market': 'totals'})[0] == ''
