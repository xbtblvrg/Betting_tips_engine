"""Regression: NCAAM Polymarket discovery must cover the 72h slate window.

A midweek cycle whose NCAAM games all start 48-72h out previously yielded
zero discovered events because only football/tennis received the 72h default.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from betting_engine import markets


class _FakeFetcher:
    def __init__(self, sports, events_by_series):
        self.sports = sports
        self.events_by_series = events_by_series

    def json(self, url, ttl):
        meta = {'fetched_at': datetime.now(timezone.utc).isoformat()}
        if url.endswith('/sports'):
            return self.sports, meta
        series = url.split('series_id=')[1].split('&')[0]
        offset = int(url.split('offset=')[1])
        rows = self.events_by_series.get(series, []) if offset == 0 else []
        return rows, meta


def _game(gid, league, start, home, away):
    return SimpleNamespace(id=gid, league=league, start=start, home=home, home_abbr=home[:4].upper(),
                           away=away, away_abbr=away[:4].upper(), state='scheduled')


def _event(eid, start, home, away):
    return {'id': eid, 'slug': eid, 'title': f'{away} vs {home}', 'startTime': start,
            'teams': [{'name': home, 'ordering': 'home'}, {'name': away, 'ordering': 'away'}],
            'markets': []}


def _supported(league):
    leagues = getattr(markets, 'SUPPORTED_MODEL_LEAGUES', None)
    return leagues is not None and league in leagues


def _run(league_code, league, hours_list):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    games, events = [], []
    pairs = [('Duke Blue Devils', 'Kansas Jayhawks'), ('Gonzaga Bulldogs', 'Houston Cougars'),
             ('Auburn Tigers', 'Purdue Boilermakers')]
    for i, (hours, (home, away)) in enumerate(zip(hours_list, pairs)):
        start = (now + timedelta(hours=hours)).isoformat()
        games.append(_game(f'g{i}', league, start, home, away))
        events.append(_event(f'e{i}', start, home, away))
    fetcher = _FakeFetcher([{'sport': league_code, 'series': '77'}], {'77': events})
    _, found, _ = markets.Polymarket(fetcher=fetcher).discover(games)
    return {e['game_id'] for e in found}


def test_ncaam_games_between_48h_and_72h_are_discovered():
    if not _supported('NCAAM'):
        pytest.skip('NCAAM not in SUPPORTED_MODEL_LEAGUES')
    found = _run('cbb', 'NCAAM', [10, 60, 90])
    assert 'g0' in found  # within 48h: always discovered
    assert 'g1' in found  # 48-72h: the regression
    assert 'g2' not in found  # beyond 72h: still excluded


def test_ncaaw_also_uses_72h_default():
    if not _supported('NCAAW'):
        pytest.skip('NCAAW not in SUPPORTED_MODEL_LEAGUES')
    found = _run('cwbb', 'NCAAW', [60])
    assert found == {'g0'}


def test_daily_cadence_league_keeps_48h_default():
    if not _supported('NBA'):
        pytest.skip('NBA not in SUPPORTED_MODEL_LEAGUES')
    found = _run('nba', 'NBA', [10, 60])
    assert 'g0' in found
    assert 'g1' not in found
