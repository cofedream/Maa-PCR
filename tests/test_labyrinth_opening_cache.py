"""Lossless opening optimizations, including repeated shops and invalid forecasts."""
from pcr_maa.labyrinth import score_economy as economy, score_planning as planner
from test_labyrinth_score_economy import path
from test_labyrinth_score_planning import _baseline, _policy


def test_repeated_legs_count_inventory_once_and_reuse_the_display_ceiling(monkeypatch):
    route = path('12577', '1557', '1778', '1547', '15678')
    state = dict(guild_id=5, enhance_node_ids=[11, 21, 31, 41], smart_scenarios=True,
                 inventory_verified=True, units=13, relics=8, gold=3200)
    reference = economy.project_score(route, 5, 0, state)
    calls = []
    theory = economy._theoretical_collection

    def counted(past, future, *args):
        calls.append(len(future))
        return theory(past, future, *args)

    monkeypatch.setattr(economy, '_theoretical_collection', counted)
    shared = economy.OpeningProjections(state)
    assert economy.project_score(route, 5, 0, shared) == reference
    assert calls[0] == 0 and calls[1:] and all(size == 1 for size in calls[1:])
    calls.clear()
    assert economy.project_score(route, 5, 0, shared) == reference
    assert not calls


def test_opening_checks_projected_ex_count_against_current_route(monkeypatch):
    def mismatch(*args):
        row = economy.project_score(*args)
        row['ex_battles'] += 1
        return row

    monkeypatch.setattr(planner, 'project_score', mismatch)
    _, report = planner.plan_score(_baseline(), 1, _policy())
    assert not report['complete'] and report['reason'] == 'projection_unavailable'
