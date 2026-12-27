"""Exercise the opening score floor through a real offline batch and its journal."""
from dataclasses import replace

import pytest

from pcr_maa.labyrinth import score_planning, score_run
from pcr_maa.labyrinth.batch import Batch, BatchStopped
from pcr_maa.labyrinth.score_history import ScoreHistory
from pcr_maa.labyrinth.snapshots import OpeningSnapshot
from pcr_maa.preset_execution import Journal
from test_labyrinth import handoff_map_nodes
from test_labyrinth_fast_opening import created, resumed, run as run_wire, top
from test_labyrinth_gateway_readback import reply, wire
from test_labyrinth_score_run import Maps, run, settings


class Openings(Maps):
    def __init__(self):
        super().__init__()
        self.handoffs = []

    def score_enhancements(self, enter_id):
        assert self.active and self.enter_id == enter_id
        return ()

    def read_opening(self, enter_id):
        snapshot = OpeningSnapshot.read(
            self.binding.account_id, enter_id,
            dict(enter_id=enter_id, guild_id=self.guild, difficulty=self.difficulty),
            dict(guild_id=self.guild, block_id=0,
                 map_list=[n.payload() for n in handoff_map_nodes(self.difficulty)]))
        return self.observe(**snapshot.payload())

    def handoff(self, route, batch):
        self.handoffs.append(route.enter_id)
        return super().handoff(route, batch)


def _screen(tmp_path, monkeypatch, scores, *, target=50_000, retries=1, diagnostics=None):
    """Control only the synthetic score inputs. The planner, budget and handoff stay real."""
    def project(route, difficulty, offset, state):
        assert difficulty == 5 and offset == 0
        expected = scores[route.enter_id - 1]
        return dict(confirmed_score=0, conservative_score=0, expected_score=expected,
                    upper_score=60_000, upper_certified=False, ex_battles=0,
                    enhancements_known=True, combat_score=55_000, event_score=54_000)

    monkeypatch.setattr(score_planning, 'project_score', project)
    if diagnostics:
        # Inject a stale or malformed final report at the planner/runner boundary.
        plan = score_planning.plan_score

        def injected(*args, **kwargs):
            selected, report = plan(*args, **kwargs)
            return selected, dict(report, **diagnostics)

        monkeypatch.setattr(score_planning, 'plan_score', injected)
    config = replace(settings(target_score=target, score_screening='smart',
                              score_max_rerolls=retries), difficulty=5)
    port = Openings()
    result, events, _ = run(tmp_path, config, port)
    retired = [event for event in events if event['stage'] == 'score_retired']
    assert len(retired) == port.retires
    return result, port


@pytest.mark.parametrize('target,score', [
    (50_000, 49_000), (50_000, 49_001), (50_000, 50_000),
    (35_000, 34_000), (53_000, 52_000), (1_000, 1),
])
def test_raw_prediction_at_or_above_floor_can_start(tmp_path, monkeypatch, target, score):
    result, port = _screen(tmp_path, monkeypatch, [score], target=target)
    assert result['batch_complete']
    assert (port.enters, port.retires, port.handoffs) == (1, 0, [1])


@pytest.mark.parametrize('target', [35_000, 50_000, 53_000])
def test_only_the_last_qualifying_opening_is_handed_off(tmp_path, monkeypatch, target):
    result, port = _screen(tmp_path, monkeypatch, [target - 1_001, target - 1_000], target=target)
    assert result['batch_complete']
    assert (port.enters, port.retires, port.handoffs) == (2, 1, [2])


@pytest.mark.parametrize('diagnostics', [
    {},
    dict(map_expected_score=51_000),
    dict(map_opening_margin=2_000),
    dict(map_opening_margin=6_000),
    dict(map_observed_hit=True, samples=100, probability_percent=100.,
         probability_upper_percent=100., map_probability_upper_percent=100.),
])
def test_no_lucky_outcome_or_other_route_can_release_the_last_low_map(
        tmp_path, monkeypatch, diagnostics):
    result, port = _screen(tmp_path, monkeypatch, [48_999] * 3, retries=2, diagnostics=diagnostics)
    assert result['outcome'] == 'score_opening_below_floor'
    assert not result['batch_complete'] and port.active
    assert (port.enters, port.retires, port.handoffs) == (3, 2, [])


def test_successful_history_and_6000_upside_cannot_lower_the_cutoff(tmp_path, monkeypatch):
    history = ScoreHistory()
    history._residuals[0, 0] = [6_000] * 100
    assert history.calibration(0, 0)['upside'] == 6_000
    assert history.assess(48_999, 0, 0, 50_000)['probability_percent'] == 100
    monkeypatch.setattr(score_run, 'load_history', lambda *args, **kwargs: history)
    result, port = _screen(tmp_path, monkeypatch, [48_999, 49_000])
    assert result['batch_complete']
    assert (port.enters, port.retires, port.handoffs) == (2, 1, [2])


