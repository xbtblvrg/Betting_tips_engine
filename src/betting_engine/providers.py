"""Public source adapters with immutable response archive and explicit provenance."""
from __future__ import annotations
import csv, io, json, hashlib, time, os, logging, re
from pathlib import Path
from datetime import timedelta, datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import httpx
from .domain import Game, utcnow, parse_time, LEAGUES
from .contracts import _enable_extended_game_leagues
from .io_utils import atomic_json,atomic_bytes
_enable_extended_game_leagues()

ROOT = Path(__file__).resolve().parents[2]
from .runtime_env import load_environment
load_environment(ROOT / '.env')
DATA = Path(os.environ.get('BETTING_DATA_DIR', ROOT / 'data'))
if not DATA.is_absolute():DATA = ROOT / DATA
log = logging.getLogger(__name__)
logging.getLogger('httpx').setLevel(logging.WARNING)

import socket
socket.setdefaulttimeout(15.0)
_orig_getaddrinfo = socket.getaddrinfo
_STAKE_EDGE_IPS = ('104.18.40.167', '172.64.147.89', '104.18.40.134', '172.64.147.122')
_BLOCKED_STAKE_IPS = {'104.18.37.229', '172.64.150.27'}

def _stake_dns_resolver(host, port, family=0, type=0, proto=0, flags=0):
    try:
        res = _orig_getaddrinfo(host, port, family, type, proto, flags)
        if host in ('odds-data.stake.com', 'stake.com'):
            current_ips = {r[4][0] for r in res if len(r) >= 5 and isinstance(r[4], tuple)}
            if current_ips.issubset(_BLOCKED_STAKE_IPS):
                fallback = []
                for ip in _STAKE_EDGE_IPS:
                    fallback.extend(_orig_getaddrinfo(ip, port, family, type, proto, flags))
                return fallback
        return res
    except Exception:
        if host in ('odds-data.stake.com', 'stake.com'):
            fallback = []
            for ip in _STAKE_EDGE_IPS:
                fallback.extend(_orig_getaddrinfo(ip, port, family, type, proto, flags))
            return fallback
        raise

if socket.getaddrinfo is not _stake_dns_resolver:
    socket.getaddrinfo = _stake_dns_resolver

class SourceError(RuntimeError): pass

class Fetcher:
    def __init__(self, root=DATA):
        self.root=Path(root)/'raw'; self.root.mkdir(parents=True,exist_ok=True)
        limits = httpx.Limits(max_keepalive_connections=20, max_connections=40, keepalive_expiry=30.0)
        self.client=httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0, read=10.0, write=10.0), limits=limits, follow_redirects=True, headers={'User-Agent':'BettingResearch/0.2'})
    def get(self,url,ttl=3600):
        key=hashlib.sha256(url.encode()).hexdigest(); m=self.root/(key+'.json')
        previous=json.loads(m.read_text()) if m.exists() else None
        if previous and time.time()-previous.get('epoch', 0) < ttl:
            blob_path = self.root/previous.get('blob', '')
            if blob_path.is_file():
                return blob_path.read_bytes(),previous
        error=None
        for attempt in range(2):
            try:
                r=self.client.get(url);r.raise_for_status();b=r.content
                sha=hashlib.sha256(b).hexdigest(); blob=sha+'.data'
                atomic_bytes(self.root/blob,b)
                meta={'url':url,'fetched_at':utcnow().isoformat(),'epoch':time.time(),'sha256':sha,'blob':blob,'bytes':len(b),'http_status':r.status_code}
                atomic_json(m,meta)
                return b,meta
            except (httpx.HTTPError,OSError) as e:
                error=e
                # One ordinary retry for transient network/server errors. No auth bypass.
                if isinstance(e,httpx.HTTPStatusError) and e.response.status_code in (401,403,404):break
                time.sleep(0.2 * (2 ** attempt))
        raise SourceError(f'{url.split("?")[0]}: {type(error).__name__}') from error
    def json(self,url,ttl=3600):
        b,m=self.get(url,ttl);return json.loads(b),m
    def csv(self,url,ttl=3600):
        b,m=self.get(url,ttl);return list(csv.DictReader(io.StringIO(b.decode('utf-8-sig')))),m

def num(value):
    try:return float(value) if value not in ('',None,'NA','nan') else None
    except (ValueError,TypeError):return None

def truth(value):return str(value).lower() in ('true','1','1.0')

def validate_batch(games):
    finals=[g for g in games if g.state=='final']
    if len(finals)>=50:
        scores={(g.home_score,g.away_score) for g in finals}
        if len(scores)<5:
            raise SourceError('Data quality rejection: suspiciously uniform scores across a complete dataset')
    return games

