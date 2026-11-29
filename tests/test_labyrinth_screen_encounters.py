from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_encounters as choices
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.rewards import RoleOffer


def offer(slot, role):
    return RoleOffer(slot, role, ({'text': role},))


def test_reward_choices_use_game_ids_and_only_joined_rows_add_inventory(monkeypatch):
    monkeypatch.setattr(choices, '_role_offers', lambda _: (
        (offer(0, '1001'), offer(1, '1004'), offer(2, '1007')), 1))
    response = {'action': 'select', 'choice_num': 2}

    def suggest(decision, kind, data, before, progress):
        assert kind == 'unit_choice' and data['choices'][1] == {'choice_num': 2, 'unit_id': 100401}
        return response

    port = SimpleNamespace(suggest=suggest)
    before = choices.observe(port, SimpleNamespace(kind='role_reward'))
    picked = choices.choose(port, before, {}, None)
    assert picked == {'type': 'select_unit', 'choice_num': 2, 'unit_id': 100401}
    assert 'added_unit_ids' not in before and 'owned_unit_ids' not in before
    assert not choices.reconcile(picked, before, before)
    assert not choices.reconcile(picked, before, {'scene': 'map'})
    assert not choices.reconcile(picked, before, {'scene': 'joined', 'added_unit_ids': [100101]})
    port.characters = SimpleNamespace(run=lambda *args: ({'roles_joined': ['1004']}, {}))
    joined = choices.observe(port, SimpleNamespace(kind='joined'))
    assert choices.reconcile(picked, before, joined) and joined['added_unit_ids'] == [100401]
    assert 'owned_unit_ids' not in joined


def test_partial_reward_excludes_unknown_slot_and_never_sends_partial_api(monkeypatch):
    monkeypatch.setattr(choices, '_role_offers', lambda _: ((offer(0, '1001'), offer(2, '1007')), 2))
    optimizer = SimpleNamespace(profiles={'1001': SimpleNamespace(rating=25),
                                          '1007': SimpleNamespace(rating=80)})
    monkeypatch.setattr(choices, 'configured_optimizer', lambda _: optimizer)
    port = SimpleNamespace(settings=SimpleNamespace(strategy={}),
                           suggest=lambda *args: pytest.fail('upstream requires three choices'))
    observed = choices.observe(port, SimpleNamespace(kind='role_reward'))
    action = choices.choose(port, observed, {}, None)
    assert action == {'type': 'select_unit', 'choice_num': 3, 'unit_id': 100701}
    assert choices.reconcile(action, observed, {**observed, 'remaining': 1})
    assert not choices.reconcile(action, observed, {**observed, 'remaining': 3})
    assert not choices.reconcile(action, observed, {'scene': 'unknown'})


def test_joint_character_uses_canonical_rating_with_partial_roster(monkeypatch):
    monkeypatch.setattr(choices, '_role_offers', lambda _: ((offer(0, '1807'), offer(2, '1007')), 1))
    optimizer = SimpleNamespace(profiles={'1807': SimpleNamespace(rating=73.3),
        '1183': SimpleNamespace(rating=None), '1184': SimpleNamespace(rating=None),
        '1007': SimpleNamespace(rating=40)})
    monkeypatch.setattr(choices, 'configured_optimizer', lambda _: optimizer)
    port = SimpleNamespace(settings=SimpleNamespace(strategy={}))
    observed = choices.observe(port, SimpleNamespace(kind='role_reward'))
    assert choices.choose(port, observed, {}, None)['unit_id'] == 180701


def test_changed_offer_does_not_click(monkeypatch):
    values = iter([((offer(0, '1001'), offer(1, '1002')), 1),
                   ((offer(0, '1002'), offer(1, '1001')), 1)])
    monkeypatch.setattr(choices, '_role_offers', lambda _: next(values))
    port = SimpleNamespace()
    before = choices.observe(port, SimpleNamespace(kind='role_reward'))
    with pytest.raises(BatchStopped, match='role_reward_offer_changed'):
        choices.dispatch(port, before['candidate_actions'][0], before)


