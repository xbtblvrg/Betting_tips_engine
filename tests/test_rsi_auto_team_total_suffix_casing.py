"""Suffixed team-total titles must be recognised in every Stake casing.

The capitalised 'Team Total (Incl. <suffix>)' spelling was already supported;
lowercase suffix/'total' spellings denote the identical full-game contract and
must be validated identically instead of failing as unsupported titles.
"""
import pytest

from betting_engine.closing_prices import _contract

CASES = [
    ("MLB", "New York Yankees", "Boston Red Sox", "Extra Innings"),
    ("NHL", "New York Rangers", "Boston Bruins", "Overtime and Penalties"),
    ("NBA", "Boston Celtics", "Miami Heat", "Overtime"),
]


def _tip(league, home, away, title):
    return {
        "league": league, "home": home, "away": away,
        "game_id": f"{league}-test-game", "game_context": {},
        "market": "home_total", "side": "over", "line": 4.5,
        "model_scope": "full_game",
        "stake_evidence": {"market_name": title, "outcome_name": "Over 4.5"},
    }


def _outcome(tip):
    try:
        return ("ok", tuple(_contract(tip)[2:]))
    except ValueError as exc:
        return ("error", str(exc))


@pytest.mark.parametrize("league,home,away,suffix", CASES)
@pytest.mark.parametrize("tot,incl,suffix_case", [
    ("Total", "incl.", str),
    ("Total", "incl.", str.lower),
    ("total", "Incl.", str),
    ("total", "incl.", str.lower),
])
def test_suffixed_team_total_casing_matches_canonical(league, home, away, suffix, tot, incl, suffix_case):
    canonical = _outcome(_tip(league, home, away, f"{home} Total (Incl. {suffix})"))
    variant_title = f"{home} {tot} ({incl} {suffix_case(suffix)})"
    variant = _outcome(_tip(league, home, away, variant_title))
    assert variant != ("error", "unsupported_contract_title"), variant_title
    assert variant == canonical, (variant_title, variant, canonical)


@pytest.mark.parametrize("league,home,away,suffix", CASES)
def test_unknown_team_suffixed_total_still_unsupported(league, home, away, suffix):
    result = _outcome(_tip(league, home, away, f"Unrelated Club total (incl. {suffix.lower()})"))
    assert result[0] == "error"
