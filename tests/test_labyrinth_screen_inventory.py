from types import SimpleNamespace

from pcr_maa.labyrinth import screen_inventory as inventory


def test_only_explicit_zero_counters_prove_empty_inventory():
    port = SimpleNamespace(progress={})
    assert inventory.map_facts(port, {'scene': 'map', 'gold': 0}) == {'scene': 'map', 'gold': 0}
    assert inventory.map_facts(port, {'scene': 'map', 'unit_count': 0, 'relic_count': 2}) == {
        'scene': 'map', 'unit_count': 0, 'relic_count': 2, 'owned_unit_ids': []}
    assert 'owned_unit_ids' not in inventory.map_facts(port, {'scene': 'map', 'unit_count': False})


def test_complete_and_previously_attempted_counts_skip_reopening():
    before = dict(scene='map', unit_count=4, relic_count=3, region=1)
    progress = dict(owned_unit_ids=[100101, 100201, 100301, 100401], inventory_attempts={'relic_count': 3})
    assert inventory.choose_map(None, before, progress) is None
    resumed = dict(progress, resume_map_inventory=True, inventory_attempts={})
    assert inventory.choose_map(None, before, resumed)['type'] == 'inventory_roles_open'
    resumed['inventory_attempts']['unit_count'] = 4
    assert inventory.choose_map(None, before, resumed)['type'] == 'inventory_relics_open'
    progress['owned_unit_ids'].pop()
    assert inventory.choose_map(None, before, progress) == dict(type='inventory_roles_open', region=1, unit_count=4)
    assert inventory.choose_map(None, before, dict(progress, move_target={'region': 1})) is None


def test_reconciled_multi_page_roster_preserves_forms_and_refuses_untrusted_matches():
    origin = dict(type='inventory_roles_open', region=2, unit_count=4)
    first = dict(stable=True, signature='cards1', scrollbar=dict(visible=True, can_scroll=True, position=0),
                 cards=[dict(character_id='1100', trusted=True), dict(character_id='1101', trusted=True),
                        dict(character_id='1102', trusted=False)])
    view = inventory._role_view(origin, first)
    assert 'owned_unit_ids' not in view
    step = inventory.choose(None, view, {}, None)
    assert step['direction'] == 'down'
    second = dict(stable=True, signature='cards2', scrollbar=dict(visible=True, can_scroll=True, position=.95),
                  cards=[dict(character_id='1101', trusted=True), dict(character_id='1102', trusted=True),
                         dict(character_id='110301', trusted=True)])
    after = inventory._role_view(step, second)
    assert inventory.reconcile(step, view, view) is False
    assert inventory.reconcile(step, view, after) is True
    assert after['owned_unit_ids'] == [110001, 110101, 110201, 110301]
    close = inventory.choose(None, after, {}, None)
    assert close['inventory_complete'] is True
    port = SimpleNamespace(progress={'pending_action': close})
    assert inventory.map_facts(port, dict(scene='map', unit_count=3, region=2)).get('owned_unit_ids') is None
    assert inventory.map_facts(port, dict(scene='map', unit_count=4, region=3)).get('owned_unit_ids') is None
    returned = inventory.map_facts(port, dict(scene='map', unit_count=4, region=2))
    assert inventory.reconcile(close, after, returned) is True and returned['owned_unit_ids'] == close['owned_unit_ids']


def test_unreadable_or_incomplete_status_window_can_be_closed_without_publishing_a_roster():
    origin = dict(type='inventory_roles_open', region=1, unit_count=3)
    view = inventory._role_view(origin, None)
    assert view == dict(scene='inventory_roles', unit_count=3, region=1)
    action = inventory.choose(None, view, {}, None)
    assert action['type'] == 'inventory_roles_close' and action['inventory_complete'] is False
    assert inventory.reconcile(action, view, dict(scene='map', unit_count=3, region=2)) is False
    assert inventory.choose_map(None, dict(scene='map', unit_count=3, region=1),
                                dict(inventory_attempts={'unit_count': 3})) is None
