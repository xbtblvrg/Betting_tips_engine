"""Platform adapters and strict matching. Public data reads only; no order API."""
from __future__ import annotations
from dataclasses import dataclass,asdict
from datetime import timedelta, datetime, timezone
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import Counter
import json,re,hashlib,unicodedata,math
from .domain import Game,utcnow,parse_time,LEAGUES
from .contracts import _enable_extended_game_leagues
_enable_extended_game_leagues()
from . import domain as _domain
# `LEAGUES` above was bound before extended leagues were enabled; union the live
# post-extension universe and pin NCAAW (extended league, CWBB series) explicitly.
SUPPORTED_MODEL_LEAGUES = frozenset((*LEAGUES, *tuple(getattr(_domain, 'LEAGUES', ()) or ()),
                                     'LALIGA', 'BUNDESLIGA', 'SERIEA', 'UEL', 'CHALLENGER', 'NCAAW'))
from .providers import Fetcher,DATA
from .team_identity import exact_team_name_match, team_name_variants, strip_gender_marker

@dataclass
class Market:
    id:str
    game_id:str
    league:str
    kind:str
    side:str
    line:float|None
    selection:str
    platform:str
    url:str
    token:str
    condition_id:str
    description:str
    fee_rate:float
    fee_exponent:float
    minimum_notional:float
    market_start:str
    fetched_at:str
    metadata:dict
    def dict(self):return asdict(self)

@dataclass
class Quote:
    market_id:str
    token:str
    price:float
    fee_per_share:float
    effective_cost:float
    available_shares:float
    minimum_notional:float
    fetched_at:str
    source_timestamp:str
    status:str='current'
    def dict(self):return asdict(self)

ALIASES={'la':'losangeles','st':'saint'}
def normalize(s):
    s=unicodedata.normalize('NFKD',strip_gender_marker(s)).encode('ascii','ignore').decode().lower()
    s=s.replace('l.a.','los angeles').replace('l.a.','los angeles')
    return re.sub(r'[^a-z0-9]','',s)

def team_matches(label,name,abbr=''):
    a,b=normalize(label),normalize(name)
    if not a:return False
    if exact_team_name_match(label,name) or (abbr and a==normalize(abbr)):return True
    # Exact mascot suffix, at least 4 characters; no approximate/fuzzy matching.
    if len(a)>=4 and b.endswith(a):return True
    return a.replace('la','losangeles',1)==b if a.startswith('la') else False

def tennis_player_matches(label, name):
    """Robust bidirectional tennis player name matcher for ATP/WTA/Challenger.
    Handles 'Djokovic N.' vs 'Novak Djokovic', 'Lastname, Firstname', and standard initial conventions.
    """
    if not label or not name:
        return False
    if exact_team_name_match(label, name):
        return True
    def _tokens(text):
        # Fold diacritics (Báez -> baez), drop parenthesised/bracketed country
        # codes and seeds ('(ARG)', '[3]') that would make both players match,
        # and join apostrophe surnames (O'Connell -> oconnell).
        folded = unicodedata.normalize('NFKD', str(text)).encode('ascii', 'ignore').decode().lower()
        folded = re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', folded)
        folded = re.sub(r"['`]", '', folded)
        return {w for w in re.split(r'[^a-z0-9]+', folded) if len(w) >= 3}
    tokens_l = _tokens(label)
    tokens_n = _tokens(name)
    if tokens_l and tokens_n and (tokens_l & tokens_n):
        return True
    return False

def _stake_contract_key(market):
    # Keep raw JSON identity hashable even for a malformed neighboring offer.
    # Status and exact outcomes bind tab/support attribution to the same offer.
    return json.dumps([market.get('id'), market.get('name'), market.get('specifiers'),
                       market.get('status'), market.get('outcomes')],
                      sort_keys=True, separators=(',', ':'), ensure_ascii=True)


PROP_EXCLUSIONS = (
    'corner', 'corners', 'booking', 'bookings', 'card', 'cards',
    'penalty', 'penalties', 'foul', 'fouls', 'throw in', 'throw-in',
    'free kick', 'goal kick', 'offside', 'offsides', 'tackle', 'tackles',
    'shot', 'shots', 'save', 'saves', 'touchdown', 'touchdowns',
    'rebound', 'rebounds', 'assist', 'assists', 'steal', 'steals',
    'turnover', 'turnovers', 'block', 'blocks', 'strikeout', 'strikeouts',
    'hit', 'hits', 'error', 'errors', 'home run', 'homerun'
)

# Whole-token matching: substring matching rejected legitimate team-scoped
# markets whose team names embed a prop token (e.g. 'Cardinals' -> 'card',
# 'Whitworth' -> 'hit').
_PROP_EXCLUSION_RE = re.compile(
    r'(?<![a-z0-9])(?:'
    + '|'.join(re.escape(p) for p in sorted(PROP_EXCLUSIONS, key=len, reverse=True))
    + r')(?![a-z0-9])'
)


def _stake_contract_rejection(market):
    outcomes = market.get('outcomes')
    if outcomes is not None and (not isinstance(outcomes, list) or any(not isinstance(o, dict) for o in outcomes)):
        return 'invalid_outcomes_type'
    if market.get('specifiers') is not None and not isinstance(market['specifiers'], str):
        return 'invalid_specifiers_type'
    if (not isinstance(market.get('name'), str)
            or isinstance(market.get('id'), (dict, list))):
        return 'invalid_market_identity'
    name_lower = str(market.get('name') or '').lower()
    cleaned = re.sub(r'\(incl\.\s*overtime\s*(?:and|&)\s*penalties\)', '', name_lower).strip()
    if _PROP_EXCLUSION_RE.search(cleaned):
        return 'unsupported_statistical_prop'
    return None


_TENNIS_LEAGUES = frozenset(('ATP', 'WTA', 'CHALLENGER'))


def _stake_participant_side(label, game):
    """Map a Stake participant label to 'home'/'away'.

    Team sports keep the strict team matcher with its historical precedence.
    Tennis feeds render players as 'Lastname, Firstname' or 'Lastname F.'
    while schedules use 'Firstname Lastname'; tennis therefore also uses the
    player matcher and requires the label to identify exactly one player.
    """
    home = team_matches(label, game.home, game.home_abbr)
    away = team_matches(label, game.away, game.away_abbr)
    if str(getattr(game, 'league', '') or '').upper() not in _TENNIS_LEAGUES:
        return 'home' if home else 'away' if away else None
    home = home or tennis_player_matches(label, game.home)
    away = away or tennis_player_matches(label, game.away)
    return 'home' if home and not away else 'away' if away and not home else None


def _stake_categorical_side(base, name, game):
    if base in ('odd_even', 'both_score'):
        side = name.lower()
        return side if side in (('odd', 'even') if base == 'odd_even' else ('yes', 'no')) else None
    if base == 'double_chance':
        labels = name.split(' or ')
        sides = ['draw' if label == 'Draw' else _stake_participant_side(label, game) for label in labels]
        return {frozenset(('home', 'draw')): 'home_draw', frozenset(('away', 'draw')): 'away_draw',
                frozenset(('home', 'away')): 'home_away'}.get(frozenset(sides)) if len(sides) == 2 else None
    team = re.sub(r'\s*\([+-]?\d+(?:\.\d+)?\)\s*$', '', name) if base in ('spreads', 'set_handicap') else name
    return ('draw' if base == 'three_way' and name == 'Draw' else _stake_participant_side(team, game))


