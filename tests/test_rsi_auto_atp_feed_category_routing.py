from betting_engine.stake_api import tennis_league, tournaments


class LiveStub:
    """Live-shaped fetcher (not 'Replay', no 'rows' attr) serving tennis feeds."""

    def __init__(self, tennis):
        self.tennis = tennis

    def json(self, url, ttl):
        meta = {'url': url, 'fetched_at': '2026-12-09T00:00:00+00:00', 'sha256': '0' * 64}
        if url.endswith('/sports'):
            return [], meta
        for cat, rows in self.tennis.items():
            if url.endswith(f'/sports/tennis/{cat}/tournaments'):
                return {'tournaments': [dict(r) for r in rows]}, meta
        return {'tournaments': []}, meta


def _feeds():
    return {
        'atp': [
            {'slug': 'united-cup', 'name': 'United Cup (Men & Women)', 'enabled': True},
            {'slug': 'next-gen-finals', 'name': 'Next Gen ATP Finals', 'enabled': True},
            {'slug': 'itf-m25-monastir', 'name': 'ITF Men M25 Monastir', 'enabled': True},
        ],
        'wta': [{'slug': 'wta-finals', 'name': 'WTA Finals', 'enabled': True}],
        'challenger': [{'slug': 'yokohama', 'name': 'Challenger Yokohama', 'enabled': True}],
    }


def test_atp_feed_rows_stay_atp_even_with_women_text():
    result, available, _sources, _issues = tournaments(LiveStub(_feeds()))
    atp_slugs = {t['slug'] for t in result['ATP']}
    assert atp_slugs == {'united-cup', 'next-gen-finals'}
    assert all(t['league_path'].startswith('tennis/atp/') for t in result['ATP'])
    assert {t['slug'] for t in result['WTA']} == {'wta-finals'}
    assert {t['slug'] for t in result['CHALLENGER']} == {'yokohama'}
    assert 'ATP' in available
    every = [t['slug'] for rows in result.values() for t in rows]
    assert 'itf-m25-monastir' not in every


def test_tennis_league_word_boundaries_and_feed_precedence():
    assert tennis_league('tennis', {'name': 'Pitfield Open', 'slug': 'pitfield-open'}) == 'ATP'
    assert tennis_league('tennis', {'name': 'ITF M15', 'slug': 'itf-m15'}) is None
    assert tennis_league('tennis', {'name': 'Mixed Event', 'slug': 'x', 'category': 'atp'}) == 'ATP'
    assert tennis_league('tennis', {'name': 'Women Open', 'slug': 'women-open', 'category': 'atp'}) == 'ATP'
    assert tennis_league('tennis', {'name': 'Linz', 'slug': 'linz', 'category': 'wta'}) == 'WTA'
    assert tennis_league('tennis', {'name': 'Yokohama', 'slug': 'yokohama', 'category': 'challenger'}) == 'CHALLENGER'
    assert tennis_league('tennis', {'name': 'Womens Classic', 'slug': 'womens-classic'}) == 'WTA'
    assert tennis_league('basketball', {'name': 'ATP', 'slug': 'atp'}) is None
