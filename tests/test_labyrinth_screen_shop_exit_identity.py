from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_screen_shop_area_transfer import case, map_view


def port_for(*pages):
    reads = iter(pages)
    return SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False,
                           observe=lambda: next(reads), set_progress=lambda state: None)


def test_area_four_terminal_shop_restores_from_active_home_once(monkeypatch):
    state, pending, home, first, _ = case()
    original = deepcopy((state, pending))
    inputs = []
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: inputs.append((action, before)))
    result = screen_account.restore_after_identity(port_for(home, first), state, pending)
    assert result == {'shop_exit_home': home}
    assert inputs == [({'type': 'continue_labyrinth'}, home)]
    assert (state, pending) == original


@pytest.mark.parametrize('fault', ['wrong_tickets', 'idle', 'forged_dialog', 'wrong_encounter',
                                   'changed_shelf_balance', 'pending_debit'])
def test_terminal_shop_without_matching_exit_and_active_home_cannot_continue(monkeypatch, fault):
    state, pending, home, _, _ = case()
    if fault == 'wrong_tickets':
        home['ticket_count'] = 41
    elif fault == 'idle':
        home['run_active'] = False
    elif fault == 'forged_dialog':
        pending['before']['shop_reading']['words']['DialogBody'] = [{'text': '确定购买吗？'}]
    elif fault == 'wrong_encounter':
        state['move_target']['encounter']['kind'] = 'relic'
    elif fault == 'changed_shelf_balance':
        state['last_before']['shop_reading']['balance'] += 1
    else:
        state['shop_balance_due'] = dict(kind='relic', price=600, before=1000)
    original = deepcopy((state, pending))
    monkeypatch.setattr(screen_entry, 'dispatch', lambda *_: pytest.fail('unverified shop exit continued'))
    with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
        screen_account.restore_after_identity(port_for(home), state, pending)
    assert (state, pending) == original


@pytest.mark.parametrize('ordinary', ['earlier_area', 'nonterminal_target'])
def test_ordinary_shop_continues_without_terminal_shop_home_receipt(monkeypatch, ordinary):
    state, pending, home, _, _ = case()
    origin = state['move_target']['map']
    if ordinary == 'earlier_area':
        origin['region'] = 3
    else:
        origin['nodes'].append(dict(id=2, kind='event', active=True, box=[915, 438, 150, 166]))
        origin['edges'].append([0, 2])
        origin['rails']['pairs'].append(dict(source=0, target=2, state='connected', evidence='bright_ribbon'))
        origin['survey'].update(end=None, columns=[[0], [1, 2]])
    resumed = map_view(origin['region'], 57, gold=state['gold'])
    inputs = []
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: inputs.append(action['type']))
    assert screen_account._restore_page(state, pending) == 'active_run'
    assert screen_account.restore_after_identity(port_for(home, resumed), state, pending) is None
    assert inputs == ['continue_labyrinth']