def _stake_joint_side(base, name, game):
    """Parse the exact composite outcome labels used by Stake.

    The returned value is deliberately canonical and contains no odds-derived
    inference.  The eventual probability is calculated jointly from the
    scope-matched score distribution in ``contracts.contract_value``.
    """
    if base == 'winner_total':
        parts=re.split(r'\s*&\s*',str(name),maxsplit=1)
        if len(parts)!=2:return None
        outcome,total=parts
        side=_stake_categorical_side('three_way',outcome.strip(),game)
        if side is None:return None
        mt=re.fullmatch(r'(Over|Under)\s+([+-]?\d+(?:\.\d+)?)',total.strip(),re.I)
        return f'{side}_{mt[1].lower()}' if mt else None
    if base == 'exact_total':
        mt=re.fullmatch(r'(Over|Under|Exact)\s+([+-]?\d+(?:\.\d+)?)',str(name).strip(),re.I)
        return mt[1].lower() if mt else None
    if base == 'exact_score':
        return str(name).strip() if re.fullmatch(r'\d+:\d+',str(name).strip()) else None
    return None


def _clean_pm_team(label, league):
    text = str(label or '')
    return re.sub(r'\s*\(W\)\s*$', '', text, flags=re.I) if league == 'NCAAW' else text


def _pm_label_side(label, g):
    """Map a Polymarket participant label to 'home'/'away' (or None).

    Team sports keep the exclusive strict team matcher. Tennis labels use
    'Firstname Lastname' while schedules use 'Lastname F.', so tennis reuses
    the Stake participant resolver, which requires exactly one player match.
    """
    clean = _clean_pm_team(label, g.league)
    if str(getattr(g, 'league', '') or '').upper() in _TENNIS_LEAGUES:
        return _stake_participant_side(clean, g)
    hs = team_matches(clean, g.home, g.home_abbr)
    aws = team_matches(clean, g.away, g.away_abbr)
    return 'home' if hs and not aws else ('away' if aws and not hs else None)


def _event_start(event):
    # Single source of truth for a Polymarket event's start. Sports events may
    # omit the event-level startTime and carry it only on markets[0].gameStartTime;
    # discovery's horizon gate and schedule matching must apply the same fallback,
    # otherwise discovery silently drops events that match_event would accept.
    return parse_time(event.get('startTime') or event['markets'][0]['gameStartTime'])

def match_event(event,games,league):
    try:start=_event_start(event)
    except (ValueError,KeyError,IndexError,TypeError):return None
    teams=event.get('teams',[])
    home=[t for t in teams if t.get('ordering')=='home'];away=[t for t in teams if t.get('ordering')=='away']
    if len(home)!=1 or len(away)!=1:return None
    tennis=str(league or '').upper() in _TENNIS_LEAGUES
    def agrees(t,g,side):
        labels=[t.get(k,'') for k in ('name','alias','abbreviation')]
        if tennis:return any(_pm_label_side(label,g)==side for label in labels)
        name,abbr=(g.home,g.home_abbr) if side=='home' else (g.away,g.away_abbr)
        return any(team_matches(_clean_pm_team(label,league),name,abbr) for label in labels)
    def candidates(lg):
        return [g for g in games if g.league==lg and abs((parse_time(g.start)-start).total_seconds())<=900 and agrees(home[0],g,'home') and agrees(away[0],g,'away')]
    matches=candidates(league)
    if not matches and str(league or '').upper()=='ATP':
        # Polymarket publishes ATP Challenger-tier matches inside its ATP series;
        # bind them to the CHALLENGER schedule only when no exact ATP game matches.
        matches=candidates('CHALLENGER')
    return matches[0] if len(matches)==1 else None

def parse_market(event,m,g,fetched_at):
    if not(m.get('active') and not m.get('closed') and m.get('acceptingOrders')):return [],'inactive'
    kind=m.get('sportsMarketType');desc=m.get('description','');question=m.get('question','')
    if kind not in ('moneyline','spreads','totals'):return [],'unsupported_market'
    # Full-game prices only; no regulation-only/period market substituted.
    if re.search(r'\b(?:half|quarters?|innings?|periods?|regulation|f[135]|[12]h|q[1-4]|p[1-3])\b',(question+' '+event.get('title','')).lower()):return [],'period_market'
    try:
        outcomes=json.loads(m['outcomes']) if isinstance(m['outcomes'],str) else m['outcomes'];tokens=json.loads(m['clobTokenIds']) if isinstance(m['clobTokenIds'],str) else m['clobTokenIds']
        if len(outcomes)!=2 or len(tokens)!=2:return [],'not_binary'
        line=float(m['line']) if m.get('line') is not None else None
        fees=m.get('feeSchedule')
        if m.get('feesEnabled') and (not fees or 'rate' not in fees):return [],'unknown_fees'
        rate=float(fees['rate']) if m.get('feesEnabled') else 0.;exponent=float((fees or {}).get('exponent',1))
        if exponent!=1:return [],'unsupported_fee_formula'
    except (ValueError,TypeError,KeyError,json.JSONDecodeError):return [],'schema_error'
    sides=[]
    for outcome in outcomes:
        if kind=='totals':side={'over':'over','under':'under'}.get(outcome.lower())
        else:
            side=_pm_label_side(outcome,g)
        if not side:return [],'unmatched_outcome'
        sides.append(side)
    if len(set(sides))!=2:return [],'duplicate_outcomes'
    if kind!='moneyline' and (line is None or line%1==0):return [],'integer_line_needs_settlement_rule'
    if kind=='spreads':
        anchor=re.search(r'^Spread:\s*(.*?)\s*\(([+-]?\d+(?:\.\d+)?)\)',question)
        tennis_game=str(g.league or '').upper() in _TENNIS_LEAGUES
        if not anchor or not ((_pm_label_side(anchor[1],g)==sides[0]) if tennis_game else team_matches(_clean_pm_team(anchor[1],g.league),g.home if sides[0]=='home' else g.away,g.home_abbr if sides[0]=='home' else g.away_abbr)):return [],'spread_anchor_ambiguous'
        if float(anchor[2])!=line:return [],'line_conflict'
        # Explicit numerical description must agree with the structured line.
        described=re.search(r'win(?:s)?(?: the game)? by (\d+(?:\.\d+)?) or more',desc,re.I)
        more=re.search(r'win(?:s)?(?: the game)? by more than (\d+(?:\.\d+)?)',desc,re.I)
        if line<0:
            if described and float(described[1])!=int(abs(line))+1:return [],'description_line_conflict'
            if more and float(more[1])!=abs(line):return [],'description_line_conflict'
    result=[]
    for i,(outcome,side,token) in enumerate(zip(outcomes,sides,tokens)):
        actual_line=(line if i==0 else -line) if kind=='spreads' else line
        selection=(g.home if side=='home' else g.away) if kind=='moneyline' else ((g.home if side=='home' else g.away)+f' {actual_line:+g}' if kind=='spreads' else ('Over ' if side=='over' else 'Under ')+f'{line:g}')
        result.append(Market(id=f'polymarket:{m["id"]}:{i}',game_id=g.id,league=g.league,kind=kind,side=side,line=actual_line,selection=selection,platform='Polymarket',url='https://polymarket.com/event/'+event['slug'],token=token,condition_id=m['conditionId'],description=desc,fee_rate=rate,fee_exponent=exponent,minimum_notional=float(m.get('orderMinSize') or 0),market_start=g.start,fetched_at=fetched_at,metadata={'raw_market_id':m['id'],'event_id':event['id'],'fee_source':'Gamma feeSchedule','fee_schedule':fees,'tie_payout':.5 if '50-50' in desc else None}))
    return result,None

