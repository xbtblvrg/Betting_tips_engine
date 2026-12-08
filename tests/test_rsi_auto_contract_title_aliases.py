import pytest

from betting_engine import closing_prices
from betting_engine.scope_markets import named_scopes


def _stub_match(aliases):
    def match(label, name):
        return label == name or (label, name) in aliases
    return match


def _tip(league, home, away):
    return {"league": league, "home": home, "away": away}


def test_alias_team_total_with_lowercase_overtime_suffix(monkeypatch):
    monkeypatch.setattr(closing_prices, "exact_team_name_match",
                        _stub_match({("Celtics", "Boston Celtics")}))
    scopes = named_scopes("NBA", "Boston Celtics", "Miami Heat")
    tip = _tip("NBA", "Boston Celtics", "Miami Heat")
    assert closing_prices._canonical_team_total_scope(
        "Celtics Total (incl. overtime)", tip, scopes) == ("full_game", "home_total")


def test_alias_plain_team_total_keeps_nhl_regulation_scope(monkeypatch):
    monkeypatch.setattr(closing_prices, "exact_team_name_match",
                        _stub_match({("Bruins", "Boston Bruins")}))
    scopes = named_scopes("NHL", "Boston Bruins", "Toronto Maple Leafs")
    tip = _tip("NHL", "Boston Bruins", "Toronto Maple Leafs")
    assert closing_prices._canonical_team_total_scope(
        "Bruins Total", tip, scopes) == ("regulation", "home_total")


def test_alias_prefixed_team_total_uses_prefix_scope(monkeypatch):
    monkeypatch.setattr(closing_prices, "exact_team_name_match",
                        _stub_match({("Heat", "Miami Heat")}))
    scopes = named_scopes("NBA", "Boston Celtics", "Miami Heat")
    tip = _tip("NBA", "Boston Celtics", "Miami Heat")
    assert closing_prices._canonical_team_total_scope(
        "1st Half - Heat total", tip, scopes) == ("half_1", "away_total")


def test_ambiguous_or_unknown_titles_stay_unresolved(monkeypatch):
    monkeypatch.setattr(closing_prices, "exact_team_name_match", lambda a, b: a == "Boston")
    scopes = named_scopes("NBA", "Boston Celtics", "Boston Heat")
    tip = _tip("NBA", "Boston Celtics", "Boston Heat")
    assert closing_prices._canonical_team_total_scope("Boston Total", tip, scopes) is None
    assert closing_prices._canonical_team_total_scope("Boston Corners", tip, scopes) is None
    assert closing_prices._canonical_team_total_scope("Unknown Total", tip, scopes) is None


def test_lowercase_full_game_overtime_title_is_recognized():
    tip = {"league": "NBA", "home": "Boston Celtics", "away": "Miami Heat",
           "market": "moneyline", "side": "home", "line": None,
           "model_scope": "full_game",
           "stake_evidence": {"market_name": "Winner (incl. Overtime)",
                              "outcome_name": "Boston Celtics"}}
    try:
        closing_prices._contract(tip)
    except ValueError as exc:
        assert str(exc) != "unsupported_contract_title"