@pytest.mark.parametrize('diagnostics', [
    dict(expected_score=None), dict(expected_score=True),
    dict(expected_score='50000'), dict(expected_score=50_000.0),
    dict(expected_score=-1), dict(complete=False), dict(offset=False),
    dict(enhancements_known=False, expected_score=48_999),
    dict(target_score=45_000, expected_score=45_000),
])
def test_unverified_prediction_does_not_consume_a_retry_or_start_play(
        tmp_path, monkeypatch, diagnostics):
    result, port = _screen(tmp_path, monkeypatch, [50_000], diagnostics=diagnostics)
    assert result['outcome'] == 'score_opening_unverified'
    assert not result['batch_complete'] and port.active
    assert (port.enters, port.retires, port.handoffs) == (1, 0, [])


def test_zero_retries_disables_the_automatic_gate(tmp_path, monkeypatch):
    result, port = _screen(tmp_path, monkeypatch, [41_000], retries=0)
    assert result['batch_complete']
    assert (port.enters, port.retires, port.handoffs) == (1, 0, [1])


def test_existing_opening_stops_before_any_new_screening(tmp_path):
    port = Openings()
    port.active, port.enter_id, port.guild, port.difficulty = True, 1, 1, 5
    config = replace(settings(target_score=50_000, score_max_rerolls=1), difficulty=5)
    result, _, _ = run(tmp_path, config, port)
    assert result['outcome'] == 'restart_state_changed'
    assert not result['batch_complete'] and port.active
    assert (port.enters, port.retires, port.handoffs) == (0, 0, [])


def test_adopted_low_route_cannot_authorize_play_or_retirement(tmp_path):
    # Also check the local decision if a caller has already verified an old opening.
    port = Openings()
    port.active, port.enter_id, port.guild, port.difficulty = True, 1, 1, 5
    config = replace(settings(target_score=50_000, score_max_rerolls=1), difficulty=5)
    batch = Batch(config, port, Journal(tmp_path), port.binding)
    route = batch.route_for(port.read_opening(1), 1, 1)
    report = dict(complete=True, target_score=50_000, offset=0, confirmed_score=0,
                  expected_score=48_999, map_expected_score=48_999, ex_battles=0,
                  upper_score=60_000, map_upper_score=60_000, enhancements_known=True,
                  map_opening_margin=2_000)
    with pytest.raises(BatchStopped, match='^score_opening_below_floor$'):
        batch.score.select(route, dict(smart_score=report), adopted=True)
    assert port.active and (port.enters, port.retires, port.handoffs) == (0, 0, [])


def test_low_estimate_during_play_does_not_request_a_new_opening():
    policy = settings(target_score=50_000, score_screening='smart', score_max_rerolls=1).policy
    report = dict(complete=True, target_score=50_000, offset=1, confirmed_score=800,
                  expected_score=38_000, map_expected_score=38_000, upper_score=43_000,
                  map_upper_score=43_000, map_upper_certified=False, enhancements_known=True)
    assert score_run.score_reason(policy, report) not in score_run.OPENING_REJECTIONS


@pytest.mark.parametrize('last, outcome', [
    (10_999, 'score_opening_below_floor'),
    (11_000, 'offline_handoff_boundary'),
    (None, 'score_opening_unverified'),
])
def test_fast_rejection_and_final_readback_apply_the_same_floor(tmp_path, monkeypatch, wire, last, outcome):
    # The D1 protocol fixture has a 12,000-point target and an 11,000-point floor.
    def project(route, difficulty, offset, state):
        expected = 10_999 if route.enter_id == 1 else last
        return dict(confirmed_score=0, conservative_score=0, expected_score=expected,
                    upper_score=14_000, upper_certified=False, enhancements_known=True,
                    ex_battles=sum(node.block_type == 3 for node in route.nodes))

    monkeypatch.setattr(score_planning, 'project_score', project)
    wire.replies = [top(), created(1, 4), top(1), reply({}), top(),
                    created(2, 4), top(2), top(2), resumed(4), top(2)]
    result = run_wire(tmp_path, wire, target=12_000, limit=1)
    assert result.outcome == outcome
    assert wire.calls == ['top', 'enter', 'top', 'retire', 'top',
                          'enter', 'top', 'top', 'resume', 'top']
    assert [row['operation'] for row in result.ledger[::2]] == ['enter', 'retire', 'enter']
