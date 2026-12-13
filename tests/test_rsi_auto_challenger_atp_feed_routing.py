from betting_engine.stake_api import tennis_league, tournaments


def test_atp_feed_challenger_row_routes_to_challenger():
    row = {'name': 'ATP Challenger Lima', 'slug': 'atp-challenger-lima', 'category': 'atp'}
    assert tennis_league('tennis', row) == 'CHALLENGER'


def test_atp_feed_tour_rows_stay_atp():
    assert tennis_league('tennis', {'name': 'Australian Open', 'slug': 'australian-open', 'category': 'atp'}) == 'ATP'
    # Incidental women/wta text in an ATP-feed row must not reroute it.
    assert tennis_league('tennis', {'name': 'United Cup Women', 'slug': 'united-cup', 'category': 'atp'}) == 'ATP'


def test_atp_feed_itf_still_quarantined_even_if_challenger_text():
    assert tennis_league('tennis', {'name': 'ITF Challenger Cup', 'slug': 'itf-challenger-cup', 'category': 'atp'}) is None


def test_other_feeds_unchanged():
    assert tennis_league('tennis', {'name': 'Lima', 'slug': 'lima', 'category': 'challenger'}) == 'CHALLENGER'
    assert tennis_league('tennis', {'name': 'WTA Finals', 'slug': 'wta-finals', 'category': 'wta'}) == 'WTA'
    assert tennis_league('soccer', {'name': 'ATP Challenger', 'slug': 'x', 'category': 'atp'}) is None


class _LiveFetcher:
    root = None

    def json(self, url, ttl):
        meta = {'url': url, 'fetched_at': '2026-12-13T00:00:00Z', 'sha256': 'x'}
        if url.endswith('/sports'):
            return [], meta
        if url.endswith('/sports/tennis/atp/tournaments'):
            return {'tournaments': [
                {'name': 'ATP Challenger Lima', 'slug': 'atp-challenger-lima', 'enabled': True},
                {'name': 'Australian Open', 'slug': 'australian-open', 'enabled': True},
            ]}, meta
        return {'tournaments': []}, meta


def test_tournaments_bind_atp_feed_challenger_to_challenger_league():
    result, available, _sources, _issues = tournaments(_LiveFetcher())
    challenger_slugs = [t['slug'] for t in result.get('CHALLENGER', [])]
    atp_slugs = [t['slug'] for t in result.get('ATP', [])]
    assert challenger_slugs == ['atp-challenger-lima']
    assert 'atp-challenger-lima' not in atp_slugs
    assert 'australian-open' in atp_slugs
    # Fixture path keeps the tournament's real Stake location.
    assert result['CHALLENGER'][0]['league_path'] == 'tennis/atp/atp-challenger-lima'
    assert 'CHALLENGER' in available
