import pytest

from betting_engine.scope_markets import named_scopes
from betting_engine.closing_prices import _contract


@pytest.mark.parametrize("league", ["ATP", "WTA", "CHALLENGER"])
def test_tennis_full_match_titles_are_recognized(league):
    scopes = named_scopes(league, "Alpha Player", "Beta Player")
    assert scopes["Winner"] == ("full_game", "moneyline")
    assert scopes["Total Games"] == ("full_game", "totals")
    assert scopes["Game Handicap"] == ("full_game", "spreads")
    # Set-denominated full-match contracts must not be conflated with games.
    assert "Set Handicap" not in scopes
    assert "Correct Score" not in scopes
    # Existing set-scoped titles are preserved.
    assert scopes["1st Set - Winner"] == ("period_1", "moneyline")
    assert scopes["2nd Set - Total Games"] == ("period_2", "totals")


def test_uel_titles_match_other_soccer_leagues():
    uel = named_scopes("UEL", "Roma", "Porto")
    ucl = named_scopes("UCL", "Roma", "Porto")
    assert uel == ucl
    assert uel["1x2"] == ("full_game", "three_way")
    assert uel["Roma Total"] == ("full_game", "home_total")
    assert uel["1st Half - Total"] == ("half_1", "totals")


def test_non_tennis_leagues_do_not_gain_tennis_titles():
    assert "Total Games" not in named_scopes("EPL", "Arsenal", "Chelsea")
    assert "Game Handicap" not in named_scopes("NBA", "Boston Celtics", "Miami Heat")


def _assert_title_supported(tip):
    try:
        _contract(tip)
    except ValueError as exc:
        assert str(exc) not in ("unsupported_contract_title", "scope_or_market_mismatch"), str(exc)


def test_contract_accepts_tennis_full_match_winner_title():
    _assert_title_supported({
        "league": "CHALLENGER", "home": "Alpha Player", "away": "Beta Player",
        "stake_evidence": {"market_name": "Winner", "outcome_name": "Alpha Player"},
        "market": "moneyline", "side": "home", "line": None,
        "model_scope": "full_game", "game_id": "g1",
    })


def test_contract_accepts_uel_total_title():
    _assert_title_supported({
        "league": "UEL", "home": "Roma", "away": "Porto",
        "stake_evidence": {"market_name": "Total", "outcome_name": "Over 2.5"},
        "market": "totals", "side": "over", "line": 2.5,
        "model_scope": "full_game", "game_id": "g2",
    })


def test_contract_still_rejects_unknown_tennis_title():
    with pytest.raises(ValueError, match="unsupported_contract_title"):
        _contract({
            "league": "ATP", "home": "Alpha Player", "away": "Beta Player",
            "stake_evidence": {"market_name": "Set Handicap", "outcome_name": "Alpha Player (-1.5)"},
            "market": "spreads", "side": "home", "line": -1.5,
            "model_scope": "full_game", "game_id": "g3",
        })
