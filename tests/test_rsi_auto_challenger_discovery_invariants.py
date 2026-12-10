"""Regression guards for CHALLENGER discovery invariants visible in stake_api/markets.

These pin behaviour that must hold for CHALLENGER candidates to exist at all,
so a zero-candidate drop can be localised to downstream fetch/parse code.
"""
from types import SimpleNamespace

from betting_engine import stake_api
from betting_engine.markets import _stake_participant_side, tennis_player_matches


class _LiveFakeFetcher:
    """Live-style fetcher (not 'Replay', no 'rows' attribute)."""

    def __init__(self):
        self.urls = []

    def json(self, url, ttl):
        self.urls.append(url)
        meta = {'url': url, 'fetched_at': '2026-12-10T00:00:00Z', 'sha256': 'x', 'http_status': 200}
        if url == f'{stake_api.BASE}/sports':
            return [], meta
        if url == f'{stake_api.BASE}/sports/tennis/challenger/tournaments':
            return {'tournaments': [
                {'slug': 'challenger-lima', 'name': 'Challenger Lima', 'enabled': True},
                {'slug': 'challenger-off', 'name': 'Challenger Off', 'enabled': False},
            ]}, meta
        return {'tournaments': []}, meta


def test_challenger_feed_routes_to_challenger_league_with_category_path():
    fetcher = _LiveFakeFetcher()
    result, available, _sources, issues = stake_api.tournaments(fetcher)
    rows = result.get('CHALLENGER') or []
    assert [r['slug'] for r in rows] == ['challenger-lima']
    assert rows[0]['league_path'] == 'tennis/challenger/challenger-lima'
    assert rows[0]['category'] == 'challenger'
    assert 'CHALLENGER' in available
    assert not any(i.get('league') == 'CHALLENGER' for i in issues)
    # A Challenger tournament must never leak into ATP or WTA.
    assert not any(r.get('slug') == 'challenger-lima' for r in result.get('ATP') or [])
    assert not any(r.get('slug') == 'challenger-lima' for r in result.get('WTA') or [])


def test_challenger_feed_category_is_authoritative_over_text():
    row = {'slug': 'lima', 'name': 'Lima Open', 'category': 'challenger'}
    assert stake_api.tennis_league('tennis', row) == 'CHALLENGER'
    assert stake_api.tennis_league('basketball', row) is None


def test_challenger_participant_labels_resolve_to_exactly_one_side():
    game = SimpleNamespace(league='CHALLENGER', home='Juan Pablo Ficovich', away='Thiago Agustin Tirante',
                           home_abbr='', away_abbr='')
    assert _stake_participant_side('Ficovich, Juan Pablo', game) == 'home'
    assert _stake_participant_side('Tirante T.', game) == 'away'
    assert _stake_participant_side('Someone Else', game) is None
    assert tennis_player_matches('Ficovich J.', 'Juan Pablo Ficovich')
    assert not tennis_player_matches('Ficovich J.', 'Thiago Agustin Tirante')