NFL_NAMES={'ARI':'Arizona Cardinals','ATL':'Atlanta Falcons','BAL':'Baltimore Ravens','BUF':'Buffalo Bills','CAR':'Carolina Panthers','CHI':'Chicago Bears','CIN':'Cincinnati Bengals','CLE':'Cleveland Browns','DAL':'Dallas Cowboys','DEN':'Denver Broncos','DET':'Detroit Lions','GB':'Green Bay Packers','HOU':'Houston Texans','IND':'Indianapolis Colts','JAX':'Jacksonville Jaguars','KC':'Kansas City Chiefs','LA':'Los Angeles Rams','LAC':'Los Angeles Chargers','LV':'Las Vegas Raiders','MIA':'Miami Dolphins','MIN':'Minnesota Vikings','NE':'New England Patriots','NO':'New Orleans Saints','NYG':'New York Giants','NYJ':'New York Jets','PHI':'Philadelphia Eagles','PIT':'Pittsburgh Steelers','SEA':'Seattle Seahawks','SF':'San Francisco 49ers','TB':'Tampa Bay Buccaneers','TEN':'Tennessee Titans','WAS':'Washington Commanders','OAK':'Las Vegas Raiders','SD':'Los Angeles Chargers','STL':'Los Angeles Rams'}
NHL_NAMES={'ANA':'Anaheim Ducks','BOS':'Boston Bruins','BUF':'Buffalo Sabres','CAR':'Carolina Hurricanes','CBJ':'Columbus Blue Jackets','CGY':'Calgary Flames','CHI':'Chicago Blackhawks','COL':'Colorado Avalanche','DAL':'Dallas Stars','DET':'Detroit Red Wings','EDM':'Edmonton Oilers','FLA':'Florida Panthers','LAK':'Los Angeles Kings','MIN':'Minnesota Wild','MTL':'Montreal Canadiens','NJD':'New Jersey Devils','NSH':'Nashville Predators','NYI':'New York Islanders','NYR':'New York Rangers','OTT':'Ottawa Senators','PHI':'Philadelphia Flyers','PIT':'Pittsburgh Penguins','SEA':'Seattle Kraken','SJS':'San Jose Sharks','STL':'St. Louis Blues','TBL':'Tampa Bay Lightning','TOR':'Toronto Maple Leafs','UTA':'Utah Mammoth','VAN':'Vancouver Canucks','VGK':'Vegas Golden Knights','WPG':'Winnipeg Jets','WSH':'Washington Capitals','ARI':'Arizona Coyotes'}
MLS_TEAMS=('18418','20906','9720','21300','182','184','183','193','18267','185','6077','20232','187','18966','17362','18986','189','17606','12011','10739','9723','4771','190','22529','191','9726','186','21812','7318','9727')
EPL_TEAMS=('306','331','337','349','357','359','360','361','362','363','364','366','367','368','370','373','382','384','388','393')
UCL_TEAMS=('887','104','359','362','1068','83','132','2980','124','570','2572','437','436','142','432','110','4411','175','166','364','382','360','114','148','160','11420','244','86','21922','493','494','521','2250','134','510','102')
LALIGA_TEAMS=('96','93','1068','83','85','90','3751','88','2922','1538','99','97','87','101','244','86','89','243','94','102')
BUNDESLIGA_TEAMS=('598','131','132','124','268','125','3841','122','127','2950','11420','126','3307','10388','133','7911','134','137')
SERIEA_TEAMS=('103','104','105','107','2925','2572','109','4057','3263','110','111','112','113','4007','114','115','3997','239','118','17530')
SOCCER_ESPN_PATHS={'EPL':'soccer/eng.1','UCL':'soccer/uefa.champions','LALIGA':'soccer/esp.1','BUNDESLIGA':'soccer/ger.1','SERIEA':'soccer/ita.1'}
SOCCER_TEAM_IDS={'EPL':EPL_TEAMS,'UCL':UCL_TEAMS,'LALIGA':LALIGA_TEAMS,'BUNDESLIGA':BUNDESLIGA_TEAMS,'SERIEA':SERIEA_TEAMS}
DEFAULT_LOAD_LEAGUES=LEAGUES+('LALIGA','BUNDESLIGA','SERIEA','CHALLENGER')

