"""Recover exact outstanding ESPN event results without accessing the ledger.

Only completed full-game scores are supported. Period scores are deliberately
absent, including when a stale schedule Game contains old period enrichment.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import re

from .contracts import split_market
from .domain import Game, parse_time, utcnow
from .io_utils import atomic_bytes, atomic_json
from .providers import DATA, Fetcher

VERSION = 'espn-official-settlement-v1'
LEAGUE_PATHS = {
    'NBA': 'basketball/nba', 'WNBA': 'basketball/wnba',
    'NCAAF': 'football/college-football',
    'NCAAM': 'basketball/mens-college-basketball',
    'NCAAW': 'basketball/womens-college-basketball',
    'MLS': 'soccer/usa.1',
    'EPL': 'soccer/eng.1',
    'UCL': 'soccer/uefa.champions',
    'LALIGA': 'soccer/esp.1',
    'BUNDESLIGA': 'soccer/ger.1',
    'SERIEA': 'soccer/ita.1',
}
SOCCER_RESULT_LEAGUES = ('MLS', 'EPL', 'UCL', 'LALIGA', 'BUNDESLIGA', 'SERIEA')
MAX_BODY_BYTES = 4 * 1024 * 1024


def _identifier(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not re.fullmatch(r'[1-9]\d{0,11}', str(value)):
        raise ValueError('invalid_result_identifier')
    return str(value)


def _integer(value):
    # ESPN encodes scores as decimal strings. Do not accept whitespace,
    # fractions, booleans, NaN, negatives or a missing score as zero.
    if isinstance(value, str):
        if not re.fullmatch(r'\d{1,6}', value):
            raise ValueError('invalid_nonnegative_integer')
        return int(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or int(value) != value or value > 999999:
        raise ValueError('invalid_nonnegative_integer')
    return int(value)


def _identity(tip):
    league = tip.get('league')
    gid = tip.get('game_id', '')
    if league not in LEAGUE_PATHS or not isinstance(gid, str) or not re.fullmatch(re.escape(league) + r':[1-9]\d{0,11}', gid):
        raise ValueError('invalid_espn_game_identity')
    home, away = tip.get('home'), tip.get('away')
    if any(not isinstance(name, str) or not name or name != name.strip() or len(name) > 200 for name in (home, away)) or home == away:
        raise ValueError('invalid_original_team_identity')
    return gid, home, away, parse_time(tip['start'])


def _canon_team_name(name: str) -> str:
    s = re.sub(r"[.’']+", '', str(name or '').lower())
    s = re.sub(r'[-–—/]+', ' ', s)
    s = re.sub(r'^(?:the\s+|university\s+of\s+)', '', s.strip())
    return re.sub(r'\s+', ' ', s).strip()


def _team_identity_matches(team_obj: dict, original_name: str) -> bool:
    disp = str(team_obj.get('displayName') or '')
    if disp == original_name:
        return True
    c_orig = _canon_team_name(original_name)
    c_disp = _canon_team_name(disp)
    if not c_orig or not c_disp:
        return False
    if c_orig == c_disp:
        return True
    disp_tokens = c_disp.split()
    orig_tokens = set(c_orig.split())
    if len(disp_tokens) >= 2 and set(disp_tokens).issubset(orig_tokens):
        return True
    return False

def _url(tip):
    return f'https://site.api.espn.com/apis/site/v2/sports/{LEAGUE_PATHS[tip["league"]]}/summary?event={tip["game_id"].split(":")[1]}'


def parse_summary(raw, meta, tip, now=None, *, scheduled_start=None):
    """Validate source bytes, immutable event identity and final score only."""
    now = now or utcnow()
    gid, home, away, start = _identity(tip)
    url = _url(tip)
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BODY_BYTES:
        raise ValueError('invalid_result_body')
    if meta.get('url') != url or hashlib.sha256(raw).hexdigest() != meta.get('sha256'):
        raise ValueError('result_source_hash_or_url_mismatch')
    fetched = parse_time(meta['fetched_at'])
    if fetched > now + timedelta(seconds=5) or fetched < start or start >= now:
        raise ValueError('invalid_result_source_time')
    try:
        body = json.loads(raw)
        header = body['header']
        event = gid.split(':')[1]
        if _identifier(header['id']) != event:
            raise ValueError('result_event_identity_mismatch')
        league = header['league']
        if league.get('slug') != LEAGUE_PATHS[tip['league']].split('/')[1]:
            raise ValueError('result_league_identity_mismatch')
        competitions = header['competitions']
        if not isinstance(competitions, list) or len(competitions) != 1:
            raise ValueError('ambiguous_result_competition')
        competition = competitions[0]
        if _identifier(competition['id']) != event:
            raise ValueError('result_competition_identity_mismatch')
        actual_start = parse_time(competition['date'])
        max_tolerance = 21600 if tip.get('league') in ('NCAAF', 'NCAAM', 'NCAAW') or (scheduled_start and (scheduled_start.endswith('00:00Z') or scheduled_start.endswith('00:00:00Z'))) else 1800
        if actual_start != start:
            if (scheduled_start is None or (actual_start != parse_time(scheduled_start) and abs((actual_start-parse_time(scheduled_start)).total_seconds()) > max_tolerance)
                    or abs((actual_start-start).total_seconds()) > max_tolerance):
                raise ValueError('result_start_mismatch')
        if actual_start >= now or fetched < actual_start:
            raise ValueError('invalid_result_source_time')
        status = competition['status']['type']
        allowed_statuses = ('STATUS_FINAL', 'STATUS_FINAL_OVERTIME')
        if tip.get('league') in SOCCER_RESULT_LEAGUES:
            allowed_statuses = allowed_statuses + ('STATUS_FULL_TIME', 'STATUS_FINAL_PENALTIES', 'STATUS_FINAL_PEN', 'STATUS_FINAL_AET')
        if status.get('completed') is not True or status.get('state') != 'post' or status.get('name') not in allowed_statuses:
            raise ValueError('official_game_not_final')
        competitors = competition['competitors']
        if not isinstance(competitors, list) or len(competitors) != 2 or {row.get('homeAway') for row in competitors} != {'home', 'away'}:
            raise ValueError('ambiguous_result_teams')
        raw_teams = {row['homeAway']: row for row in competitors}
        if (_team_identity_matches(raw_teams['home']['team'], home)
                and _team_identity_matches(raw_teams['away']['team'], away)):
            teams = raw_teams
        elif (tip.get('league') in ('NCAAM', 'NCAAW', 'NCAAF')
                and _team_identity_matches(raw_teams['home']['team'], away)
                and _team_identity_matches(raw_teams['away']['team'], home)):
            # Neutral-court college schedule vs boxscore home/away flip: bind scores to tip's original sides!
            teams = {'home': raw_teams['away'], 'away': raw_teams['home']}
        else:
            teams = raw_teams
        ids, scores = {}, {}
        original_ids_checked = []
        for side, original_name in (('home', home), ('away', away)):
            row = teams[side]
            team_id = _identifier(row['id'])
            if team_id != _identifier(row['team']['id']) or not _team_identity_matches(row['team'], original_name):
                raise ValueError('result_team_identity_mismatch')
            original_id = tip.get(side + '_id')
            if original_id is not None:
                if _identifier(original_id) != team_id:
                    raise ValueError('result_original_team_id_mismatch')
                original_ids_checked.append(side)
            ids[side] = team_id
            scores[side] = _integer(row['score'])
        if ids['home'] == ids['away']:
            raise ValueError('result_same_team_identity')
        if scores['home'] == scores['away'] and tip.get('league') not in SOCCER_RESULT_LEAGUES:
            raise ValueError('final_winner_missing')
        is_soccer_shootout = (
            tip.get('league') in SOCCER_RESULT_LEAGUES
            and status.get('name') in ('STATUS_FINAL_PEN', 'STATUS_FINAL_PENALTIES')
            and scores['home'] == scores['away']
        )
        if not is_soccer_shootout:
            for side in ('home', 'away'):
                expected = scores[side] > scores['away' if side == 'home' else 'home']
                if teams[side].get('winner') is not expected:
                    raise ValueError('result_winner_score_conflict')
        season = _integer(header['season']['year'])
        valid_season_type = True if tip.get('league') in SOCCER_RESULT_LEAGUES else header['season'].get('type') in (1, 2, 3)
        if not start.year - 1 <= season <= start.year + 1 or not valid_season_type:
            raise ValueError('unsupported_result_season')
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeDecodeError) as exc:
        raise ValueError('malformed_result_body') from exc
    source = {
        'version': VERSION, 'url': url, 'sha256': meta['sha256'], 'fetched_at': meta['fetched_at'],
        'season_type': header['season']['type'],
        'game_id': gid, 'start': actual_start.isoformat(),
        'original_start': start.isoformat(), 'schedule_start_adjustment_seconds': (actual_start-start).total_seconds(),
        'home_id': ids['home'], 'away_id': ids['away'],
        'home_score': scores['home'], 'away_score': scores['away'],
        'team_identity_basis': 'exact_original_names_and_consistent_espn_ids',
        'expected_team_ids_checked': original_ids_checked,
        'scoped_scores_state': 'not_supported',
        'scoped_scores_reason': 'This recovery validates full-game scores only; period contracts require separate verified scope evidence.',
        'claim': 'Official final score evidence; sportsbook account settlement is not verified.',
    }
    context = {'official_result': source}
    requires_scoped = bool(tip.get('requires_scoped_scores'))
    market_name = tip.get('market') or ''
    if market_name:
        from .contracts import split_market
        scope, _ = split_market(market_name)
        if scope != 'full_game':
            requires_scoped = True

    if tip.get('league') in SOCCER_RESULT_LEAGUES:
        st_name = str(header.get('season', {}).get('name', '')).lower()
        game_type = 'playoff' if 'playoff' in st_name or 'cup' in st_name else 'regular'
        try:
            h_ls = teams['home'].get('linescores', [])
            a_ls = teams['away'].get('linescores', [])
            if len(h_ls) >= 2 and len(a_ls) >= 2:
                h1 = int(h_ls[0].get('displayValue', h_ls[0].get('value', 0)))
                a1 = int(a_ls[0].get('displayValue', a_ls[0].get('value', 0)))
                h2 = int(h_ls[1].get('displayValue', h_ls[1].get('value', 0)))
                a2 = int(a_ls[1].get('displayValue', a_ls[1].get('value', 0)))
                context['segment_scores'] = {
                    'half_1': {'home': h1, 'away': a1, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                    'half_2': {'home': h2, 'away': a2, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                    'regulation': {'home': h1 + h2, 'away': a1 + a2, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                }
                source['scoped_scores_state'] = 'verified'
                source.pop('scoped_scores_reason', None)
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    elif tip.get('league') in ('NBA', 'WNBA', 'NFL') and requires_scoped:
        game_type = {1: 'preseason', 2: 'regular', 3: 'playoff'}.get(header['season']['type'], 'regular')
        try:
            h_ls = teams['home'].get('linescores', [])
            a_ls = teams['away'].get('linescores', [])
            if len(h_ls) >= 4 and len(a_ls) >= 4:
                q_h = [int(x.get('displayValue', x.get('value', 0))) for x in h_ls[:4]]
                q_a = [int(x.get('displayValue', x.get('value', 0))) for x in a_ls[:4]]
                ot_h = sum(int(x.get('displayValue', x.get('value', 0))) for x in h_ls[4:])
                ot_a = sum(int(x.get('displayValue', x.get('value', 0))) for x in a_ls[4:])
                if sum(q_h) + ot_h == scores['home'] and sum(q_a) + ot_a == scores['away']:
                    context['segment_scores'] = {
                        'quarter_1': {'home': q_h[0], 'away': q_a[0], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'quarter_2': {'home': q_h[1], 'away': q_a[1], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'quarter_3': {'home': q_h[2], 'away': q_a[2], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'quarter_4': {'home': q_h[3], 'away': q_a[3], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'half_1': {'home': q_h[0] + q_h[1], 'away': q_a[0] + q_a[1], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'half_2': {'home': q_h[2] + q_h[3], 'away': q_a[2] + q_a[3], 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                        'regulation': {'home': sum(q_h), 'away': sum(q_a), 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                    }
                    source['scoped_scores_state'] = 'verified'
                    source.pop('scoped_scores_reason', None)
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    elif tip.get('league') in ('NCAAM', 'NCAAW') and requires_scoped:
        game_type = {1: 'preseason', 2: 'regular', 3: 'playoff'}.get(header['season']['type'], 'regular')
        try:
            h_ls = teams['home'].get('linescores', [])
            a_ls = teams['away'].get('linescores', [])
            if len(h_ls) >= 2 and len(a_ls) >= 2:
                h1 = int(h_ls[0].get('displayValue', h_ls[0].get('value', 0)))
                a1 = int(a_ls[0].get('displayValue', a_ls[0].get('value', 0)))
                h2 = int(h_ls[1].get('displayValue', h_ls[1].get('value', 0)))
                a2 = int(a_ls[1].get('displayValue', a_ls[1].get('value', 0)))
                context['segment_scores'] = {
                    'half_1': {'home': h1, 'away': a1, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                    'half_2': {'home': h2, 'away': a2, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                    'regulation': {'home': h1 + h2, 'away': a1 + a2, 'complete': True, 'source': url, 'fetched_at': meta['fetched_at'], 'source_sha256': meta['sha256']},
                }
                source['scoped_scores_state'] = 'verified'
                source.pop('scoped_scores_reason', None)
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    else:
        game_type = {1: 'preseason', 2: 'regular', 3: 'playoff'}[header['season']['type']]
    return Game(gid, tip['league'], actual_start.isoformat(), home, away, ids['home'], ids['away'],
                teams['home']['team'].get('abbreviation', ''), teams['away']['team'].get('abbreviation', ''),
                'final', season, scores['home'], scores['away'], neutral=competition.get('neutralSite') is True,
                game_type=game_type, source=url,
                fetched_at=meta['fetched_at'], context=context)


def _original(tips, existing):
    """Combine compatible original snapshots without guessing absent team IDs."""
    identities = [_identity(tip) for tip in tips]
    starts = [i[3] for i in identities]
    if len({i[:3] for i in identities}) != 1 or (max(starts)-min(starts)).total_seconds() > 1800:
        raise ValueError('conflicting_original_identities')
    tip = dict(tips[starts.index(min(starts))])
    tip.pop('_source_schedule_start', None)
    schedule_flipped = False
    if existing is not None:
        gid_t, home_t, away_t, _ = _identity(tip)
        is_college = tip.get('league') in ('NCAAM', 'NCAAW', 'NCAAF')
        tolerance = (
            21600 if (existing.start.endswith('00:00Z') or existing.start.endswith('00:00:00Z'))
            else (7200 if (is_college and getattr(existing, 'neutral', False) is True) else 1800)
        )
        exact_sides = (
            existing.id == gid_t
            and (existing.home == home_t or (is_college and _canon_team_name(existing.home) == _canon_team_name(home_t)))
            and (existing.away == away_t or (is_college and _canon_team_name(existing.away) == _canon_team_name(away_t)))
        )
        swapped_college_sides = (
            is_college
            and getattr(existing, 'neutral', False) is True
            and existing.id == gid_t
            and _canon_team_name(existing.home) == _canon_team_name(away_t)
            and _canon_team_name(existing.away) == _canon_team_name(home_t)
        )
        if swapped_college_sides and not exact_sides:
            schedule_flipped = True
        if ((not exact_sides and not swapped_college_sides)
                or existing.league != tip['league']
                or any(abs((parse_time(existing.start)-start).total_seconds()) > tolerance for start in starts)):
            raise ValueError('conflicting_schedule_identity')
        tip['_source_schedule_start'] = existing.start
    elif len(set(starts)) != 1:
        raise ValueError('conflicting_original_identities')
    for side in ('home', 'away'):
        ids = {_identifier(t[side + '_id']) for t in tips if t.get(side + '_id') is not None}
        if existing is not None:
            ex_side = ('away' if side == 'home' else 'home') if schedule_flipped else side
            ids.add(_identifier(getattr(existing, ex_side + '_id')))
        if len(ids) > 1:
            raise ValueError('conflicting_original_team_ids')
        if ids:
            tip[side + '_id'] = ids.pop()
    from .contracts import split_market
    if any(split_market(t.get('market', ''))[0] != 'full_game' for t in tips if t.get('market')):
        tip['requires_scoped_scores'] = True
    return tip


def _scope_report(tips):
    scopes = set()
    for tip in tips:
        try:
            scope, _ = split_market(tip['market'])
        except (KeyError, ValueError, TypeError):
            scope = 'unsupported_contract'
        if scope != 'full_game':
            scopes.add(scope)
    return sorted(scopes)


def recover_pending_espn(games, bets, decisions, *, data_dir=DATA, fetcher=None, now=None, max_games=12):
    """Return recovered sports records/status; never read or modify wager storage.

    Twelve exact events and four concurrent requests maximum per cycle. Source
    failures back off for 300 seconds; archived finals replay before backoff.
    """
    fixed_now = now is not None
    now = now or utcnow()
    data = Path(data_dir)
    pending, problems = defaultdict(list), []
    quarantined = set()
    mapping = {game.id: game for game in games}
    for source, rows in (('bet', bets), ('decision', decisions)):
        for row in rows:
            tip = row.get('payload', {})
            if not isinstance(tip, dict) or row.get('status') != 'open':
                continue
            gid = tip.get('game_id')
            prefix = gid.split(':', 1)[0] if isinstance(gid, str) else None
            # A malformed league must not hide a conflicting original from
            # the valid record for this same event. Settlement matches by ID.
            if tip.get('league') not in LEAGUE_PATHS and prefix not in LEAGUE_PATHS:
                continue
            if source == 'bet' and (tip.get('ledger_contract') != 'sportsbook' or 'polymarket' in row.get('platform', '').lower()):
                continue
            try:
                identity = _identity(tip)
                # Include future originals until all same-event records have
                # been checked for conflicts with one another and the Game.
                pending[identity[0]].append(tip)
            except (ValueError, KeyError, TypeError, AttributeError):
                if isinstance(gid, str):
                    quarantined.add(gid)
                problems.append({'game_id': gid, 'state': 'invalid_original_identity'})
    for gid in quarantined:
        if gid in mapping:
            mapping[gid] = deepcopy(mapping[gid])
            mapping[gid].context['espn_settlement_pending'] = True
    folder = data / 'espn_settlement'
    state_path = folder / 'recovery.json'
    try:
        previous = json.loads(state_path.read_text())
    except (OSError, ValueError):
        previous = {}
    attempts = previous.get('attempts', {}) if isinstance(previous, dict) else {}
    if not isinstance(attempts, dict):
        attempts = {}
    tasks, cached_recovered = [], 0
    for gid, tips in sorted(pending.items(), key=lambda pair: _identity(pair[1][0])[3]):
        existing = mapping.get(gid)
        if existing is not None:
            existing = deepcopy(existing)
            existing.context['espn_settlement_pending'] = True
            mapping[gid] = existing
        if gid in quarantined:
            continue
        try:
            tip = _original(tips, existing)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            problems.append({'game_id': gid, 'state': 'conflicting_original_identities', 'error': str(exc)[:200]})
            continue
        if _identity(tip)[3] >= now:
            if existing is not None and existing.state == 'final':
                problems.append({'game_id': gid, 'state': 'original_game_not_started'})
            elif existing is not None:
                existing.context.pop('espn_settlement_pending', None)
            continue
        prior = attempts.get(gid, {})
        if not isinstance(prior, dict):
            prior = {}
        source = prior.get('source') or (existing.context.get('official_result') if existing else None) or {}
        try:
            sha = source['sha256']
            if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
                raise ValueError('invalid_archive_hash')
            relative = 'espn_settlement/sources/' + sha + '.json'
            if source.get('archive') != relative:
                raise ValueError('invalid_archive_path')
            path = data / relative
            if path.stat().st_size > MAX_BODY_BYTES:
                raise ValueError('invalid_result_body')
            sch_start = tip.get('_source_schedule_start')
            if sch_start is None and gid not in mapping:
                try:
                    c_date = json.loads(path.read_bytes())['header']['competitions'][0]['date']
                    tol = 21600 if tip.get('league') in ('NCAAF', 'NCAAM', 'NCAAW') else 1800
                    if abs((parse_time(c_date) - _identity(tip)[3]).total_seconds()) <= tol:
                        sch_start = c_date
                except Exception:
                    pass
            archived = parse_summary(path.read_bytes(), source, tip, now, scheduled_start=sch_start)
            archived.context['official_result']['archive'] = relative
            mapping[gid] = archived
            cached_recovered += 1
            missing = [s for s in _scope_report(tips) if s not in archived.context.get('segment_scores', {})]
            problems.append({'game_id': gid, 'state': 'partial_result_recovered' if missing else 'official_final_recovered',
                             'reused_archived_evidence': True, 'source': archived.context['official_result'], 'missing_scopes': missing})
            continue
        except (OSError, KeyError, ValueError, TypeError):
            pass
        try:
            backed_off = parse_time(prior['next_attempt_at']) > now
        except (KeyError, ValueError, TypeError, AttributeError):
            backed_off = False
        if backed_off:
            problems.append({'game_id': gid, 'state': 'retry_backoff', 'next_attempt_at': prior['next_attempt_at'], 'last_error': prior.get('error')})
            continue
        if len(tasks) >= max(1, min(int(max_games), 12)):
            problems.append({'game_id': gid, 'state': 'deferred_batch_limit'})
            continue
        tasks.append((gid, tip))
    owned_fetcher = fetcher is None and bool(tasks)
    if owned_fetcher:
        fetcher = Fetcher(data)
        fetcher.client.timeout = 5.0

    def fetch(task):
        gid, tip = task
        url = _url(tip)
        try:
            raw, meta = fetcher.get(url, ttl=300)
            # Network batches can complete more than five seconds after the
            # cycle began; an explicitly supplied test clock stays fixed.
            sch_start = tip.get('_source_schedule_start')
            if sch_start is None and gid not in mapping:
                try:
                    c_date = json.loads(raw)['header']['competitions'][0]['date']
                    tol = 21600 if tip.get('league') in ('NCAAF', 'NCAAM', 'NCAAW') else 1800
                    if abs((parse_time(c_date) - _identity(tip)[3]).total_seconds()) <= tol:
                        sch_start = c_date
                except Exception:
                    pass
            game = parse_summary(raw, meta, tip, now if fixed_now else utcnow(), scheduled_start=sch_start)
            archive = folder / 'sources' / (meta['sha256'] + '.json')
            if archive.exists():
                if archive.stat().st_size > MAX_BODY_BYTES or hashlib.sha256(archive.read_bytes()).hexdigest() != meta['sha256']:
                    raise ValueError('immutable_result_archive_corrupt')
            else:
                archive.parent.mkdir(parents=True, exist_ok=True)
                atomic_bytes(archive, raw)
            game.context['official_result']['archive'] = str(archive.relative_to(data))
            missing = [s for s in _scope_report(pending[gid]) if s not in game.context.get('segment_scores', {})]
            return gid, game, {'state': 'partial_result_recovered' if missing else 'official_final_recovered',
                               'source': game.context['official_result'], 'missing_scopes': missing}
        except Exception as exc:
            return gid, None, {'state': 'result_source_unresolved', 'error': str(exc)[:200] if isinstance(exc, ValueError) else type(exc).__name__, 'url': url}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(fetch, tasks))
    finally:
        if owned_fetcher:
            fetcher.client.close()
    for gid, game, result in results:
        old = attempts.get(gid, {})
        count = old.get('count', 0) if isinstance(old, dict) else 0
        count = count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else 0
        attempts[gid] = {**result, 'count': count + 1, 'last_attempt_at': now.isoformat(),
                         'next_attempt_at': (now + timedelta(seconds=300)).isoformat()}
        history = folder / 'attempts' / (gid.replace(':', '-') + '-' + now.strftime('%Y%m%dT%H%M%S%fZ') + '.json')
        history.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(history, {'game_id': gid, **attempts[gid]})
        attempts[gid]['attempt_evidence'] = str(history.relative_to(data))
        if game is not None:
            mapping[gid] = game
        problems.append({'game_id': gid, **result})
    unresolved = sum(row['state'] != 'official_final_recovered' for row in problems)
    report = {'state': 'degraded' if unresolved else 'healthy', 'unresolved_count': unresolved,
              'version': VERSION, 'checked_at': now.isoformat(),
              'pending_started_games': sum(any(_identity(tip)[3] < now for tip in tips) for tips in pending.values()),
              'requested_games': len(tasks), 'recovered_games': cached_recovered + sum(game is not None for _, game, _ in results),
              'cached_recovered_games': cached_recovered, 'rows': problems, 'attempts': attempts,
              'claim': 'Official full-game result recovery only; original tickets unchanged. Period settlement remains independently scoped.'}
    folder.mkdir(parents=True, exist_ok=True)
    atomic_json(state_path, report)
    return list(mapping.values()), report