def test_joined_closes_only_same_identified_party(monkeypatch):
    observed = iter((['1001', '1002'], ['1002', '1003']))
    port = SimpleNamespace(characters=SimpleNamespace(run=lambda *args:
        ({'roles_joined': next(observed)}, {})), last_scene=SimpleNamespace(kind='joined'))
    before = choices.observe(port, port.last_scene)
    action = before['candidate_actions'][0]
    assert not choices.reconcile(action, before, before)
    assert choices.reconcile(action, before, {'scene': 'relic_choice'})
    with pytest.raises(BatchStopped, match='portrait_joined_unknown'):
        choices.dispatch(port, action, before)


def test_sequential_choices_survive_animation_and_split_joined_pages():
    first = dict(type='select_unit', choice_num=1, unit_id=100101)
    second = dict(type='select_unit', choice_num=3, unit_id=100401)
    page1 = dict(scene='unit_choice', remaining=2, candidate_actions=[first])
    page2 = dict(scene='unit_choice', remaining=1, candidate_actions=[second])
    assert choices.reconcile(first, page1, page2)
    assert page2['awaiting_join_ids'] == [100101] and 'added_unit_ids' not in page2
    animation = dict(scene='character_animation', candidate_actions=[dict(type='advance_join_animation')])
    assert choices.reconcile(second, page2, animation)
    assert animation['awaiting_join_ids'] == [100101, 100401]
    assert not choices.reconcile(animation['candidate_actions'][0], animation,
                                 dict(scene='joined', added_unit_ids=[111101]))
    port = SimpleNamespace(progress={'last_after': animation}, characters=SimpleNamespace(
        run=lambda *args: ({'roles_joined': ['1004']}, {})))
    joined = choices.observe(port, SimpleNamespace(kind='joined'))
    assert choices.reconcile(animation['candidate_actions'][0], animation, joined)
    assert joined['awaiting_join_ids'] == [100101]
    close = joined['candidate_actions'][0]
    assert not choices.reconcile(close, joined, dict(scene='map'))
    next_page = dict(scene='joined', added_unit_ids=[100101],
                     candidate_actions=[dict(type='close_joined', unit_ids=[100101])])
    assert choices.reconcile(close, joined, next_page)
    assert not next_page['awaiting_join_ids']
    assert choices.reconcile(next_page['candidate_actions'][0], next_page, dict(scene='score_result'))


def test_resuming_auto_advanced_join_dialog_requires_matching_expected_character():
    port = SimpleNamespace(progress={'last_after': {'scene': 'character_animation',
        'awaiting_join_ids': [100101]}}, characters=SimpleNamespace(
        run=lambda *args: ({'roles_joined': ['1002']}, {})))
    scene = SimpleNamespace(kind='joined')
    different = choices.observe(port, scene)
    assert choices.choose(port, different, port.progress, None) is None
    port.characters.run = lambda *args: ({'roles_joined': ['1001']}, {})
    matching = choices.observe(port, scene)
    assert matching['awaiting_join_ids'] == []
    action = choices.choose(port, matching, port.progress, None)
    assert choices.reconcile(action, matching, {'scene': 'map'})


def test_pending_close_reobserves_when_joined_classification_outlasts_popup():
    action = dict(type='close_joined', unit_ids=[130901])
    before = dict(scene='joined', added_unit_ids=[130901], candidate_actions=[action])
    pending = dict(action=action, before=before)
    def lost_page(*_):
        raise BatchStopped('game_session_readback_unknown')

    scene = SimpleNamespace(kind='joined')
    port = SimpleNamespace(progress={'pending': pending, 'pending_action': action}, last_scene=scene,
        characters=SimpleNamespace(run=lost_page))
    # Let the common screen port reclassify on a fresh frame after a pure-read failure.
    with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
        choices.observe(port, scene)
    unknown = dict(scene='unknown')
    assert not choices.reconcile(action, before, unknown)
    assert choices.choose(port, unknown, port.progress, None) is None
    assert not choices.reconcile(action, before, dict(scene='joined', added_unit_ids=[100101]))
    wrong = {**before, 'added_unit_ids': [100101]}
    assert not choices.reconcile(action, wrong, dict(scene='map'))
    # A newly requested click still needs current identities, even if the coarse page is stale.
    with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
        choices.dispatch(port, action, before)
    port.progress['pending'] = {**pending, 'before': wrong}
    with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
        choices.observe(port, scene)