class Polymarket:
    def __init__(self,fetcher=None):self.fetcher=fetcher or Fetcher()
    def discover(self,games,horizon=48):
        now=utcnow()
        # Weekly-cadence football (NFL and college) needs the 72h window; a 48h
        # default silently drops Saturday/Sunday slates discovered mid-week.
        weekly_football=('NFL','NCAAF')
        # Tennis slates are sparse (off-season exhibitions, single-venue finals);
        # a 48h default silently drops every game when the next round is 2-3 days out.
        # College basketball has thin midweek slates (exam break, holidays) with
        # the bulk of games on weekends; a 48h default silently empties NCAAM/NCAAW
        # while 72h-window monitors still count a full slate.
        college_hoops=('NCAAM','NCAAW')
        sparse_slate=frozenset(weekly_football)|frozenset(college_hoops)|_TENNIS_LEAGUES
        def horizon_for(league):
            if isinstance(horizon, dict):
                return float(horizon.get(league, 72 if league in sparse_slate else 48))
            if league in sparse_slate and horizon == 48:
                return 72.0
            return float(horizon)
        markets=[];issues=[];events=[]
        sports,meta=self.fetcher.json('https://gamma-api.polymarket.com/sports',3600)
        def league_events(s):
            allrows=[]
            # Pagination is bounded and truncation is surfaced, not silent.
            for offset in range(0,1000,100):
                url=f'https://gamma-api.polymarket.com/events?closed=false&limit=100&series_id={s["series"]}&offset={offset}'
                d,m=self.fetcher.json(url,120)
                allrows.extend((e,m) for e in d)
                if len(d)<100:return allrows,False
            return allrows,True
        POLYMARKET_SPORT_ALIASES={'CFB':'NCAAF','CBB':'NCAAM','NCAAB':'NCAAM','CWBB':'NCAAW','WCBB':'NCAAW','NCAAWB':'NCAAW',
                                  'LAL':'LALIGA','BUN':'BUNDESLIGA','SEA':'SERIEA','UEL':'UEL','EUROPA':'UEL'}
        def _pm_league(s):
            raw=str(s.get('sport') or '').upper()
            return POLYMARKET_SPORT_ALIASES.get(raw,raw)
        # Gate on the full supported universe: the module-level LEAGUES binding is the
        # core set imported before extended game leagues are enabled.
        wanted=[s for s in sports if _pm_league(s) in SUPPORTED_MODEL_LEAGUES]
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures={pool.submit(league_events,s):_pm_league(s) for s in wanted}
            for f in as_completed(futures):
                league=futures[f]
                try:rows,truncated=f.result()
                except Exception as e:issues.append({'league':league,'reason':'source_error','detail':str(e)});continue
                if truncated:issues.append({'league':league,'reason':'pagination_limit'})
                for e,m in rows:
                    try:start=_event_start(e)
                    except (ValueError,KeyError,IndexError,TypeError):continue
                    if not now<start<=now+timedelta(hours=horizon_for(league)):continue
                    g=match_event(e,games,league)
                    if not g:issues.append({'league':league,'event':e.get('title'),'reason':'unmatched_schedule'});continue
                    if g.state!='scheduled':continue
                    events.append({'league':g.league,'id':e['id'],'game_id':g.id,'title':e['title'],'start':g.start})
                    for raw in e.get('markets',[]):
                        ms,error=parse_market(e,raw,g,m['fetched_at']);markets.extend(ms)
                        if error:issues.append({'league':g.league,'event':e.get('title'),'market':raw.get('question'),'reason':error})
        return list({m.id:m for m in markets}.values()),events,issues
    def quotes(self,markets):
        result={};issues=[];unique={m.token:m for m in markets};tokens=list(unique)
        for pos in range(0,len(tokens),100):
            part=tokens[pos:pos+100]
            try:
                r=self.fetcher.client.post('https://clob.polymarket.com/books',json=[{'token_id':t} for t in part]);r.raise_for_status();books=r.json();fetched=utcnow().isoformat()
                archive=DATA/'quotes';archive.mkdir(parents=True,exist_ok=True);sha=hashlib.sha256(r.content).hexdigest()
                # Retain decision-relevant depth plus a hash of the full response.
                from .io_utils import atomic_json
                evidence={'fetched_at':fetched,'response_sha256':sha,'url':'https://clob.polymarket.com/books','books':[{k:b.get(k) for k in ('market','asset_id','timestamp','hash','min_order_size','tick_size')} | {'best_asks':sorted(b.get('asks',[]),key=lambda a:float(a['price']))[:3]} for b in books]}
                atomic_json(archive/(sha+'.json'),evidence)
                for b in books:
                    token=b.get('asset_id');m=unique.get(token)
                    if not m:continue
                    asks=sorted([(float(x['price']),float(x['size'])) for x in b.get('asks',[]) if 0<float(x['price'])<1 and float(x['size'])>0])
                    if not asks:continue
                    if b.get('market')!=m.condition_id:
                        issues.append({'market':m.id,'reason':'condition_id_mismatch'});continue
                    price,size=asks[0];fee=m.fee_rate*price*(1-price)
                    # Quote top-of-book price only if enough liquidity for $5 plus fees.
                    if size*(price+fee)<5:
                        issues.append({'market':m.id,'reason':'insufficient_top_level_depth'});continue
                    result[m.id]=Quote(m.id,token,price,fee,price+fee,size,m.minimum_notional,fetched,str(b.get('timestamp','')))
            except Exception as e:issues.append({'reason':'orderbook_error','detail':str(e)[:200]})
        return result,issues


_GRADUATION_LEAGUE_ALIASES = {
    'CBB': 'NCAAM', 'NCAAB': 'NCAAM', 'NCAAMB': 'NCAAM',
    'CFB': 'NCAAF',
    'CWBB': 'NCAAW', 'WCBB': 'NCAAW', 'NCAAWB': 'NCAAW',
}


def _graduation_league(value):
    raw = str(value or '').strip().upper()
    return _GRADUATION_LEAGUE_ALIASES.get(raw, raw)


def _graduation_scope(value):
    text = str(value or '').strip().lower()
    text = re.sub(r'^\(?\s*incl\.?\s*', '', text).rstrip(')').strip()
    return re.sub(r'\s+', ' ', text)


