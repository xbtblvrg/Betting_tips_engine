"""Explicit complete-name aliases observed across independent sports/Stake feeds.

This is not fuzzy city matching: Los Angeles Lakers never aliases Clippers.
The event join still independently requires both opponents and start time.
"""
import re
import unicodedata

CLIPPERS_NAMES=('LA Clippers','Los Angeles Clippers')


# Women's-league feeds (Stake, Polymarket) suffix complete names with a
# gender designation such as 'UConn Huskies (W)'; independent schedules do
# not. The marker is a league designation, not team identity, and event joins
# remain league-scoped, so stripping it cannot merge men's/women's fixtures.
_GENDER_MARKER_RE=re.compile(r"\s*[\(\[]\s*(?:w|women|women'?s)\s*[\)\]]\s*$",re.I)


def strip_gender_marker(name):
    return _GENDER_MARKER_RE.sub('',str(name))


def compact(name):
    value=unicodedata.normalize('NFKD',strip_gender_marker(name)).encode('ascii','ignore').decode().lower()
    return re.sub(r'[^a-z0-9]','',value)


MLS_CANONICAL = {
    'atlantaunited': 'atlantaunited',
    'atlantaunitedfc': 'atlantaunited',
    'austin': 'austin',
    'austinfc': 'austin',
    'charlotte': 'charlotte',
    'charlottefc': 'charlotte',
    'chicagofire': 'chicagofire',
    'chicagofirefc': 'chicagofire',
    'cincinnati': 'cincinnati',
    'fccincinnati': 'cincinnati',
    'coloradorapids': 'coloradorapids',
    'columbuscrew': 'columbuscrew',
    'dcunited': 'dcunited',
    'dallas': 'dallas',
    'fcdallas': 'dallas',
    'houstondynamo': 'houstondynamo',
    'houstondynamofc': 'houstondynamo',
    'intermiami': 'intermiami',
    'intermiamicf': 'intermiami',
    'kansascity': 'sportingkansascity',
    'sportingkansascity': 'sportingkansascity',
    'losangeles': 'lafc',
    'lafc': 'lafc',
    'losangelesgalaxy': 'lagalaxy',
    'lagalaxy': 'lagalaxy',
    'minnesotaunited': 'minnesotaunited',
    'minnesotaunitedfc': 'minnesotaunited',
    'montreal': 'cfmontreal',
    'cfmontreal': 'cfmontreal',
    'nashville': 'nashville',
    'nashvillesc': 'nashville',
    'newengland': 'newenglandrevolution',
    'newenglandrevolution': 'newenglandrevolution',
    'newyorkcity': 'newyorkcityfc',
    'newyorkcityfc': 'newyorkcityfc',
    'newyorkredbulls': 'redbullnewyork',
    'redbullnewyork': 'redbullnewyork',
    'orlandocity': 'orlandocity',
    'orlandocitysc': 'orlandocity',
    'philadelphiaunion': 'philadelphiaunion',
    'portlandtimbers': 'portlandtimbers',
    'realsaltlake': 'realsaltlake',
    'sandiego': 'sandiego',
    'sandiegofc': 'sandiego',
    'sanjose': 'sanjoseearthquakes',
    'sanjoseearthquakes': 'sanjoseearthquakes',
    'seattlesounders': 'seattlesounders',
    'seattlesoundersfc': 'seattlesounders',
    'stlouiscity': 'stlouiscity',
    'stlouiscitysc': 'stlouiscity',
    'toronto': 'toronto',
    'torontofc': 'toronto',
    'vancouverwhitecaps': 'vancouverwhitecaps',
    'vancouverwhitecapsfc': 'vancouverwhitecaps',
    # EPL Teams
    'brighton': 'brightonhovealbion',
    'brightonhovealbion': 'brightonhovealbion',
    'tottenham': 'tottenhamhotspur',
    'tottenhamhotspur': 'tottenhamhotspur',
    'bournemouth': 'afcbournemouth',
    'afcbournemouth': 'afcbournemouth',
    'manchesterunited': 'manchesterunited',
    'manchesterutd': 'manchesterunited',
    'manunited': 'manchesterunited',
    'manchestercity': 'manchestercity',
    'mancity': 'manchestercity',
    'newcastle': 'newcastleunited',
    'newcastleunited': 'newcastleunited',
    'westham': 'westhamunited',
    'westhamunited': 'westhamunited',
    'nottingham': 'nottinghamforest',
    'nottinghamforest': 'nottinghamforest',
    'wolverhampton': 'wolverhamptonwanderers',
    'wolves': 'wolverhamptonwanderers',
    'wolverhamptonwanderers': 'wolverhamptonwanderers',
    'leeds': 'leedsunited',
    'leedsunited': 'leedsunited',
    'ipswich': 'ipswichtown',
    'ipswichtown': 'ipswichtown',
    'leicester': 'leicestercity',
    'leicestercity': 'leicestercity',
    # UCL / European Teams
    'feyenoord': 'feyenoord',
    'feyenoordrotterdam': 'feyenoord',
    'skslovanbratislava': 'slovanbratislava',
    'slovanbratislava': 'slovanbratislava',
    'stuttgart': 'vfbstuttgart',
    'vfbstuttgart': 'vfbstuttgart',
    'fcshakhtardonetsk': 'shakhtardonetsk',
    'shakhtardonetsk': 'shakhtardonetsk',
    'porto': 'fcporto',
    'fcporto': 'fcporto',
    'fenerbahce': 'fenerbahce',
    'fenerbahceistanbul': 'fenerbahce',
    'roma': 'asroma',
    'asroma': 'asroma',
    'bodoglimt': 'bodoglimt',
    'parissaintgermain': 'parissaintgermain',
    'psg': 'parissaintgermain',
    'lask': 'lasklinz',
    'lasklinz': 'lasklinz',
    'como': 'como',
    'comofc': 'como',
    'calciocomo': 'como',
    'borussiadortmund': 'borussiadortmund',
    'dortmund': 'borussiadortmund',
    'bvb': 'borussiadortmund',
    'aek': 'aekathens',
    'aekathens': 'aekathens',
    'realbetis': 'realbetis',
    'realbetisbalompie': 'realbetis',
    'betis': 'realbetis',
    'realmadrid': 'realmadrid',
    'realmadridcf': 'realmadrid',
    'astonvilla': 'astonvilla',
    'liverpool': 'liverpool',
    'liverpoolfc': 'liverpool',
    # La Liga Teams
    'alaves': 'deportivoalaves',
    'deportivoalaves': 'deportivoalaves',
    'cdalaves': 'deportivoalaves',
    'athleticclub': 'athleticbilbao',
    'athleticbilbao': 'athleticbilbao',
    'athleticclubbilbao': 'athleticbilbao',
    'atleticomadrid': 'atleticomadrid',
    'clubatleticodemadrid': 'atleticomadrid',
    'fcbarcelona': 'barcelona',
    'barcelona': 'barcelona',
    'celtavigo': 'celtavigo',
    'celtadevigo': 'celtavigo',
    'rcceltadevigo': 'celtavigo',
    'rccelta': 'celtavigo',
    'deportivo': 'deportivolacoruna',
    'deportivolacoruna': 'deportivolacoruna',
    'rcdeportivolacoruna': 'deportivolacoruna',
    'elche': 'elche',
    'elchecf': 'elche',
    'espanyol': 'espanyol',
    'rcdespanyol': 'espanyol',
    'espanyolbarcelona': 'espanyol',
    'getafe': 'getafe',
    'getafecf': 'getafe',
    'girona': 'girona',
    'gironafc': 'girona',
    'laspalmas': 'laspalmas',
    'udlaspalmas': 'laspalmas',
    'leganes': 'leganes',
    'cdleganes': 'leganes',
    'levante': 'levante',
    'levanteud': 'levante',
    'malaga': 'malaga',
    'malagacf': 'malaga',
    'mallorca': 'mallorca',
    'rcdmallorca': 'mallorca',
    'osasuna': 'osasuna',
    'caosasuna': 'osasuna',
    'racingsantander': 'racingsantander',
    'realracingclub': 'racingsantander',
    'rayovallecano': 'rayovallecano',
    'vallecano': 'rayovallecano',
    'realsociedad': 'realsociedad',
    'realsociedadsansebastian': 'realsociedad',
    'realvalladolid': 'realvalladolid',
    'valladolid': 'realvalladolid',
    'sevilla': 'sevilla',
    'sevillafc': 'sevilla',
    'valencia': 'valencia',
    'valenciacf': 'valencia',
    'villarreal': 'villarreal',
    'villareal': 'villarreal',
    'villarrealcf': 'villarreal',
    # Bundesliga Teams
    '1fcunionberlin': 'unionberlin',
    'fcunionberlin': 'unionberlin',
    'unionberlin': 'unionberlin',
    'bayerleverkusen': 'bayerleverkusen',
    'bayer04leverkusen': 'bayerleverkusen',
    'leverkusen': 'bayerleverkusen',
    'bayernmunich': 'bayernmunich',
    'fcbayernmunich': 'bayernmunich',
    'bayernmunchen': 'bayernmunich',
    'fcbayernmunchen': 'bayernmunich',
    'borussiamonchengladbach': 'borussiamonchengladbach',
    'monchengladbach': 'borussiamonchengladbach',
    'mgladbach': 'borussiamonchengladbach',
    'borussiamgladbach': 'borussiamonchengladbach',
    'eintrachtfrankfurt': 'eintrachtfrankfurt',
    'frankfurt': 'eintrachtfrankfurt',
    'fcaugsburg': 'fcaugsburg',
    'augsburg': 'fcaugsburg',
    'fccologne': 'fccologne',
    '1fccologne': 'fccologne',
    '1fckoln': 'fccologne',
    'fckoln': 'fccologne',
    'koln': 'fccologne',
    'hamburgsv': 'hamburgersv',
    'hamburgersv': 'hamburgersv',
    '1fsvmainz05': 'mainz05',
    'fsvmainz05': 'mainz05',
    'mainz05': 'mainz05',
    'mainz': 'mainz05',
    'rbleipzig': 'rbleipzig',
    'rasenballsportleipzig': 'rbleipzig',
    'scfreiburg': 'scfreiburg',
    'freiburg': 'scfreiburg',
    'scpaderborn07': 'scpaderborn07',
    'scpaderborn': 'scpaderborn07',
    'paderborn07': 'scpaderborn07',
    'paderborn': 'scpaderborn07',
    'svelversberg': 'svelversberg',
    'elversberg': 'svelversberg',
    'schalke04': 'schalke04',
    'fcschalke04': 'schalke04',
    'schalke': 'schalke04',
    'tsghoffenheim': 'tsghoffenheim',
    'tsg1899hoffenheim': 'tsghoffenheim',
    '1899hoffenheim': 'tsghoffenheim',
    'hoffenheim': 'tsghoffenheim',
    'werderbremen': 'werderbremen',
    'svwerderbremen': 'werderbremen',
    'vflwolfsburg': 'vflwolfsburg',
    'wolfsburg': 'vflwolfsburg',
    'vflbochum': 'vflbochum',
    'vflbochum1848': 'vflbochum',
    'bochum': 'vflbochum',
    '1fcheidenheim': 'heidenheim',
    '1fcheidenheim1846': 'heidenheim',
    'heidenheim': 'heidenheim',
    'fcstpauli': 'fcstpauli',
    'stpauli': 'fcstpauli',
    'holsteinkiel': 'holsteinkiel',
    'kiel': 'holsteinkiel',
    # Serie A Teams
    'acmilan': 'acmilan',
    'milan': 'acmilan',
    'internazionale': 'intermilan',
    'inter': 'intermilan',
    'intermilan': 'intermilan',
    'fcinternazionale': 'intermilan',
    'fcinternazionalemilano': 'intermilan',
    'atalanta': 'atalanta',
    'atalantabc': 'atalanta',
    'bologna': 'bologna',
    'bolognafc': 'bologna',
    'bolognafc1909': 'bologna',
    'cagliari': 'cagliari',
    'cagliaricalcio': 'cagliari',
    'como1907': 'como',
    'empoli': 'empoli',
    'empolifc': 'empoli',
    'fiorentina': 'fiorentina',
    'acffiorentina': 'fiorentina',
    'frosinone': 'frosinone',
    'frosinonecalcio': 'frosinone',
    'genoa': 'genoa',
    'genoacfc': 'genoa',
    'hellasverona': 'hellasverona',
    'verona': 'hellasverona',
    'juventus': 'juventus',
    'juventusfc': 'juventus',
    'lazio': 'lazio',
    'sslazio': 'lazio',
    'lecce': 'lecce',
    'uslecce': 'lecce',
    'monza': 'monza',
    'acmonza': 'monza',
    'napoli': 'napoli',
    'sscnapoli': 'napoli',
    'parma': 'parma',
    'parmacalcio': 'parma',
    'parmacalcio1913': 'parma',
    'sassuolo': 'sassuolo',
    'ussassuolo': 'sassuolo',
    'sassuolocalcio': 'sassuolo',
    'torino': 'torino',
    'torinofc': 'torino',
    'udinese': 'udinese',
    'udinesecalcio': 'udinese',
    'venezia': 'venezia',
    'veneziafc': 'venezia',
    # NCAA University Complete-Name Aliases (ESPN <-> Stake)
    'umassminutemen': 'massachusettsminutemen',
    'massachusettsminutemen': 'massachusettsminutemen',
    'iuindyjaguars': 'iuindianapolisjaguars',
    'iuindianapolisjaguars': 'iuindianapolisjaguars',
    'uscupstatespartans': 'southcarolinaupstatespartans',
    'southcarolinaupstatespartans': 'southcarolinaupstatespartans',
    'marshallherd': 'marshallthunderingherd',
    'marshallthunderingherd': 'marshallthunderingherd',
    'americaneagles': 'americanuniversityeagles',
    'americanuniversityeagles': 'americanuniversityeagles',
    'liusharks': 'longislanduniversitysharks',
    'longislanduniversitysharks': 'longislanduniversitysharks',
    'louisianamonroewarhawks': 'ulmonroewarhawks',
    'ulmonroewarhawks': 'ulmonroewarhawks',
    'queensncroyals': 'queensuniversityroyals',
    'queensuniversityroyals': 'queensuniversityroyals',
    'fiupanthers': 'floridainternationalpanthers',
    'floridainternationalpanthers': 'floridainternationalpanthers',
    'collegeofcharlestoncougars': 'charlestoncougars',
    'charlestoncougars': 'charlestoncougars',
    'tulanegreenwaves': 'tulanegreenwave',
    'tulanegreenwave': 'tulanegreenwave',
    'siuecougars': 'siuedwardsvillecougars',
    'siuedwardsvillecougars': 'siuedwardsvillecougars',
    'connecticuthuskies': 'uconnhuskies',
    'uconnhuskies': 'uconnhuskies',
    'stthomasmntommies': 'stthomasminnesotatommies',
    'stthomasminnesotatommies': 'stthomasminnesotatommies',
    'californiasandiegotritons': 'ucsandiegotritons',
    'ucsandiegotritons': 'ucsandiegotritons',
    'massachusettslowellriverhawks': 'umasslowellriverhawks',
    'umasslowellriverhawks': 'umasslowellriverhawks',
    'louisianalafayetteragincajuns': 'louisianaragincajuns',
    'louisianaragincajuns': 'louisianaragincajuns',
    'texasriograndevalleyvaqueros': 'utrgvvaqueros',
    'utrgvvaqueros': 'utrgvvaqueros',
    'centralconnecticutstatebluedevils': 'centralconnecticutbluedevils',
    'centralconnecticutbluedevils': 'centralconnecticutbluedevils',
    'csunmatadors': 'calstatenorthridgematadors',
    'calstatenorthridgematadors': 'calstatenorthridgematadors',
    'tennesseeladyvolunteers': 'tennesseevolunteers',
    'tennesseevolunteers': 'tennesseevolunteers',
    'georgialadybulldogs': 'georgiabulldogs',
    'georgiabulldogs': 'georgiabulldogs',
    'unlvladyrebels': 'unlvrunninrebels',
    'unlvrunninrebels': 'unlvrunninrebels',
    'gramblingladytigers': 'gramblingtigers',
    'gramblingstatetigers': 'gramblingtigers',
    'gramblingtigers': 'gramblingtigers',
    'westernkentuckyladytoppers': 'westernkentuckyhilltoppers',
    'westernkentuckyhilltoppers': 'westernkentuckyhilltoppers',
    'southernmissladyeagles': 'southernmissgoldeneagles',
    'southernmissgoldeneagles': 'southernmissgoldeneagles',
    'pennstateladylions': 'pennstatenittanylions',
    'pennstatenittanylions': 'pennstatenittanylions',
    'morganstateladybears': 'morganstatebears',
    'morganstatebears': 'morganstatebears',
    'stephenfaustinladyjacks': 'stephenfaustinlumberjacks',
    'stephenfaustinlumberjacks': 'stephenfaustinlumberjacks',
    'southcarolinastateladybulldogs': 'southcarolinastatebulldogs',
    'southcarolinastatebulldogs': 'southcarolinastatebulldogs',
    'missouristateladybears': 'missouristatebears',
    'missouristatebears': 'missouristatebears',
    'montanaladygriz': 'montanagrizzlies',
    'montanagrizzlies': 'montanagrizzlies',
    'alcornstateladybraves': 'alcornstatebraves',
    'alcornstatebraves': 'alcornstatebraves',
    'southeasternlouisianaladylions': 'southeasternlouisianalions',
    'southeasternlouisianalions': 'southeasternlouisianalions',
    'olddominionladymonarchs': 'olddominionmonarchs',
    'olddominionmonarchs': 'olddominionmonarchs',
    'mcneesecowgirls': 'mcneesecowboys',
    'mcneesestatecowboys': 'mcneesecowboys',
    'mcneesecowboys': 'mcneesecowboys',
    'thecitadelbulldogs': 'citadelbulldogs',
    'citadelbulldogs': 'citadelbulldogs',
}