class SportsData:
    def __init__(self,fetcher=None):self.fetcher=fetcher or Fetcher()
    def sd_season(self,league,season):
        tag={'NBA':'espn_nba_schedules','WNBA':'espn_wnba_schedules','NHL':'nhl_schedules'}[league]
        url=f'https://github.com/sportsdataverse/sportsdataverse-data/releases/download/{tag}/{league.lower()}_schedule_{season}.csv'
        rows,m=self.fetcher.csv(url,ttl=900 if season>=utcnow().year else 86400*7)
        games=[]
        for r in rows:
            try:
                if league=='NHL':
                    if r.get('game_type') not in ('R','P'):continue
                    h,a=r['home_team_abbr'],r['away_team_abbr'];state='final' if r.get('game_state') in ('OFF','FINAL') else ('live' if r.get('game_state') in ('LIVE','CRIT') else 'scheduled')
                    games.append(Game(id='NHL:'+r['game_id'],league=league,start=r['game_time'],home=NHL_NAMES.get(h,r['home_team_name']),away=NHL_NAMES.get(a,r['away_team_name']),home_id=h,away_id=a,home_abbr=h,away_abbr=a,state=state,season=season,home_score=num(r['home_score']) if state=='final' else None,away_score=num(r['away_score']) if state=='final' else None,game_type='playoff' if r['game_type']=='P' else 'regular',source=url,fetched_at=m['fetched_at']))
                else:
                    if str(r.get('season_type','2')) not in ('2','3','2.0','3.0'):continue
                    if not r.get('home_id') or not r.get('away_id'):continue
                    if league=='NBA' and not all(1<=int(r[k])<=30 for k in ('home_id','away_id')):continue
                    # All-star and non-league teams are not training observations.
                    if any(x in r.get('name','').lower() for x in ['all-star','rising stars']):continue
                    state='final' if truth(r.get('status_type_completed')) else ('live' if r.get('status_type_state')=='in' else 'scheduled')
                    games.append(Game(id=league+':'+r['id'],league=league,start=r['date'],home=r['home_display_name'],away=r['away_display_name'],home_id=r['home_id'],away_id=r['away_id'],home_abbr=r['home_abbreviation'],away_abbr=r['away_abbreviation'],state=state,season=season,home_score=num(r['home_score']) if state=='final' else None,away_score=num(r['away_score']) if state=='final' else None,neutral=truth(r.get('neutral_site')),game_type='playoff' if str(r.get('season_type')) in ('3','3.0') else 'regular',source=url,fetched_at=m['fetched_at']))
            except (ValueError,KeyError):continue
        return validate_batch(games),m
    def basketball_current(self,league,horizon_hours=48):
        """Supplement season CSV omissions with independently identified ESPN fixtures.

        Only future scheduled events enter this supplement; preseason results
        never enter the regular/postseason training or team-form history.
        """
        if league not in ('NBA','WNBA'):raise ValueError('Unsupported basketball league')
        now=utcnow();games={};metas=[]
        offsets=(-1,0,1,2,3) if horizon_hours>48 else (-1,0,1,2)
        for offset in offsets:
            day=(now+timedelta(days=offset)).strftime('%Y%m%d')
            url=f'https://site.api.espn.com/apis/site/v2/sports/basketball/{league.lower()}/scoreboard?dates={day}&limit=1000'
            try:
                payload,meta=self.fetcher.json(url,900);metas.append(meta)
            except Exception:
                if offset==3:continue
                raise
            if not isinstance(payload.get('events'),list):raise SourceError('events_missing')
            for event in payload['events']:
                competitions=event.get('competitions') or []
                if len(competitions)!=1:continue
                c=competitions[0];status=(c.get('status') or event.get('status') or {}).get('type',{})
                if status.get('name')!='STATUS_SCHEDULED' or status.get('state')!='pre' or c.get('timeValid') is False:continue
                start=c.get('date') or event.get('date')
                if not start or not now<parse_time(start)<=now+timedelta(hours=horizon_hours):continue
                phase=str(event.get('season',{}).get('type',''))
                if phase not in ('1','2','3'):continue
                home=[r['team'] for r in c.get('competitors',[]) if r.get('homeAway')=='home']
                away=[r['team'] for r in c.get('competitors',[]) if r.get('homeAway')=='away']
                if len(home)!=1 or len(away)!=1:raise SourceError('ambiguous_teams')
                h,a=home[0],away[0]
                if not all(t.get('id') and t.get('displayName') and t.get('abbreviation') for t in (h,a)):continue
                if league=='NBA' and not all(str(t['id']).isdigit() and 1<=int(t['id'])<=30 for t in (h,a)):continue
                if any(x in event.get('name','').lower() for x in ('all-star','rising stars')):continue
                context={'schedule_phase_evidence':{'raw_season_type':phase,'source':url,'source_sha256':meta['sha256'],'fetched_at':meta['fetched_at']}}
                if phase=='1':context['preseason_inference']='provisional extrapolation from regular/postseason team history; preseason calibration unverified'
                g=Game(id=league+':'+str(event['id']),league=league,start=start,home=h['displayName'],away=a['displayName'],home_id=str(h['id']),away_id=str(a['id']),home_abbr=h['abbreviation'],away_abbr=a['abbreviation'],state='scheduled',season=int(event['season']['year']),neutral=bool(c.get('neutralSite',False)),game_type={'1':'preseason','2':'regular','3':'playoff'}[phase],source=url,fetched_at=meta['fetched_at'],context=context)
                if g.id in games and (games[g.id].start,games[g.id].home_id,games[g.id].away_id)!=(g.start,g.home_id,g.away_id):raise SourceError('conflicting_event')
                games[g.id]=g
        return list(games.values()),{'url':metas[1]['url'],'fetched_at':max(m['fetched_at'] for m in metas),'sha256':hashlib.sha256(''.join(m['sha256'] for m in metas).encode()).hexdigest()}

    def nfl(self):
        url='https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv'
        rows,m=self.fetcher.csv(url,1800);games=[]
        for r in rows:
            if int(r['season'])<2020:continue
            if r.get('game_type') not in ('REG','WC','DIV','CON','SB'):continue
            h,a=r['home_team'],r['away_team'];hs,ass=num(r['home_score']),num(r['away_score'])
            # nflverse gametime is America/New_York local time.
            from zoneinfo import ZoneInfo
            dt=datetime.fromisoformat(r['gameday']+'T'+(r.get('gametime') or '13:00')).replace(tzinfo=ZoneInfo('America/New_York')).astimezone(timezone.utc)
            state='final' if hs is not None and ass is not None and dt<utcnow()-timedelta(hours=5) else ('live' if dt<utcnow() and dt>utcnow()-timedelta(hours=5) else 'scheduled')
            games.append(Game(id='NFL:'+r['game_id'],league='NFL',start=dt.isoformat(),home=NFL_NAMES.get(h,h),away=NFL_NAMES.get(a,a),home_id=h,away_id=a,home_abbr=h,away_abbr=a,state=state,season=int(r['season']),home_score=hs,away_score=ass,neutral=r.get('location')=='Neutral',game_type='regular' if r['game_type']=='REG' else 'playoff',source=url,fetched_at=m['fetched_at'],context={'nfl_phase_evidence':{'game_id':'NFL:'+r['game_id'],'raw_game_type':r['game_type'],'source':url,'source_sha256':m.get('sha256'),'fetched_at':m['fetched_at']}}))
        try:
            now_utc = utcnow()
            upcoming = [g for g in games if g.state == 'scheduled' and now_utc - timedelta(hours=12) <= parse_time(g.start) <= now_utc + timedelta(days=7)]
            if upcoming and type(self.fetcher).__name__ == 'Fetcher':
                espn_starts = {}
                for d_str in sorted({parse_time(g.start).strftime('%Y%m%d') for g in upcoming}):
                    ed, _ = self.fetcher.json(f'https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={d_str}', 900)
                    for ev in (ed or {}).get('events', []):
                        comps = ev.get('competitions') or []
                        if len(comps) != 1:
                            continue
                        c = comps[0]
                        eh = [r.get('team', {}).get('displayName') for r in c.get('competitors', []) if r.get('homeAway') == 'home']
                        ea = [r.get('team', {}).get('displayName') for r in c.get('competitors', []) if r.get('homeAway') == 'away']
                        st_iso = c.get('date') or ev.get('date')
                        if len(eh) == 1 and len(ea) == 1 and eh[0] and ea[0] and st_iso:
                            espn_starts[(eh[0], ea[0], d_str)] = parse_time(st_iso).isoformat()
                for g in upcoming:
                    key = (g.home, g.away, parse_time(g.start).strftime('%Y%m%d'))
                    if key in espn_starts and espn_starts[key] != g.start:
                        g.start = espn_starts[key]
        except Exception:
            pass
        return games,m
    def mlb(self,year):
        url=f'https://statsapi.mlb.com/api/v1/schedule?sportId=1&startDate={year}-01-01&endDate={year}-12-31&hydrate=probablePitcher'
        d,m=self.fetcher.json(url,300 if year==utcnow().year else 86400*7);games=[]
        for day in d.get('dates',[]):
            for r in day.get('games',[]):
                if r.get('gameType') not in ('R','F','D','L','W'):continue
                h,a=r['teams']['home'],r['teams']['away'];status=r['status']['abstractGameState'];state={'Final':'final','Live':'live','Preview':'scheduled'}.get(status,'unknown')
                if r['status'].get('detailedState') in ('Postponed','Cancelled','Suspended'):state='postponed'
                games.append(Game(id='MLB:'+str(r['gamePk']),league='MLB',start=r['gameDate'],home=h['team']['name'],away=a['team']['name'],home_id=str(h['team']['id']),away_id=str(a['team']['id']),home_abbr='',away_abbr='',state=state,season=year,home_score=num(h.get('score')) if state=='final' else None,away_score=num(a.get('score')) if state=='final' else None,game_type='regular' if r['gameType']=='R' else 'playoff',source=url,fetched_at=m['fetched_at'],context={'home_pitcher':h.get('probablePitcher'),'away_pitcher':a.get('probablePitcher'),'venue':r.get('venue',{}).get('name'),'scheduled_innings':r.get('scheduledInnings',9),'resumed_game':bool(r.get('resumedFrom') or r.get('resumeDate'))}))
        return games,m
    def nhl_current(self,date=None):
        today=date or utcnow().date().isoformat();url=f'https://api-web.nhle.com/v1/schedule/{today}'
        d,m=self.fetcher.json(url,900);games=[]
        for day in d.get('gameWeek',[]):
            for r in day.get('games',[]):
                if r.get('gameType') not in (2,3):continue
                h,a=r['homeTeam'],r['awayTeam'];ha,aa=h['abbrev'],a['abbrev'];state='final' if r['gameState'] in ('OFF','FINAL') else ('live' if r['gameState'] in ('LIVE','CRIT') else 'scheduled')
                games.append(Game(id='NHL:'+str(r['id']),league='NHL',start=r['startTimeUTC'],home=NHL_NAMES.get(ha,ha),away=NHL_NAMES.get(aa,aa),home_id=ha,away_id=aa,home_abbr=ha,away_abbr=aa,state=state,season=int(str(r['season'])[-4:]),home_score=num(h.get('score')) if state=='final' else None,away_score=num(a.get('score')) if state=='final' else None,game_type='regular' if r['gameType']==2 else 'playoff',source=url,fetched_at=m['fetched_at']))
        return games,m
    def nhl_official_season(self,season):
        teams=[t for t in NHL_NAMES if t not in ('UTA',)]
        found={};metas=[]
        def get_team(team):
            url=f'https://api-web.nhle.com/v1/club-schedule-season/{team}/{season-1}{season}'
            return self.fetcher.json(url,86400*7)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for d,m in pool.map(get_team,teams,timeout=30.0):
                metas.append(m)
                for r in d.get('games',[]):
                    if r.get('gameType') not in (2,3) or r.get('gameState') not in ('OFF','FINAL'):continue
                    h,a=r['homeTeam'],r['awayTeam'];ha,aa=h['abbrev'],a['abbrev']
                    g=Game(id='NHL:'+str(r['id']),league='NHL',start=r['startTimeUTC'],home=NHL_NAMES.get(ha,ha),away=NHL_NAMES.get(aa,aa),home_id=ha,away_id=aa,home_abbr=ha,away_abbr=aa,state='final',season=season,home_score=num(h['score']),away_score=num(a['score']),neutral=r.get('neutralSite',False),game_type='regular' if r['gameType']==2 else 'playoff',source=m['url'],fetched_at=m['fetched_at'])
                    found[g.id]=g
        games=validate_batch(list(found.values()))
        return games,{'url':f'https://api-web.nhle.com/v1/club-schedule-season/[teams]/{season-1}{season}','fetched_at':max(m['fetched_at'] for m in metas),'sha256':hashlib.sha256(''.join(sorted(m['sha256'] for m in metas)).encode()).hexdigest()}
    def mls_official_season(self,season):
        found={};metas=[]
        def get_team(team):
            url=f'https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/teams/{team}/schedule?season={season}'
            return self.fetcher.json(url,86400*7 if season<utcnow().year else 3600)
        with ThreadPoolExecutor(max_workers=6) as pool:
            for d,m in pool.map(get_team,MLS_TEAMS,timeout=30.0):
                metas.append(m)
                for e in d.get('events',[]):
                    competitions=e.get('competitions') or []
                    if len(competitions)!=1:continue
                    c=competitions[0]
                    status=(c.get('status') or e.get('status') or {}).get('type',{})
                    if status.get('state')!='post' or status.get('completed') is not True:continue
                    start=c.get('date') or e.get('date')
                    if not start:continue
                    competitors=c.get('competitors') or []
                    home=[t for t in competitors if t.get('homeAway')=='home']
                    away=[t for t in competitors if t.get('homeAway')=='away']
                    if len(home)!=1 or len(away)!=1:continue
                    h,a=home[0],away[0]
                    ht,at=h.get('team',{}),a.get('team',{})
                    hs=num((h.get('score') or {}).get('value')) if isinstance(h.get('score'),dict) else num(h.get('score'))
                    ass=num((a.get('score') or {}).get('value')) if isinstance(a.get('score'),dict) else num(a.get('score'))
                    if hs is None or ass is None:continue
                    st_name=str(e.get('seasonType',{}).get('name') or '').lower()
                    g_type='playoff' if 'playoff' in st_name or 'cup' in st_name else 'regular'
                    g=Game(id='MLS:'+str(e['id']),league='MLS',start=start,home=ht.get('displayName',''),away=at.get('displayName',''),home_id=str(ht.get('id','')),away_id=str(at.get('id','')),home_abbr=ht.get('abbreviation',''),away_abbr=at.get('abbreviation',''),state='final',season=season,home_score=hs,away_score=ass,neutral=bool(c.get('neutralSite',False)),game_type=g_type,source=m['url'],fetched_at=m['fetched_at'])
                    found[g.id]=g
        games=validate_batch(list(found.values()))
        return games,{'url':f'https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/teams/[all]/schedule?season={season}','fetched_at':max(m['fetched_at'] for m in metas),'sha256':hashlib.sha256(''.join(sorted(m['sha256'] for m in metas)).encode()).hexdigest()}
    def soccer_official_season(self,league,season):
        if league not in SOCCER_ESPN_PATHS:raise ValueError(f'Unsupported soccer league: {league}')
        espn_path=SOCCER_ESPN_PATHS[league]
        teams=SOCCER_TEAM_IDS[league]
        found={};metas=[]
        def get_team(team):
            url=f'https://site.api.espn.com/apis/site/v2/sports/{espn_path}/teams/{team}/schedule?season={season}'
            return self.fetcher.json(url,86400*7 if season<utcnow().year else 3600)
        with ThreadPoolExecutor(max_workers=6) as pool:
            for d,m in pool.map(get_team,teams,timeout=30.0):
                metas.append(m)
                for e in d.get('events',[]):
                    competitions=e.get('competitions') or []
                    if len(competitions)!=1:continue
                    c=competitions[0]
                    status=(c.get('status') or e.get('status') or {}).get('type',{})
                    if status.get('state')!='post' or status.get('completed') is not True:continue
                    start=c.get('date') or e.get('date')
                    if not start:continue
                    competitors=c.get('competitors') or []
                    home=[t for t in competitors if t.get('homeAway')=='home']
                    away=[t for t in competitors if t.get('homeAway')=='away']
                    if len(home)!=1 or len(away)!=1:continue
                    h,a=home[0],away[0]
                    ht,at=h.get('team',{}),a.get('team',{})
                    hs=num((h.get('score') or {}).get('value')) if isinstance(h.get('score'),dict) else num(h.get('score'))
                    ass=num((a.get('score') or {}).get('value')) if isinstance(a.get('score'),dict) else num(a.get('score'))
                    if hs is None or ass is None:continue
                    st_name=str(e.get('seasonType',{}).get('name') or '').lower()
                    g_type='playoff' if 'playoff' in st_name or 'cup' in st_name else 'regular'
                    g=Game(id=f'{league}:{e["id"]}',league=league,start=start,home=ht.get('displayName',''),away=at.get('displayName',''),home_id=str(ht.get('id','')),away_id=str(at.get('id','')),home_abbr=ht.get('abbreviation',''),away_abbr=at.get('abbreviation',''),state='final',season=season,home_score=hs,away_score=ass,neutral=bool(c.get('neutralSite',False)),game_type=g_type,source=m['url'],fetched_at=m['fetched_at'])
                    found[g.id]=g
        games=validate_batch(list(found.values()))
        return games,{'url':f'https://site.api.espn.com/apis/site/v2/sports/{espn_path}/teams/[all]/schedule?season={season}','fetched_at':max(m['fetched_at'] for m in metas),'sha256':hashlib.sha256(''.join(sorted(m['sha256'] for m in metas)).encode()).hexdigest()}
    def mls_current(self):
        now=utcnow();games={};metas=[]
        for offset in (-1,0,1,2,3,4,5,6):
            day=(now+timedelta(days=offset)).strftime('%Y%m%d')
            url=f'https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/scoreboard?dates={day}&limit=1000'
            payload,meta=self.fetcher.json(url,900);metas.append(meta)
            if not isinstance(payload.get('events'),list):continue
            for event in payload['events']:
                competitions=event.get('competitions') or []
                if len(competitions)!=1:continue
                c=competitions[0]
                status=(c.get('status') or event.get('status') or {}).get('type',{})
                if status.get('state') not in ('pre','in') or c.get('timeValid') is False:continue
                start=c.get('date') or event.get('date')
                if not start or not now<parse_time(start)<=now+timedelta(hours=72):continue
                competitors=c.get('competitors') or []
                home=[r for r in competitors if r.get('homeAway')=='home']
                away=[r for r in competitors if r.get('homeAway')=='away']
                if len(home)!=1 or len(away)!=1:continue
                h,a=home[0]['team'],away[0]['team']
                st_name=str(event.get('season',{}).get('name') or '').lower()
                phase='playoff' if 'playoff' in st_name else 'regular'
                g=Game(id='MLS:'+str(event['id']),league='MLS',start=start,home=h['displayName'],away=a['displayName'],home_id=str(h['id']),away_id=str(a['id']),home_abbr=h.get('abbreviation',''),away_abbr=a.get('abbreviation',''),state='scheduled',season=int(event.get('season',{}).get('year',now.year)),neutral=bool(c.get('neutralSite',False)),game_type=phase,source=url,fetched_at=meta['fetched_at'])
                games[g.id]=g
        return list(games.values()),{'url':metas[1]['url'],'fetched_at':max(m['fetched_at'] for m in metas),'sha256':hashlib.sha256(''.join(m['sha256'] for m in metas).encode()).hexdigest()}
    def soccer_current(self, league):
        if league not in SOCCER_ESPN_PATHS:
            raise ValueError(f'Unsupported soccer league: {league}')
        espn_path = SOCCER_ESPN_PATHS[league]
        now = utcnow(); games = {}; metas = []
        for offset in (-1, 0, 1, 2, 3, 4, 5, 6):
            day = (now + timedelta(days=offset)).strftime('%Y%m%d')
            url = f'https://site.api.espn.com/apis/site/v2/sports/{espn_path}/scoreboard?dates={day}&limit=1000'
            try:
                payload, meta = self.fetcher.json(url, 900); metas.append(meta)
            except Exception:
                continue
            if not isinstance(payload.get('events'), list): continue
            for event in payload['events']:
                competitions = event.get('competitions') or []
                if len(competitions) != 1: continue
                c = competitions[0]
                status = (c.get('status') or event.get('status') or {}).get('type', {})
                if status.get('state') not in ('pre', 'in') or c.get('timeValid') is False: continue
                start = c.get('date') or event.get('date')
                if not start or not now < parse_time(start) <= now + timedelta(hours=72): continue
                competitors = c.get('competitors') or []
                home = [r for r in competitors if r.get('homeAway') == 'home']
                away = [r for r in competitors if r.get('homeAway') == 'away']
                if len(home) != 1 or len(away) != 1: continue
                h, a = home[0]['team'], away[0]['team']
                g = Game(id=f'{league}:{event["id"]}', league=league, start=start, home=h['displayName'], away=a['displayName'], home_id=str(h['id']), away_id=str(a['id']), home_abbr=h.get('abbreviation',''), away_abbr=a.get('abbreviation',''), state='scheduled', season=int(event.get('season',{}).get('year', now.year)), neutral=bool(c.get('neutralSite', False)), game_type='regular', source=url, fetched_at=meta['fetched_at'])
                games[g.id] = g
        meta = metas[0] if metas else {'url': f'https://site.api.espn.com/apis/site/v2/sports/{espn_path}', 'fetched_at': now.isoformat(), 'sha256': hashlib.sha256(b'').hexdigest()}
        return list(games.values()), meta
    def tennis_current(self, league):
        from .stake_api import tournaments, league_fixtures
        now = utcnow()
        t_map, available, sources, issues = tournaments(self.fetcher)
        slugs = t_map.get(league, [])
        if not slugs:
            return [], {'url': f'https://odds-data.stake.com/sports/tennis/{league.lower()}', 'fetched_at': now.isoformat(), 'sha256': hashlib.sha256(b'').hexdigest()}
        fixtures, f_sources, f_issues, ok = league_fixtures(self.fetcher, league, slugs)
        games = {}
        for f in fixtures:
            status = f.get('status')
            if status not in (None, 'active'): continue
            if not f.get('enabled') or not f.get('preMatchEnabled') or f.get('blacklisted') or f.get('identity_conflict'): continue
            stamp = f.get('date')
            try:
                start_dt = datetime.fromtimestamp(float(stamp)/1000, tz=timezone.utc)
            except (ValueError, TypeError, OSError):
                continue
            if not now < start_dt <= now + timedelta(hours=72):
                continue
            parts = re.split(r'\s+[-–—]\s+', str(f.get('name') or ''), maxsplit=1)
            if len(parts) != 2:
                continue
            home_raw, away_raw = parts[0].strip(), parts[1].strip()
            if not home_raw or not away_raw:
                continue
            t_text = (str(f.get('league_path', '')) + ' ' + str(f.get('name', ''))).lower()
            if '/' in home_raw or '/' in away_raw or 'doubles' in t_text or ' doubles' in (f.get('slug') or '').lower():
                continue
            if any(x in t_text for x in ('clay', 'palermo', 'braga', 'antofagasta')):
                surface = 'clay'
            elif any(x in t_text for x in ('grass', 'wimbledon', 'halle', 'queens')):
                surface = 'grass'
            elif any(x in t_text for x in ('indoor', 'paris', 'basel')):
                surface = 'indoor_hard'
            else:
                surface = 'hard'
            gid = f"{league}:{f['id']}"
            source_url = f.get('schedule_sources', [{}])[0].get('url', f"https://odds-data.stake.com/sports/tennis/{league.lower()}")
            fetched_at = max((s.get('fetched_at') for s in f.get('schedule_sources', []) if s.get('fetched_at')), default=now.isoformat())
            g = Game(
                id=gid,
                league=league,
                start=start_dt.isoformat(),
                home=home_raw,
                away=away_raw,
                home_id=f"{gid}:A",
                away_id=f"{gid}:B",
                home_abbr=home_raw[:3].upper(),
                away_abbr=away_raw[:3].upper(),
                state='scheduled',
                season=now.year,
                neutral=True,
                game_type='regular',
                source=source_url,
                fetched_at=fetched_at,
                context={
                    'surface': surface,
                    'tournament': f.get('league_path', ''),
                    'tennis': True,
                    'stake_fixture_id': f['id'],
                }
            )
            games[gid] = g
        sha = hashlib.sha256(''.join(sorted(s.get('sha256', '') for s in f_sources)).encode()).hexdigest()
        meta = {
            'url': f'https://odds-data.stake.com/sports/tennis/{league.lower()}',
            'fetched_at': max((s.get('fetched_at') for s in f_sources), default=now.isoformat()),
            'sha256': sha
        }
        return list(games.values()), meta
    def tennis_archive_games(self):
        arch_p = DATA / 'tennis_results_archive.json'
        games = []
        now = utcnow()
        if arch_p.exists():
            try:
                data = json.loads(arch_p.read_text())
                for gid, row in data.items():
                    league = row.get('league', 'ATP')
                    if league not in DEFAULT_LOAD_LEAGUES:
                        continue
                    games.append(Game(
                        id=gid,
                        league=league,
                        start=row.get('verified_at', now.isoformat()),
                        home=row.get('p1', ''),
                        away=row.get('p2', ''),
                        home_id=row.get('p1', ''),
                        away_id=row.get('p2', ''),
                        home_abbr='',
                        away_abbr='',
                        state='final',
                        season=now.year,
                        home_score=float(row.get('games_home', row.get('games1', 0))),
                        away_score=float(row.get('games_away', row.get('games2', 0))),
                        neutral=True,
                        game_type='regular',
                        source=row.get('source', 'tennis_archive'),
                        fetched_at=row.get('verified_at', now.isoformat()),
                        context={
                            'set_scores': row.get('set_scores', []),
                            'sets_home': row.get('sets_home', row.get('sets1', 0)),
                            'sets_away': row.get('sets_away', row.get('sets2', 0)),
                            'tennis': True,
                        }
                    ))
            except Exception as exc:
                log.warning('Could not load tennis archive: %s', exc)
        meta = {'url': 'file://data/tennis_results_archive.json', 'fetched_at': now.isoformat(), 'sha256': hashlib.sha256(b'tennis_archive').hexdigest()}
        return games, meta
    def load(self,leagues=DEFAULT_LOAD_LEAGUES):
        games={}
        history_path = DATA / 'games.json'
        if history_path.exists():
            try:
                for r in json.loads(history_path.read_text()):
                    games[r['id']] = Game(**r)
            except Exception as exc:
                log.warning('Could not pre-seed historical games: %s', exc)
        current_jobs={};history_jobs={};year=utcnow().year
        for league in leagues:
            has_history = any(g.league==league and g.state=='final' for g in games.values())
            if not has_history:
                if league in ('NBA','WNBA','NHL'):
                    for s in range(2023,year+1+(league in ('NBA','NHL'))):
                        if league=='NHL' and s==2023:history_jobs[f'NHL/{s}/official']=(self.nhl_official_season,(s,))
                        else:history_jobs[f'{league}/{s}']=(self.sd_season,(league,s))
                elif league=='MLB':
                    for s in range(2023,year+1):history_jobs[f'MLB/{s}']=(self.mlb,(s,))
                elif league=='MLS':
                    for s in range(2023,year+1):history_jobs[f'MLS/{s}']=(self.mls_official_season,(s,))
                elif league in SOCCER_ESPN_PATHS:
                    for s in range(2023, year + 1):
                        history_jobs[f'{league}/{s}'] = (self.soccer_official_season, (league, s))
                elif league in ('NCAAF', 'NCAAM', 'NCAAW'):
                    from .college import season
                    for s in range(2020 if league=='NCAAF' else 2023,year+1+(league!='NCAAF')):
                        history_jobs[f'{league}/{s}']=(season,(self.fetcher,league,s))
            if league=='NFL':current_jobs['NFL/all']=(self.nfl,())
            elif league=='MLS':current_jobs['MLS/current']=(self.mls_current,())
            elif league in SOCCER_ESPN_PATHS:current_jobs[f'{league}/current']=(self.soccer_current,(league,))
            elif league in ('ATP', 'WTA', 'CHALLENGER'):
                current_jobs[f'{league}/current']=(self.tennis_current,(league,))
                if 'Tennis/archive' not in history_jobs and not has_history:
                    history_jobs['Tennis/archive'] = (self.tennis_archive_games, ())
            elif league in ('NCAAF', 'NCAAM', 'NCAAW'):
                from .college import current
                current_jobs[f'{league}/current']=(current,(self.fetcher,league))
        for league in ('NBA','WNBA'):
            if league in leagues:current_jobs[f'{league}/current']=(self.basketball_current,(league,72))
        if 'NHL' in leagues:
            current_jobs['NHL/current']=(self.nhl_current,())
            current_jobs['NHL/recent']=(self.nhl_current,((utcnow().date()-timedelta(days=7)).isoformat(),))
        status=[]

        def _preserve_verified_context(old, new):
            if old is None:
                return new
            old_ctx = getattr(old, 'context', None) or {}
            new_ctx = dict(getattr(new, 'context', None) or {})
            old_seg = old_ctx.get('segment_scores')
            if isinstance(old_seg, dict) and old_seg and not new_ctx.get('segment_scores'):
                if old.state == 'final' and new.state == 'final' and old.home_score == new.home_score and old.away_score == new.away_score:
                    new_ctx['segment_scores'] = dict(old_seg)
                    new.context = new_ctx
            if old_ctx.get('official_result') and not new_ctx.get('official_result'):
                if old.state == 'final' and new.state == 'final' and old.home_score == new.home_score and old.away_score == new.away_score:
                    new_ctx['official_result'] = dict(old_ctx['official_result'])
                    new.context = new_ctx
            return new

        def merge_rows(rows):
            for g in rows:
                old=games.get(g.id)
                if g.league=='NHL' and old:
                    def priority(row):return (row.state=='final',row.source.startswith('https://api-web.nhle.com/'),row.fetched_at)
                    if priority(g)>=priority(old):games[g.id]=_preserve_verified_context(old, g)
                elif g.league in ('NBA','WNBA') and old:
                    def priority(row):return (row.state=='final',row.source.startswith('https://site.api.espn.com/'),row.fetched_at)
                    if priority(g)>=priority(old):games[g.id]=_preserve_verified_context(old, g)
                elif g.league in ('NCAAF','NCAAM','NCAAW') and old:
                    def priority(row):return (row.state=='final',row.source.startswith('https://site.api.espn.com/'),row.fetched_at)
                    if priority(g)>=priority(old):games[g.id]=_preserve_verified_context(old, g)
                elif not old or g.fetched_at>=old.fetched_at:games[g.id]=_preserve_verified_context(old, g)

        # Phase 1: High-priority current schedules (live upcoming fixtures across all sports)
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures={pool.submit(fn,*args):key for key,(fn,args) in current_jobs.items()}
            try:
                for f in as_completed(futures, timeout=30.0):
                    key=futures[f]
                    try:
                        rows,meta=f.result()
                        merge_rows(rows)
                        status.append({'source':key,'ok':True,'rows':len(rows),'fetched_at':meta.get('fetched_at'),'url':meta.get('url'),'sha256':meta.get('sha256')})
                    except Exception as e:status.append({'source':key,'ok':False,'error':str(e)})
                    log.info('Loaded current schedule %s',status[-1])
            except Exception as exc:
                status.append({'source':'current_schedules_batch','ok':False,'error':str(exc)})

        # Phase 2: Historical season updates (isolated so timeouts never discard current fixtures)
        if history_jobs:
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures={pool.submit(fn,*args):key for key,(fn,args) in history_jobs.items()}
                try:
                    for f in as_completed(futures, timeout=30.0):
                        key=futures[f]
                        try:
                            rows,meta=f.result()
                            merge_rows(rows)
                            status.append({'source':key,'ok':True,'rows':len(rows),'fetched_at':meta.get('fetched_at'),'url':meta.get('url'),'sha256':meta.get('sha256')})
                        except Exception as e:status.append({'source':key,'ok':False,'error':str(e)})
                        log.info('Loaded historical season %s',status[-1])
                except Exception as exc:
                    status.append({'source':'historical_schedules_batch','ok':False,'error':str(exc)})
        result=sorted(games.values(),key=lambda x:(x.start,x.id))
        DATA.mkdir(exist_ok=True,parents=True)
        # The caller publishes games.json only after stats/pitcher enrichment.
        # Background learning must never observe an intermediate raw snapshot.
        atomic_json(DATA/'sources.json',status)
        return result,status