def _market_is_graduated(g_meta, league, scope, base, name):
    if (_graduation_league(g_meta.get('league')) != _graduation_league(league)
            or _graduation_scope(g_meta.get('scope')) != _graduation_scope(scope)):
        return False
    stats = g_meta.get('stats', {})
    if isinstance(stats, str):
        try: stats = json.loads(stats)
        except Exception: stats = {}
    raw_names = stats.get('raw_market_names', []) if isinstance(stats, dict) else []
    if name in raw_names:
        return True
    fam = g_meta.get('family')
    sub = g_meta.get('sub_family')
    if base in (fam, sub):
        return True
    if fam == 'american_derivatives':
        if sub == 'team_total' and base in ('home_total', 'away_total'):
            return True
        if sub == 'spreads' and base == 'spreads':
            return True
        if sub == 'totals' and base == 'totals':
            return True
        if sub == 'moneyline' and base in ('moneyline', 'three_way'):
            return True
    elif fam == 'asian_lines' and base in ('spreads', 'totals'):
        return True
    elif fam == 'bivariate_derivatives' and base in ('both_score', 'double_chance'):
        return True
    elif fam == 'totals' and base in ('totals', 'home_total', 'away_total', 'total_sets'):
        return True
    elif fam == 'spreads' and base in ('spreads', 'set_handicap'):
        return True
    elif fam == 'moneyline' and base in ('moneyline', 'three_way'):
        return True
    elif fam == 'tennis_sets':
        if sub in ('spreads', 'set_handicap') and base in ('spreads', 'set_handicap'):
            return True
        if sub in ('totals', 'total_sets') and base in ('totals', 'total_sets'):
            return True
        if sub in ('moneyline', 'three_way') and base in ('moneyline', 'three_way'):
            return True
        if sub == 'exact_score' and base == 'exact_score':
            return True
    elif fam == 'sequence_hazard':
        if sub in ('first_to_score', 'first_team_to_score') and (base in ('moneyline', 'three_way', 'first_to_score') or sub == base):
            return True
    return False


