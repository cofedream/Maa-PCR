"""Cross the owner, protocol acquisition, play and accounting boundaries without a device."""
import json
from hashlib import sha256
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.autoplay import MaaRunActions, remaining_shops_in_route
from pcr_maa.labyrinth.batch import Batch
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.events import Choice, Planner
from pcr_maa.labyrinth.owned_runtime import ConfigurationError, parse_request
from pcr_maa.labyrinth.routes import Policy
from pcr_maa.preset_execution import Journal
from test_labyrinth import Port
from test_labyrinth_autoplay import make, route_for, sequence
from test_labyrinth_legacy_checkpoint import request_body


def summaries(folder):
    partition = sha256(b'laby-stats-v1:123').hexdigest()
    return [json.loads(path.read_bytes()) for path in sorted((folder / 'statistics' / partition).glob('*.json'))]


def test_existing_settings_stay_equivalent_for_resume():
    current = Settings((Goal(1, 1),)).payload()
    assert current['route'] == dict(mode='value', perfect_start=True, allowance=1, third_choice='relic',
                                    area3_bosses=[312505, 319604], area5_bosses=[310103])
    assert 'shop_planning' not in current['strategy']
    defaults = dict(current, route=dict(current['route'], target_score=0, min_ex_battles=0),
                    strategy=dict(current['strategy'], shop_planning='legacy'))
    assert Settings.parse(defaults).payload() == current


@pytest.mark.parametrize('mode', ['stable', 'fast', 'score', 'value'])
def test_protocol_options_do_not_fall_through_to_screen(tmp_path, mode):
    request = request_body(tmp_path)
    settings = request['settings']
    settings['route']['mode'] = mode
    if mode == 'value':
        settings['strategy']['shop_planning'] = 'adaptive'
    if mode == 'score':
        settings['route'].update(target_score=52000, min_ex_battles=2)
    with pytest.raises(ConfigurationError):
        parse_request(dict(request))
    request.update(access_mode='protocol', account_id=123,
                   credentials={'username': 'synthetic', 'password': 'fixture'})
    parsed = parse_request(request)
    assert parsed.access_mode == 'protocol' and parsed.settings.payload() == settings


@pytest.mark.parametrize('difficulty,maximum', [(1, 16), (2, 29), (5, 29)])
def test_impossible_ex_request_never_reaches_rerolls(difficulty, maximum):
    settings = Settings((Goal(1, 1),), difficulty=difficulty).payload()
    settings['route'].update(mode='score', min_ex_battles=maximum)
    assert Settings.parse(settings).policy.min_ex_battles == maximum
    settings['route']['min_ex_battles'] += 1
    with pytest.raises(ValueError, match='min_ex_battles'):
        Settings.parse(settings)


@pytest.mark.parametrize('option', [False, None, 1, ['adaptive'], 'automatic'])
def test_shop_planning_does_not_coerce_untrusted_options(option):
    settings = Settings((Goal(1, 1),)).payload()
    settings['strategy']['shop_planning'] = option
    with pytest.raises(ValueError, match='invalid_shop_planning'):
        Settings.parse(settings)


def test_score_reference_is_never_retirement_consent(tmp_path):
    port, lines = Port(), []
    settings = Settings((Goal(1, 2),), difficulty=1, policy=Policy(mode='score', target_score=999999))
    result = Batch(settings, port, Journal(tmp_path), port.binding, log=lines.append).run()
    assert result['batch_complete'] and result['completed'] == {1: 2}
    assert (port.enters, port.retires) == (2, 0)
    assert sum('距目标还差' in line for line in lines) == 2
    rows = summaries(tmp_path)
    assert len(rows) == 2
    assert all(row['outcome'] == 'cleared' and 0 < row['estimated_score'] < row['target_score']
               and row['settled_score'] is None for row in rows)
    assert all(row['estimated_score'] == row['route_estimates']['score'] for row in rows)