import json
from pathlib import Path

_LEARNED_ALIASES_PATH = Path(__file__).resolve().parents[2] / 'data' / 'learned_aliases.json'
_LEARNED_CACHE = {}
_LAST_MTIME = 0.0


def get_learned_aliases():
    global _LAST_MTIME, _LEARNED_CACHE
    try:
        if _LEARNED_ALIASES_PATH.exists():
            mtime = _LEARNED_ALIASES_PATH.stat().st_mtime
            if mtime > _LAST_MTIME:
                _LEARNED_CACHE = json.loads(_LEARNED_ALIASES_PATH.read_text(encoding='utf-8'))
                _LAST_MTIME = mtime
    except Exception:
        pass
    return _LEARNED_CACHE


def register_learned_alias(canonical_name, alias_variant):
    c_val = compact(canonical_name)
    a_val = compact(alias_variant)
    if not c_val or not a_val or c_val == a_val:
        return
    aliases = dict(get_learned_aliases())
    aliases[a_val] = c_val
    try:
        from .io_utils import atomic_json
        atomic_json(_LEARNED_ALIASES_PATH, aliases)
        global _LEARNED_CACHE, _LAST_MTIME
        _LEARNED_CACHE = aliases
        _LAST_MTIME = _LEARNED_ALIASES_PATH.stat().st_mtime
    except Exception:
        pass


def canonical(name):
    value=compact(name)
    if value in ('laclippers','losangelesclippers'): return 'losangelesclippers'
    learned = get_learned_aliases()
    if value in learned:
        return learned[value]
    return MLS_CANONICAL.get(value, value)


def _comma_flipped_compact(name):
    text = str(name or '')
    if text.count(',') == 1:
        last, first = (p.strip() for p in text.split(',', 1))
        if last and first:
            return compact(f'{first} {last}')
    return None


def exact_team_name_match(left,right):
    if not compact(left):
        return False
    c_left, c_right = canonical(left), canonical(right)
    if c_left == c_right:
        return True
    fl_left = _comma_flipped_compact(left)
    if fl_left and fl_left == c_right:
        return True
    fl_right = _comma_flipped_compact(right)
    if fl_right and fl_right == c_left:
        return True
    return False


def team_name_variants(name):
    return CLIPPERS_NAMES if canonical(name)=='losangelesclippers' else (name,)