class StakeSportsbook:
    """Read-only adapter for Stake's public Sports Data API.

    The engine deliberately uses this adapter as the recommendation market
    source.  Polymarket lines may be useful as a separate benchmark, but they
    are not interchangeable with a Stake sportsbook line or settlement
    contract.
    """
    BASE = 'https://odds-data.stake.com'
    SPORT_BY_LEAGUE = {
        'NBA': 'basketball', 'WNBA': 'basketball', 'MLB': 'baseball',
        'NHL': 'ice-hockey', 'NFL': 'american-football','NCAAF':'american-football','NCAAM':'basketball','NCAAW':'basketball',
        'MLS': 'soccer', 'EPL': 'soccer', 'UCL': 'soccer',
        'LALIGA': 'soccer', 'BUNDESLIGA': 'soccer', 'SERIEA': 'soccer',
        'ATP': 'tennis', 'WTA': 'tennis', 'CHALLENGER': 'tennis',
    }
    TOURNAMENT_BY_LEAGUE = {
        'NBA':'nba','WNBA':'wnba','MLB':'mlb','NHL':'nhl','NFL':'nfl',
        'NCAAF':'ncaa-regular','NCAAM':'ncaa-regular-season','NCAAW':'ncaa-women-regular-season',
        'MLS':'major-league-soccer','EPL':'premier-league','UCL':'uefa-champions-league',
        'LALIGA':'la-liga','BUNDESLIGA':'bundesliga','SERIEA':'serie-a',
    }
    LEAGUE_PATH = {
        'NBA': 'basketball/usa/nba', 'WNBA': 'basketball/usa/wnba',
        'MLB': 'baseball/usa/mlb', 'NHL': 'ice-hockey/usa/nhl',
        'NFL': 'american-football/usa/nfl',
        'NCAAF':'american-football/usa/ncaa-regular','NCAAM':'basketball/usa/ncaa-regular-season','NCAAW':'basketball/usa/ncaa-women-regular-season',
        'MLS': 'soccer/usa/major-league-soccer',
        'EPL': 'soccer/england/premier-league',
        'UCL': 'soccer/international-clubs/uefa-champions-league',
        'LALIGA': 'soccer/spain/la-liga',
        'BUNDESLIGA': 'soccer/germany/bundesliga',
        'SERIEA': 'soccer/italy/serie-a',
        'ATP': 'tennis/atp', 'WTA': 'tennis/wta', 'CHALLENGER': 'tennis/challenger',
    }
    LEAGUE_SCOPE = {
        'NBA': 'Overtime', 'WNBA': 'Overtime', 'NFL': 'Overtime',
        'MLB': 'Extra Innings', 'NHL': 'Overtime and Penalties','NCAAF':'Overtime','NCAAM':'Overtime','NCAAW':'Overtime',
        'MLS': 'Regular Time', 'EPL': 'Regular Time', 'UCL': 'Regular Time',
        'LALIGA': 'Regular Time', 'BUNDESLIGA': 'Regular Time', 'SERIEA': 'Regular Time',
        'ATP': 'Match', 'WTA': 'Match', 'CHALLENGER': 'Match',
    }

    def __init__(self, fetcher=None,segment_markets=None,full_markets=None):
        self.fetcher = fetcher or Fetcher()
        self.inventory = []
        self.fixture_audit = []
        self.segment_markets=segment_markets or {}
        self.full_markets=full_markets or {}
        self.raw_fixture_markets = {}

    @staticmethod
    def _fixture_teams(name):
        parts = re.split(r'\s+[-–—]\s+', str(name or ''), maxsplit=1)
        return parts if len(parts) == 2 else []

    def _match_fixture(self, fixture, games, league):
        try:
            start = datetime.fromtimestamp(float(fixture['date']) / 1000, tz=timezone.utc)
        except (KeyError, TypeError, ValueError, OSError):
            return None
        if not fixture.get('enabled') or not fixture.get('preMatchEnabled'):
            return None
        if fixture.get('status') not in (None, 'active'):
            return None
        teams = self._fixture_teams(fixture.get('name'))
        if league in ('ATP', 'WTA', 'CHALLENGER'):
            by_id = [g for g in games if g.id == f"{league}:{fixture['id']}"]
            if len(by_id) == 1:
                return by_id[0]
            if len(teams) == 2:
                # Tennis player matching with 4-hour window for match start shifts / delays
                t_matches = [
                    g for g in games
                    if g.league == league
                    and abs((parse_time(g.start) - start).total_seconds()) <= 14400
                    and (
                        (tennis_player_matches(teams[0], g.home) and tennis_player_matches(teams[1], g.away))
                        or (tennis_player_matches(teams[0], g.away) and tennis_player_matches(teams[1], g.home))
                    )
                ]
                if len(t_matches) == 1:
                    return t_matches[0]
        if len(teams) != 2:
            return None
        matches = [
            g for g in games
            if g.league == league
            # Stake and league feeds can differ by a displayed half-hour
            # during schedule normalization. Exact team pairing keeps this
            # wider join unambiguous while retaining a conservative one-hour
            # window.
            and abs((parse_time(g.start) - start).total_seconds()) <= 3600
            and team_matches(teams[0], g.home, g.home_abbr)
            and team_matches(teams[1], g.away, g.away_abbr)
        ]
        # A provider can expose the fixture in away-home display order.  Keep
        # the match only when both sides are unambiguous.
        if not matches:
            matches = [
                g for g in games
                if g.league == league
                and abs((parse_time(g.start) - start).total_seconds()) <= 3600
                and team_matches(teams[0], g.away, g.away_abbr)
                and team_matches(teams[1], g.home, g.home_abbr)
            ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _line_from_outcome(outcome):
        match = re.search(r'\(([+-]?\d+(?:\.\d+)?)\)\s*$', str(outcome.get('name', '')))
        return float(match.group(1)) if match else None

    def _match_seed_fixture_from_outcomes(self,fixture,payload,games,league):
        # A playoff calendar can retain seed placeholders while the same
        # fixture's active Winner contract already names the actual teams.
        # Never infer seeds from time alone or override a conflicting real title.
        teams=self._fixture_teams(fixture.get('name'))
        from .stake_api import seed_title, _seed_team, market_records
        if league not in ('MLB', 'ATP', 'WTA', 'CHALLENGER') or len(teams)!=2 or not seed_title(fixture.get('name')):return None
        named=[name for name in teams if not _seed_team(name)]
        pairs=set()
        winner_titles = ('Winner (Incl. Extra Innings)', 'Winner', 'Match Winner')
        for _,market in market_records(payload):
            if market.get('name') not in winner_titles or market.get('status') not in (None,'active'):continue
            outcomes=market.get('outcomes') or []
            if len(outcomes)!=2 or any(o.get('active') is not True or o.get('status') not in (None,'active') for o in outcomes):continue
            pair=tuple(sorted(str(o.get('name') or '').strip() for o in outcomes))
            if pair[0] and pair[0].casefold()!=pair[1].casefold():pairs.add(pair)
        if len(pairs)!=1:return None
        pair=next(iter(pairs))
        if any(not any(team_matches(name,actual,'') for actual in pair) for name in named):return None
        return self._match_fixture({**fixture,'name':' - '.join(pair)},games,league)

    @staticmethod
    def _total_from_market(market):
        spec = str(market.get('specifiers') or '')
        match = re.search(r'(?:^|\|)total=([+-]?\d+(?:\.\d+)?)', spec)
        if match:
            return float(match.group(1))
        for outcome in market.get('outcomes') or []:
            match = re.search(r'(?:Over|Under)\s+([+-]?\d+(?:\.\d+)?)', str(outcome.get('name', '')), re.I)
            if match:
                return float(match.group(1))
        return None

    @staticmethod
    def _handicap_from_market(market, scope):
        # Stake scopes precede hcp (e.g. periodnr=1|hcp=-0.5). Parse exact
        # keys, never a prefix/sub-string; ambiguous or unsupported specifiers
        # cannot establish a current executable handicap contract.
        raw = market.get('specifiers')
        if not isinstance(raw, str) or not raw or len(raw) > 512:
            return None
        specifiers = {}
        for token in raw.split('|'):
            parts = token.split('=')
            if len(parts) != 2 or not all(parts) or parts[0] in specifiers:
                return None
            specifiers[parts[0]] = parts[1]
        if set(specifiers) - {'hcp', 'periodnr', 'quarternr', 'inningnr', 'setnr', 'halfnr'}:
            return None
        for key, prefix in (('periodnr', 'period_'), ('quarternr', 'quarter_'), ('inningnr', 'inning_'), ('setnr', 'period_'), ('halfnr', 'half_')):
            if key in specifiers and scope.removesuffix('_ot') != prefix + specifiers[key]:
                return None
        value = specifiers.get('hcp', '')
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value):
            return None
        line = float(value)
        if not math.isfinite(line) or not math.isfinite(line * 4) or line * 4 != round(line * 4):
            return None
        if not scope.startswith('half_') and scope != 'full_game' and line * 2 != round(line * 2):
            # Quarter Asian lines split the stake across two contracts; period scopes do not do so.
            return None
        return line

    def _handicap_outcomes_agree(self, outcomes, line, fixture, game):
        # The signed outcome value is authoritative for each selection. The
        # specifier must describe the same two opposite lines, not another
        # market hidden behind a correct-looking display name.
        sides = {}
        for outcome in outcomes:
            name = str(outcome.get('name') or '')
            team = re.sub(r'\s*\([+-]?\d+(?:\.\d+)?\)\s*$', '', name)
            matches = [side for side in ('home', 'away')
                       if team_matches(team, getattr(game, side), getattr(game, side + '_abbr'))]
            actual = self._line_from_outcome(outcome)
            if len(matches) != 1 or matches[0] in sides or actual is None or not math.isfinite(actual) or abs(actual) != abs(line):
                return False
            sides[matches[0]] = actual
        if set(sides) != {'home', 'away'} or sides['home'] != -sides['away']:
            return False
        # hcp is attached to the first listed fixture team; the schedule join
        # can legitimately reverse home/away presentation. Never flip the
        # selection sign to force it to match the independent schedule.
        teams = self._fixture_teams(fixture.get('name'))
        if len(teams) == 2:
            matches = [side for side in ('home', 'away')
                       if team_matches(teams[0], getattr(game, side), getattr(game, side + '_abbr'))]
            if len(matches) == 1 and sides[matches[0]] != line:
                return False
        return True

    def _markets_for_fixture(self, payload, fixture, game, league, fetched_at):
        expected_scope = self.LEAGUE_SCOPE[league]
        fixture_slug = fixture.get('slug') or fixture.get('name', '')
        league_path=fixture.get('league_path') or self.LEAGUE_PATH[league]
        url = f'https://stake.com/sports/{league_path}/{fixture_slug}'
        result = []
        seen = set()
        groups_by_market={}
        from .shadow_market_incubator import load_graduated_markets, get_demoted_segments
        from .scope_markets import named_scopes
        graduated = load_graduated_markets(DATA)
        demoted_segments = get_demoted_segments(DATA)
        named_scope_mapping = named_scopes(league, game.home, game.away)
        for group in payload.get('groups',[]):
            name=str(group.get('name') or '').strip()
            if not name:continue
            entry={'id':group.get('id'),'name':name}
            for bucket in group.get('markets',[]):
                for raw in bucket or []:
                    if raw.get('status') not in (None,'active'):continue
                    key=_stake_contract_key(raw)
                    groups=groups_by_market.setdefault(key,[])
                    if entry not in groups:groups.append(entry)
        for group in payload.get('groups', []):
            for bucket in group.get('markets', []):
                for market in bucket or []:
                    if _stake_contract_rejection(market):
                        continue
                    name = str(market.get('name') or '')
                    if market.get('status') not in (None, 'active'):
                        continue
                    from .overtime_contracts import TITLES, parse_overtime
                    if name in TITLES:
                        aliases = parse_overtime(market, game, fixture, url, fetched_at,
                            self.segment_markets.get((league, 'regulation'), ()),
                            groups_by_market.get(_stake_contract_key(market), []), _stake_contract_key(market))
                        for alias in aliases:
                            if alias.id not in seen:
                                result.append(alias)
                                seen.add(alias.id)
                        continue
                    if expected_scope in ('Overtime', 'Overtime and Penalties', 'Extra Innings'):
                        ot_suffix = f' Total (Incl. {expected_scope})'
                        total_sides = [
                            side for side in ('home', 'away')
                            if any(name == f'{team}{ot_suffix}' for team in team_name_variants(getattr(game, side)))
                            or (name.endswith(ot_suffix) and exact_team_name_match(name[:-len(ot_suffix)], getattr(game, side)))
                        ]
                    else:
                        ot_suffix = f' Total (Incl. {expected_scope})'
                        total_sides = [
                            side for side in ('home', 'away')
                            if any(name in (f'{team}{ot_suffix}', f'{team} Total', f'{team} total') for team in team_name_variants(getattr(game, side)))
                            or (name.endswith(ot_suffix) and exact_team_name_match(name[:-len(ot_suffix)], getattr(game, side)))
                            or (' - ' not in name and name.endswith((' Total', ' total')) and exact_team_name_match(name[:-6], getattr(game, side)))
                        ]
                    total_kind=total_sides[0]+'_total' if len(total_sides)==1 else None
                    full_derived={
                        f'Odd/Even (Incl. {expected_scope})':'odd_even',
                        f'Both Teams to Score (Incl. {expected_scope})':'both_score',
                        f'Double Chance (Incl. {expected_scope})':'double_chance',
                        '1x2 & Total':'winner_total',
                        f'1x2 & Total (Incl. {expected_scope})':'winner_total',
                        f'Winner & Total (Incl. {expected_scope})':'winner_total',
                        f'Total (Over-Exact-Under) (Incl. {expected_scope})':'exact_total',
                        'Correct Score':'exact_score',
                    }
                    if league in ('MLS', 'EPL', 'UCL', 'LALIGA', 'BUNDESLIGA', 'SERIEA'):
                        full_derived.update({
                            '1x2':'three_way',
                            'Draw No Bet':'moneyline',
                            'Both Teams to Score':'both_score',
                            'Double Chance':'double_chance',
                            'Asian Handicap':'spreads',
                            'Asian Total':'totals',
                            # Stake soccer publishes the regular-time over/under
                            # without an '(Incl. Regular Time)' suffix.
                            'Total':'totals',
                        })
                    if league in ('ATP', 'WTA', 'CHALLENGER'):
                        full_derived.update({
                            'Winner': 'moneyline',
                            'Match Winner': 'moneyline',
                            'Game Handicap': 'spreads',
                            'Handicap': 'spreads',
                            'Handicap (Games)': 'spreads',
                            'Total Games': 'totals',
                            'Total': 'totals',
                            'Total (Games)': 'totals',
                            'Total Games (Over/Under)': 'totals',
                            'Total Sets': 'total_sets',
                            'Set Handicap': 'set_handicap',
                        })
                    for meta in graduated.values():
                        if meta.get('league') == league and meta.get('scope') == 'full_game':
                            m_fam = meta.get('family')
                            if m_fam in ('asian_lines', 'spreads'):
                                if 'Asian Handicap' not in named_scope_mapping:
                                    full_derived['Asian Handicap'] = 'spreads'
                                if 'Asian Total' not in named_scope_mapping:
                                    full_derived['Asian Total'] = 'totals'
                            elif m_fam in ('bivariate_derivatives', 'derivatives'):
                                if 'Both Teams to Score' not in named_scope_mapping:
                                    full_derived['Both Teams to Score'] = 'both_score'
                                if 'Double Chance' not in named_scope_mapping:
                                    full_derived['Double Chance'] = 'double_chance'
                            stats = meta.get('stats', {})
                            if isinstance(stats, str):
                                try: stats = json.loads(stats)
                                except Exception: stats = {}
                            raw_names = stats.get('raw_market_names') if isinstance(stats, dict) else None
                            # Graduated evidence may predate raw-name capture (null) or be
                            # malformed; it must never abort discovery for the whole league.
                            if not isinstance(raw_names, (list, tuple)):
                                raw_names = []
                            for rn in raw_names:
                                if not isinstance(rn, str) or not rn:
                                    continue
                                if rn in full_derived or any(p in rn.lower() for p in PROP_EXCLUSIONS):
                                    continue
                                if rn in named_scope_mapping:
                                    continue
                                base = ('exact_total' if 'over-exact-under' in rn.lower() else
                                        'spreads' if 'handicap' in rn.lower() or 'spread' in rn.lower() else
                                        'totals' if 'total' in rn.lower() else
                                        'three_way' if '1x2' in rn.lower() else
                                        'moneyline' if 'winner' in rn.lower() else
                                        'both_score' if 'both' in rn.lower() else
                                        'double_chance' if 'chance' in rn.lower() else 'moneyline')
                                full_derived[rn] = base
                    scope='full_game'
                    is_demoted = False
                    if total_kind or name in {f'{base} (Incl. {expected_scope})' for base in ('Winner','Handicap','Total')} or name in full_derived:
                        base = total_kind or full_derived.get(name) or ('moneyline' if name.startswith('Winner (') else 'spreads' if name.startswith('Handicap (') else 'totals')
                        from .contracts import canonical_segment_aliases
                        cand_segs = canonical_segment_aliases(league, scope, base)
                        is_demoted = bool(cand_segs & set(demoted_segments)) or any(k in demoted_segments for k in (f"{league}|{scope}|{base}", f"{league}|{scope}|{name}"))
                        is_graduated = False if is_demoted else (any(_market_is_graduated(g, league, scope, base, name) for g in graduated.values()) or bool(cand_segs & set(graduated.keys())))
                    else:
                        mapping = dict(named_scope_mapping)
                        if name not in mapping:
                            for meta in graduated.values():
                                if meta.get('league') == league and meta.get('scope') != 'full_game':
                                    stats = meta.get('stats', {})
                                    if isinstance(stats, str):
                                        try: stats = json.loads(stats)
                                        except Exception: stats = {}
                                    raw_names = stats.get('raw_market_names', []) if isinstance(stats, dict) else []
                                    if name in raw_names and not any(p in name.lower() for p in PROP_EXCLUSIONS):
                                        base = ('spreads' if 'handicap' in name.lower() or 'spread' in name.lower() else
                                                'totals' if 'total' in name.lower() else
                                                'moneyline' if 'winner' in name.lower() or '1x2' in name.lower() else
                                                'both_score' if 'both' in name.lower() else
                                                'double_chance' if 'chance' in name.lower() else 'moneyline')
                                        mapping[name] = (meta.get('scope'), base)
                                        break
                        if name not in mapping:continue
                        scope,base=mapping[name]
                        from .contracts import canonical_segment_aliases
                        cand_segs = canonical_segment_aliases(league, scope, base)
                        is_demoted = bool(cand_segs & set(demoted_segments)) or any(k in demoted_segments for k in (f"{league}|{scope}|{base}", f"{league}|{scope}|{name}"))
                        is_graduated = False if is_demoted else (any(_market_is_graduated(g, league, scope, base, name) for g in graduated.values()) or bool(cand_segs & set(graduated.keys())))
                        if base not in self.segment_markets.get((league,scope),()):continue
                    kind=base if scope=='full_game' else f'{scope}:{base}'
                    if league.startswith('NCAA') and scope == 'full_game' and base not in self.full_markets.get(league,()):continue
                    if league in ('LALIGA', 'BUNDESLIGA', 'SERIEA', 'CHALLENGER') and not is_graduated and base not in self.full_markets.get(league, ()):
                        continue
                    line = self._total_from_market(market) if base in ('totals','home_total','away_total','winner_total','exact_total','total_sets') else None
                    handicap = self._handicap_from_market(market, scope) if base in ('spreads','set_handicap') else None
                    if base in ('spreads','set_handicap') and handicap is None:
                        continue
                    if base in ('spreads','set_handicap'):
                        # The API encodes the handicap on each outcome, so use
                        # the actual signed value for that specific selection.
                        line = None
                    outcomes = market.get('outcomes') or []
                    # Observed WNBA Winner & Total includes overtime and has
                    # two winners crossed with Over/Under. Regulation 1x2
                    # remains a distinct six-outcome contract. This recognition
                    # does not waive composite-family validation in the guard.
                    binary_winner_total = (league == 'WNBA' and scope == 'full_game'
                        and name == 'Winner & Total (Incl. Overtime)')
                    if binary_winner_total:
                        if any(o.get('active') is not True or o.get('status') not in (None, 'active')
                               for o in outcomes):
                            continue
                        from .period_contracts import scoped_total_line
                        try:
                            line = scoped_total_line(market.get('specifiers'), scope)
                        except ValueError:
                            continue
                    expected_count = (3 if base in ('three_way','double_chance','exact_total') else
                                      (4 if binary_winner_total else 6) if base == 'winner_total' else None)
                    if ((expected_count is not None and len(outcomes) != expected_count) or
                            (base == 'exact_score' and len(outcomes) < 2) or
                            any(not isinstance(o.get('odds'), (int, float)) or not math.isfinite(o['odds']) or float(o['odds']) <= 1 for o in outcomes)):
                        continue
                    if base in ('spreads','set_handicap') and not self._handicap_outcomes_agree(outcomes, handicap, fixture, game):
                        continue
                    if scope != 'full_game' and base not in ('spreads','set_handicap'):
                        from .period_contracts import scoped_total_line, validate_scoped_specifiers
                        try:
                            if base in ('totals', 'home_total', 'away_total', 'winner_total', 'exact_total', 'total_sets'):
                                line = scoped_total_line(market.get('specifiers'), scope)
                            else:
                                validate_scoped_specifiers(market.get('specifiers'), scope)
                        except ValueError:
                            continue
                    if base in ('totals', 'home_total', 'away_total', 'total_sets'):
                        labels = [re.fullmatch(r'(Over|Under)\s+([+-]?\d+(?:\.\d+)?)',
                                              str(o.get('name') or ''), re.I) for o in outcomes]
                        if (any(label is None for label in labels)
                                or {label[1].lower() for label in labels} != {'over', 'under'}
                                or any(float(label[2]) != line for label in labels)):
                            continue
                    elif base in ('winner_total','exact_total','exact_score'):
                        parsed_sides=[_stake_joint_side(base,str(o.get('name') or ''),game) for o in outcomes]
                        expected = ({'over','under','exact'} if base=='exact_total' else
                            {winner+'_'+total for winner in (('home','away') if binary_winner_total else ('home','away','draw'))
                             for total in ('over','under')} if base=='winner_total' else None)
                        if binary_winner_total and (line is None or not math.isfinite(line)
                                or line < 0 or line % 1 != .5):
                            # Integer/quarter composite totals need an explicit
                            # push/split payout rule before this path can price them.
                            continue
                        if (any(s is None for s in parsed_sides)
                                or (expected is not None and set(parsed_sides)!=expected)
                                or len(set(parsed_sides)) != len(parsed_sides)):
                            continue
                        if base in ('winner_total','exact_total'):
                            described=[]
                            for o in outcomes:
                                match=re.search(r'(?:Over|Under|Exact)\s+([+-]?\d+(?:\.\d+)?)$',str(o.get('name') or ''),re.I)
                                described.append(float(match[1]) if match else None)
                            if line is None or any(value is None or value != line for value in described):
                                continue
                    elif base not in ('spreads','set_handicap'):
                        expected = {'odd', 'even'} if base == 'odd_even' else {'yes', 'no'} if base == 'both_score' else (
                            {'home_draw', 'away_draw', 'home_away'} if base == 'double_chance' else
                            {'home', 'away', 'draw'} if base == 'three_way' else {'home', 'away'})
                        if {_stake_categorical_side(base, str(o.get('name') or ''), game) for o in outcomes} != expected:
                            continue
                    for outcome in outcomes:
                        if outcome.get('active') is not True or outcome.get('status') not in (None, 'active'):
                            continue
                        outcome_name = str(outcome.get('name') or '')
                        if base in ('totals','home_total','away_total','total_sets'):
                            side = 'over' if outcome_name.lower().startswith('over ') else 'under' if outcome_name.lower().startswith('under ') else None
                            actual_line = line
                            explicit = re.fullmatch(r'(?:Over|Under)\s+([+-]?\d+(?:\.\d+)?)', outcome_name, re.I)
                            if not explicit or float(explicit[1]) != line:
                                continue
                        elif base in ('winner_total','exact_total','exact_score'):
                            side = _stake_joint_side(base,outcome_name,game)
                            actual_line = line
                        else:
                            side = _stake_categorical_side(base, outcome_name, game)
                            actual_line = self._line_from_outcome(outcome) if base in ('spreads','set_handicap') else None
                        if side is None or (base in ('totals','home_total','away_total','spreads','winner_total','exact_total','total_sets','set_handicap') and actual_line is None):
                            continue
                        if scope!='full_game' and actual_line is not None and (not math.isfinite(actual_line) or actual_line*2!=round(actual_line*2)):
                            # Quarter Asian lines split the stake across two
                            # contracts; this count-pricing path does not do so.
                            continue
                        key = (game.id, kind, side, actual_line)
                        if key in seen:
                            continue
                        seen.add(key)
                        if base in ('moneyline','three_way'): selection = 'Draw' if side=='draw' else game.home if side == 'home' else game.away
                        elif base == 'spreads': selection = f'{game.home if side == "home" else game.away} {actual_line:+g}'
                        elif base in ('totals','home_total','away_total'): selection = f'{"Over" if side == "over" else "Under"} {actual_line:g}'
                        else:selection=outcome_name
                        composite_raw = {}
                        from .composite_contracts import TITLES, identity as composite_identity
                        if (league,kind) in TITLES and name==TITLES[(league,kind)]:
                            try:composite_identity(league,kind,game.home,game.away,market)
                            except (ValueError,TypeError,KeyError):continue
                            from copy import deepcopy
                            composite_raw={'composite_raw_contract':deepcopy(market)}
                        result.append(Market(
                            id=f'stake:{fixture.get("id", fixture_slug)}:{market.get("id", name)}:{outcome.get("id", outcome_name)}',
                            game_id=game.id, league=league, kind=kind, side=side, line=actual_line,
                            selection=selection, platform='Stake.com', url=url,
                            token=str(outcome.get('id', outcome_name)), condition_id=str(market.get('id', name)),
                            description=name, fee_rate=0., fee_exponent=1., minimum_notional=0.,
                            market_start=game.start, fetched_at=fetched_at,
                            metadata={**composite_raw,'provider': 'stake-sports-data', 'fixture_slug': fixture_slug,
                                      'league_path':league_path,
                                      'stake_market_name': name, 'stake_outcome_name': outcome_name,
                                      'stake_market_groups':groups_by_market.get(_stake_contract_key(market),[]),
                                      'stake_specifiers':market.get('specifiers'),
                                      'stake_contract_identity':_stake_contract_key(market),
                                      'stake_odds': float(outcome['odds']), 'stake_scope': expected_scope if scope=='full_game' else scope,
                                      'model_scope':scope,
                                      'is_graduated': is_graduated,
                                      'is_demoted': is_demoted,
                                      'availability_verified': True},
                        ))
        return result

    def discover(self, games, horizon=48):
        from .stake_api import tournaments,league_fixtures,fixture_bundle,market_records,ALL_LEAGUES
        from .opportunities import active_standard_outcomes
        now=utcnow()
        def horizon_for(league):
            if isinstance(horizon, dict):
                return float(horizon.get(league, 72.0))
            return float(horizon or 72.0)
        self.inventory=[];self.fixture_audit=[];self.schedule_counts={};self.endpoint_audit=[]
        registry,available,registry_sources,issues=tournaments(self.fetcher)
        self.registry_sources=registry_sources
        markets=[];events=[];targets=[]
        def load(league):
            if league not in available:
                # Known pro endpoints still provide coverage during registry failure;
                # college absence is never inferred from that failure.
                if league.startswith('NCAA') or league in ('ATP', 'WTA', 'CHALLENGER'):return league,([],[],[],False)
                return league,league_fixtures(self.fetcher,league)
            if not registry[league] and league == 'NCAAW' and type(self.fetcher).__name__ == 'Fetcher':
                return league,league_fixtures(self.fetcher,league)
            return league,league_fixtures(self.fetcher,league,registry[league])
        for league,(fixtures,sources,errors,ok) in ThreadPoolExecutor(5).map(load,registry):
            issues.extend(errors)
            if ok:self.schedule_counts[league]=len(fixtures)
            league_end=now+timedelta(hours=horizon_for(league))
            for fixture in fixtures:
                start=datetime.fromtimestamp(float(fixture['date'])/1000,tz=timezone.utc)
                if not now<start<=league_end:continue
                enabled=bool(fixture.get('enabled') and fixture.get('preMatchEnabled') and not fixture.get('blacklisted')
                             and fixture.get('status') in (None,'active') and not fixture.get('identity_conflict'))
                game=self._match_fixture(fixture,games,league)
                audit={'league':league,'fixture_id':fixture['id'],'name':fixture.get('name'),'start':start.isoformat(),
                       'matched':game is not None,'active':enabled,'fetched_at':max((r.get('fetched_at','') for r in sources),default=now.isoformat()),
                       'schedule_sources':fixture['schedule_sources'],'schedule_time_comparison':fixture.get('schedule_time_comparison'),
                       'game_id':game.id if game else None}
                self.fixture_audit.append(audit)
                # Fetch disabled fixtures too: inventory and active eligibility are distinct.
                targets.append((league,fixture,game,audit))
        def fetch(target):
            league,fixture,game,audit=target
            try:return target,fixture_bundle(self.fetcher,fixture),None
            except Exception as exc:return target,None,str(exc)[:500]
        for (league,fixture,game,audit),bundle,error in ThreadPoolExecutor(12).map(fetch,targets):
            if error:
                issues.append({'league':league,'event':fixture.get('name'),'reason':'stake_fixture_error','detail':error});continue
            payload,meta,endpoint_audit,responses=bundle
            endpoint_audit.update(league=league,fixture_id=fixture['id']);self.endpoint_audit.append(endpoint_audit)
            issues.extend({**e,'league':league,'event':fixture.get('name')} for e in endpoint_audit['errors'])
            actual=payload['fixture'];active=audit['active'] and endpoint_audit['identity_verified'] and bool(actual.get('enabled') and actual.get('preMatchEnabled') and not actual.get('blacklisted') and actual.get('status') in (None,'active'))
            basis='active_winner_outcome_team_names' if endpoint_audit.get('seed_name_resolution') else 'schedule_team_names'
            if game is None:
                game=self._match_seed_fixture_from_outcomes(fixture,payload,games,league)
                basis='active_winner_outcome_team_names' if game else 'unmatched'
            if game is not None and active:
                try:
                    stake_start=datetime.fromtimestamp(float(actual['startTime'])/1000,tz=timezone.utc)
                    # Provider timestamps may round subsecond precision. A real
                    # schedule conflict needs source reconciliation, not guessed
                    # closing windows or silently relabelled original tickets.
                    mismatch=abs((stake_start-parse_time(game.start)).total_seconds())>1
                except (KeyError,TypeError,ValueError,OverflowError):
                    mismatch=True;stake_start=None
                if mismatch:
                    active=False
                    audit['start_conflict']={'sports_start':game.start,'stake_start':stake_start.isoformat() if stake_start else None}
                    issues.append({'league':league,'event':fixture.get('name'),'reason':'stake_start_mismatch',**audit['start_conflict']})
            audit.update(matched=game is not None,game_id=game.id if game else None,matching_basis=basis,odds_loaded=True,active=active,endpoint_audit=endpoint_audit)
            if game is not None:
                events.append({'league':league,'id':fixture['id'],'game_id':game.id,'title':fixture.get('name'),'start':game.start,'provider':'Stake.com','matching_basis':basis,'matched_teams':[game.home,game.away]})
                if active:
                    self.raw_fixture_markets[game.id] = [raw for _, raw in market_records(payload) if raw.get('status') in (None, 'active')]
            parsed=self._markets_for_fixture(payload,fixture,game,league,meta['fetched_at']) if game and active else []
            for m in parsed:m.metadata.update(matching_basis=basis,fixture_name=fixture.get('name'),matched_teams=[game.home,game.away],api_source=endpoint_audit['responses'][endpoint_audit['selected_endpoint']])
            markets.extend(parsed);supported=Counter(m.metadata['stake_contract_identity'] for m in parsed);seen=set()
            for group,raw in market_records(payload):
                key=_stake_contract_key(raw)
                if key in seen:continue
                seen.add(key);count=len(raw['outcomes']) if isinstance(raw.get('outcomes'),list) else 0;n=supported.get(key,0)
                reason='missing_league_model' if league not in SUPPORTED_MODEL_LEAGUES else 'fixture_inactive' if not active else 'unmatched_fixture' if game is None else 'supported' if n==count and count else 'partially_supported' if n else 'unsupported_or_inactive_contract'
                if rejection := _stake_contract_rejection(raw):
                    n=0;reason=rejection
                self.inventory.append({'league':league,'fixture_id':fixture['id'],'fixture':fixture.get('name'),'market_id':raw.get('id'),'market':raw.get('name'),
                    'specifiers':raw.get('specifiers'),'outcome_count':count,'active_outcomes':active_standard_outcomes(raw) if active and reason != 'invalid_outcomes_type' else 0,'supported_outcomes':n,
                    'reason':reason,'status':raw.get('status'),'fetched_at':meta['fetched_at']})
            self._inventory_swish(payload,fixture,league,meta['fetched_at'])
        return list({m.id:m for m in markets}.values()),events,issues

    def _inventory_swish(self,payload,fixture,league,fetched_at):
        swish=payload.get('swishMarkets') or {}
        for category,rows in swish.items():
            if not isinstance(rows,list):continue
            for market in rows:
                if not isinstance(market,dict):continue
                offers=[o.get(side) for o in market.get('outcomes',[]) for side in ('over','under') if o.get(side) is not None]
                invalid=sum(not isinstance(o,(int,float)) or not math.isfinite(o) or o<=1 for o in offers)
                self.inventory.append({'league':league,'fixture_id':fixture.get('id'),'fixture':fixture.get('name'),
                    'market_id':market.get('id'),'market':market.get('marketName'),'competitor':market.get('competitorName'),
                    'provider_section':'swishMarkets.'+category,'outcome_count':len(offers),'invalid_prices':invalid,
                    'supported_outcomes':0,'reason':'swish_contract_scope_and_model_not_validated','fetched_at':fetched_at})

    def quotes(self, markets):
        result = {}; issues = []
        for market in markets:
            odds = market.metadata.get('stake_odds')
            if not isinstance(odds, (int, float)) or odds <= 1:
                issues.append({'market': market.id, 'reason': 'stake_invalid_odds'})
                continue
            result[market.id] = Quote(
                market_id=market.id, token=market.token, price=1 / float(odds),
                fee_per_share=0., effective_cost=1 / float(odds), available_shares=5 / (1 / float(odds)),
                minimum_notional=0., fetched_at=market.fetched_at, source_timestamp=market.fetched_at,
            )
        return result, issues