def test_compare_the_same_anonymous_map_in_play_and_offline(tmp_path, capsys):
    from scripts.compare_labyrinth_routes import main

    port = Port()
    settings = Settings((Goal(1, 1),), difficulty=1, policy=Policy(mode='stable'))
    assert Batch(settings, port, Journal(tmp_path), port.binding).run()['batch_complete']
    row, = summaries(tmp_path)
    file, = (tmp_path / 'statistics').glob('*/*.json')
    original = file.read_bytes()
    assert main([str(file)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert file.read_bytes() == original
    assert result['original']['block_ids'] == [node['block_id'] for node in row['route']]
    assert result['plans']['stable']['block_ids'] == result['original']['block_ids']
    assert set(result['plans']) == {'stable', 'fast', 'score'}
    assert {k: v['estimated_score'] for k, v in result['plans'].items()} == row['route_estimates']
    assert (port.enters, port.retires) == (1, 0)


@pytest.mark.parametrize('fault', ['no_map', 'extra', 'duplicate', 'unknown', 'jump', 'link',
                                   'field', 'oversize', 'unreadable', 'bad_policy', 'mode'])
def test_compare_rejects_untrusted_or_partial_summaries(tmp_path, capsys, fault):
    from scripts.compare_labyrinth_routes import main

    port = Port()
    Batch(Settings((Goal(1, 1),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    row, = summaries(tmp_path)
    if fault == 'no_map':
        del row['map_list']
    elif fault == 'extra':
        row['map_list'][0]['name'] = 'confidential'
    elif fault == 'duplicate':
        row['map_list'].append(row['map_list'][0])
    elif fault == 'unknown':
        row['route'][0]['block_id'] = 999999
    elif fault == 'jump':
        del row['route'][1]
    elif fault == 'link':
        row['map_list'][0]['next_block_id_list'] = [999999]
    elif fault == 'bad_policy':
        row['route_policy']['area3_bosses'] = 'confidential'
    elif fault == 'mode':
        row['mode'] = 'fast'
    file = tmp_path / 'confidential.json'
    raw = json.dumps(row)
    if fault == 'field':
        raw = '{"version":1,' + raw[1:]
    if fault == 'oversize':
        raw += ' ' * (256 * 1024)
    if fault != 'unreadable':
        file.write_text(raw, encoding='utf-8')
    assert main([str(file)]) == 1
    output = capsys.readouterr()
    assert not output.out
    assert json.loads(output.err) == dict(index=1, error='invalid_or_missing_replay')


def test_unavailable_comparison_is_not_a_game_error(tmp_path, monkeypatch):
    from pcr_maa.labyrinth import route_planning

    def unavailable(*args):
        raise ValueError('incomplete_map')

    monkeypatch.setattr(route_planning, 'compare_routes', unavailable)
    port = Port()
    result = Batch(Settings((Goal(1, 1),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    row, = summaries(tmp_path)
    assert result['batch_complete'] and row['outcome'] == 'cleared'
    assert 'route_estimates' not in row and row['estimated_score'] > 0


def test_ex_filter_explains_rejection_and_honours_disabled_reroll(tmp_path):
    port, lines = Port(), []
    settings = Settings((Goal(1, 1),), difficulty=1, policy=Policy(mode='score', min_ex_battles=1), reroll=False)
    result = Batch(settings, port, Journal(tmp_path), port.binding, log=lines.append).run()
    assert result['outcome'] == 'opening_not_matching' and port.retires == 0
    assert any('最多有 0 场 EX' in line for line in lines)
    assert not summaries(tmp_path)


def test_terminal_score_is_never_authority_for_settlement(tmp_path):
    class IncompletePort(Port):
        def play(self, route, batch):
            batch.statistics.score(52000)
            return dict(super().play(route, batch), clear_verified=False)

    port = IncompletePort()
    result = Batch(Settings((Goal(1, 1),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    row, = summaries(tmp_path)
    assert result['completed'] == {1: 0} and result['outcome'] == 'clear_unknown'
    assert row['outcome'] == 'unknown' and row['settled_score'] is None
    assert port.enters == 1 and not port.retires


def test_confirmed_defeat_has_its_own_record_and_preserves_legacy_attempts(tmp_path):
    class DefeatedPort(Port):
        def play(self, route, batch):
            return dict(super().play(route, batch), outcome='defeated', clear_verified=False, failure_verified=True)

        def resume_failed_run(self, enter_id):
            assert enter_id == self.enter_id

    port = DefeatedPort()
    result = Batch(Settings((Goal(1, 1, 'attempts'),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    row, = summaries(tmp_path)
    assert result['batch_complete'] and row['outcome'] == 'failed' and row['settled_score'] is None
    assert (port.enters, port.retires) == (1, 1)


def test_summary_storage_failure_does_not_block_confirmed_clear(tmp_path):
    (tmp_path / 'statistics').write_text('occupied', encoding='utf8')
    port = Port()
    result = Batch(Settings((Goal(1, 1),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    assert result['batch_complete'] and result['completed'] == {1: 1}
    assert (tmp_path / 'statistics').read_text(encoding='utf8') == 'occupied'


def test_selected_path_only_supplies_remaining_shop_count():
    route = route_for([1, 7, 2, 7, 7, 8])
    assert [remaining_shops_in_route(route, route.nodes[i]) for i in (1, 3, 4)] == [2, 1, 0]
    assert remaining_shops_in_route(route, SimpleNamespace(block_id=99999)) is None


@pytest.mark.parametrize('areas,refresh,start,expected', [
    ((3, 4, 5), True, 5, 2), ((3, 4, 5), True, 4, 2),
    ((3, 4, 5), False, 3, 2), ((3, 4), False, 5, 1),
    ((3, 4, 4, 5), True, 5, 3), ((3, 4, 4), True, 5, 2),
    ((3, 5), False, 5, 1), ((3,), True, 5, 0),
])
def test_each_shop_counts_even_on_area_four_without_equal_wallet_reserve(areas, refresh, start, expected):
    from pcr_maa.labyrinth.config import Strategy
    from pcr_maa.labyrinth.shop_planning import choose_shop

    settings = Settings((Goal(1, 1),), difficulty=5, refresh_shop=refresh,
                        strategy=Strategy(shop_planning='adaptive', refresh_from_area=start))
    nodes = [SimpleNamespace(block_id=index+1, block_type=7, area=area) for index, area in enumerate(areas)]
    route = SimpleNamespace(nodes=nodes)
    remaining = remaining_shops_in_route(route, nodes[0], settings=settings)
    assert remaining == expected
    offer = dict(kind='relic', rarity=2, price=1820)
    assert choose_shop(area=areas[0], balance=2400, offers=[offer], final_shop=not remaining).offer is offer
    assert remaining_shops_in_route(route, nodes[-1], settings=settings) == 0


def test_only_observed_inventory_ids_reach_the_next_shop(monkeypatch):
    from pcr_maa.labyrinth import shop_execution
    from pcr_maa.labyrinth.config import Strategy
    from pcr_maa.labyrinth.shop_planning import choose_shop

    received = []

    class Shelf:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, batch, enter_id, block_id, **options):
            received.append((options['remaining_shops'], options['final_shop'], options['owned_relic_ids']))
            if options['area'] == 3:
                # The two later shops used to reduce this visit to 800 coins.
                assert options['remaining_shops'] == 2
                offer = dict(kind='relic', rarity=1, price=1170)
                assert choose_shop(area=3, balance=2400, offers=[offer]).offer is offer
            return {'purchases': [{'inventory_added': True, 'relic_id': 21004},
                                  {'inventory_added': False, 'relic_id': 21003}]}

    monkeypatch.setattr(shop_execution, 'MaaShop', Shelf)
    route = route_for([1, 7, 7, 7, 8], areas=[3, 3, 4, 5, 5])
    actions = MaaRunActions.__new__(MaaRunActions)
    actions.owned_relic_ids = set()
    actions.owned, actions.stacks, actions.relic_focus = [], {}, None
    actions.characters = actions.tasker = actions.stamp = None
    actions.batch = SimpleNamespace(settings=Settings((Goal(1, 1),), difficulty=5,
                                    strategy=Strategy(shop_planning='adaptive')), timings=None)
    actions._context = lambda: None
    for relic_id in (21001, '21002', None, True, -1, 0):
        actions._remember_relic({'inventory_added': True, 'relic_id': relic_id})
    actions.shop(route, route.nodes[1])
    actions.shop(route, route.nodes[2])
    actions.shop(route, route.nodes[3])
    assert received == [(2, False, (21001,)), (1, False, (21001, 21004)), (0, True, (21001, 21004))]


@pytest.mark.parametrize('event', [1105, 1109, 1113, 1117])
@pytest.mark.parametrize('mode,normal,extreme,slot', [
    ('stable', 95, 70, 1), ('stable', 75, 90, 2), ('stable', 90, 90, 1),
    ('fast', 75, 90, 1), ('fast', 0, 50, 2),
    ('score', 95, 70, 2), ('value', 95, 70, 2), ('template', 95, 70, 2),
])
def test_arena_uses_route_preference_without_overriding_player_or_disabled_buttons(event, mode, normal, extreme, slot):
    def arena(override=None, disabled=None, rejected=()):
        planner = Planner(SimpleNamespace(profiles={}), normal_win_rate=normal, extreme_win_rate=extreme,
                          route_mode=mode, event_choice_overrides={event: event * 10 + override} if override else {})
        choices = [Choice(event * 10 + i, i, (1, 2, 3, 4), 0. if disabled == i else .95) for i in (2, 1)]
        decision = planner.decide(event, choices, (), None, {}, trusted=True, rejected=frozenset(rejected))
        assert decision.action_safe
        return decision.choice.slot

    assert arena() == slot
    assert arena(override=3-slot) == 3-slot
    assert arena(disabled=slot) == 3-slot
    assert arena(rejected=[event*10+slot]) == 3-slot


def test_verified_final_page_and_formation_reach_local_summary(tmp_path):
    kinds = [1, 2, 8]
    route, pages = route_for(kinds), sequence(kinds)
    pages[-2] = ('final_clear', {'settled_score': 11400})
    runner, batch, _, _, actions = make(tmp_path, route, pages)
    batch._begin_statistics(route, 1)
    actions.prepare_team = lambda *a, **kw: {'team': ['1001', '1002', '1003']}
    result = runner.play(route, batch, roles=('1001', '1002', '1003'))
    assert result['clear_verified'] and result['outcome'] == 'cleared'
    batch.statistics.finish(result['outcome'])
    row, = summaries(tmp_path)
    assert row['settled_score'] == 11400
    assert [e['block_id'] for e in row['events'] if e['kind'] == 'node'] == result['confirmed_nodes']
    assert len([e for e in row['events'] if e['kind'] == 'formation']) == 2
