"""A single navigation action and independently verified battle switch targets."""
from types import SimpleNamespace

import pytest

from pcr_maa import clan_battle_characters as characters, clan_battle_native as battle


@pytest.mark.parametrize('answer', ['expected', 'other', None, TimeoutError()])
def test_exact_page_is_required_and_navigation_is_never_reissued(answer):
    calls = []

    def wait(names, *, seconds):
        calls.append((names, seconds))
        if isinstance(answer, Exception):
            raise answer
        return answer

    port = SimpleNamespace(run=lambda name, *, click: calls.append((name, click)), wait=wait)
    if answer == 'expected':
        assert battle.navigate_once(port, 'move', 'expected') == 'expected'
    else:
        with pytest.raises((TimeoutError, RuntimeError)):
            battle.navigate_once(port, 'move', 'expected')
    assert calls == [('move', True), (['expected'], 10)]


@pytest.mark.parametrize('opening', [True, False])
@pytest.mark.parametrize('slot', [0, 1, 2, 3, 4])
def test_switch_target_is_specific_to_the_page_and_current_state(opening, slot):
    state = dict(auto=True, sets=[False] * 5)
    prefix = 'opening' if opening else 'battle'
    pick = lambda changes: characters._switch_target(state, params | changes, opening=opening)
    params = dict(mode=prefix + '_set', slot=slot, previous=False, desired=True)
    assert pick({}) == ([403 + 116 * slot, 311, 6, 6] if opening else [280 + 160 * slot, 560, 75, 65])
    for fault in (dict(previous=0), dict(desired=1), dict(desired=False), dict(slot=True),
                  dict(slot=-1), dict(slot=5), dict(previous=True, desired=False),
                  dict(mode=('battle' if opening else 'opening') + '_set')):
        assert pick(fault) is None
    params = dict(mode=prefix + '_auto', previous=True, desired=False)
    assert pick({}) == ([634, 473, 6, 6] if opening else [1190, 528, 55, 55])
    assert pick(dict(previous=False, desired=True)) is None
    assert pick(dict(mode=prefix + '_read')) == [0, 0, 1, 1]

