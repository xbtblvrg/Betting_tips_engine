import pytest

from betting_engine import closing_prices

HOME = "Boston Bruins"
AWAY = "Toronto Maple Leafs"


def _tip(title, outcome, market="moneyline", side="home", line=None):
    return {
        "league": "NHL",
        "home": HOME,
        "away": AWAY,
        "game_id": "nhl-test-game",
        "game_context": {},
        "market": market,
        "side": side,
        "line": line,
        "model_scope": "full_game",
        "stake_evidence": {"market_name": title, "outcome_name": outcome},
    }


def _reason(tip):
    try:
        closing_prices._contract(tip)
    except ValueError as exc:
        return str(exc)
    return None


@pytest.mark.parametrize("casing", ["Incl. Overtime & Penalties", "incl. Overtime & Penalties",
                                    "incl. overtime & penalties"])
@pytest.mark.parametrize("name,market,side,line,outcome", [
    ("Winner", "moneyline", "home", None, HOME),
    ("Total", "totals", "over", 5.5, "Over 5.5"),
    ("Handicap", "spreads", "home", -1.5, HOME + " (-1.5)"),
])
def test_ampersand_overtime_title_is_a_supported_contract(casing, name, market, side, line, outcome):
    tip = _tip(f"{name} ({casing})", outcome, market, side, line)
    assert _reason(tip) != "unsupported_contract_title"


def test_ampersand_spelling_matches_and_spelling_title_support():
    amp = _reason(_tip("Winner (Incl. Overtime & Penalties)", HOME))
    word = _reason(_tip("Winner (Incl. Overtime and Penalties)", HOME))
    assert (amp == "unsupported_contract_title") == (word == "unsupported_contract_title")


def test_unknown_overtime_title_still_fails_closed():
    with pytest.raises(ValueError):
        closing_prices._contract(_tip("Winner (Incl. Overtime + Shootout Bonus)", HOME))
