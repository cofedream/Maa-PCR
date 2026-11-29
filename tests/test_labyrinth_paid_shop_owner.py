"""Recover the real paid fifth-area shop receipt through the normal GUI owner."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_shop
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_formation_continuation_owner import TeamPage
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'shop-paid-r595'


class PaidShop(TeamPage):
    page = 'shop'
    _checkpoint = ScreenGamePort._checkpoint
    dispatch = ScreenGamePort.dispatch

    def __init__(self, received, shelf):
        super().__init__(received)
        self.shelf = shelf
        self._screen_shop = self

    def observe(self):
        self._latest = deepcopy(self.view)
        self.observations.append(self._latest['shop_state'])
        return self._latest

    def choose_action(self, view, state, decision):
        if 'shop_balance_due' not in state:
            raise BatchStopped('inspected_paid_shelf')
        return ScreenGamePort.choose_action(self, view, state, decision)

    def _input(self, state, box, *, price, name=None, **kwargs):
        # At the last native-input boundary the real store must already contain
        # this exact close. No other new input can stand in for the recovery.
        saved = json.loads(self.path.read_bytes())
        assert state == 'complete' and price == 1350 and not self.inputs
        assert box == self.view['shop_reading']['words']['Confirm'][0]['box']
        assert saved['pending']['action']['type'] == 'shop_buy_close'
        assert saved['state']['shop_balance_due']['catalog_id'] == 14005
        self.inputs.append(state)
        self.view = self.shelf


@pytest.fixture
def paid():
    ledger, source = DUMP / 'redacted-checkpoint.json', DUMP / 'sources.json'
    if not ledger.is_file() or not source.is_file():
        pytest.skip('private R595 original purchase and native shop receipts unavailable')
    data = ledger.read_bytes()
    assert sha256(data).hexdigest() == '0f427d95ef56fc65c168034fc0fadbbf1b6bb479344b43c08c923e0b84f3e4ea'
    row, trace = json.loads(data), json.loads(source.read_bytes())
    state = row['state']
    assert row['revision'] == 595 and not row['pending'] and row['binding'] == BINDING
    assert state['last_action']['type'] == 'shop_buy_confirm'
    quote = state['last_action']['quote']
    assert (quote['catalog_id'], quote['name'], quote['gold'], quote['price']) == (14005, '防守铠甲', 8120, 1350)
    assert state['shop_balance_due'] == dict(kind='relic', catalog_id=14005, before=8120, price=1350)
    assert trace['payment_click_count'] == 1 and not trace['inputs_after_payment']
    assert not trace['shelf_observed_after_payment'] and 'owned_relic_ids' not in state
    reads = [task for task in trace['native_shop'] if task['reading']['state'] == 'complete']
    assert len(reads) == 12 and all(screen_shop.paid_receipt_matches(
        screen_shop.observed_fields(task['reading']), quote) for task in reads)
    received = deepcopy(state['last_after'])
    assert screen_shop.paid_receipt_matches(received, quote)
    # The original process never closed the notice. Only the post-close shelf
    # is controlled here; the archived 8120 shelf gives its native structure.
    observed = deepcopy(next(task['reading'] for task in trace['native_shop']
                             if task['task_id'] == trace['source_native_shelf']))
    assert observed['balance'] == 8120
    observed['balance'] = 6770
    shelf = dict(screen_shop.observed_fields(observed), handler='shop',
                 frame=sha256(b'controlled post-purchase shelf 6770').hexdigest())
    return row, received, shelf


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_item', 'wrong_receipt_cash', 'unverified_payment',
                                  'mismatched_debit', 'wrong_shelf', 'signed_still_open', 'signed_on_shelf'])
def test_owner_retires_paid_armor_only_on_the_matching_post_purchase_shelf(tmp_path, monkeypatch, paid, case):
    row, received, shelf = paid
    state = row['state']
    last = state['last_action']
    if case == 'wrong_item':
        received['shop_reading']['words']['DialogBody'][2]['text'] = '购买了别的铠甲。'
    elif case == 'wrong_receipt_cash':
        received['shop_reading']['words']['DialogBody'][-1]['text'] = '6,769'
    elif case == 'unverified_payment':
        last['type'] = 'shop_buy_quote'
    elif case == 'mismatched_debit':
        state['shop_balance_due']['catalog_id'] = 14006
    elif case == 'wrong_shelf':
        shelf['gold'] = shelf['shop_reading']['balance'] = 6769

    game = PaidShop(received, shelf)
    owner, area, game.path = open_owner(tmp_path, monkeypatch, row, game)
    if case.startswith('signed_'):
        durable = ScreenRunStore(game.path.parent, BINDING, row['settings'])
        durable.begin(dict(type='shop_buy_close', quote=deepcopy(last['quote'])), received)
        if case == 'signed_on_shelf':
            game.view = shelf
    initial = json.loads(game.path.read_bytes())

    def unknown_account():
        raise BatchStopped('unverified_current_screen')
    game.read_account_id = unknown_account
    game.restore_after_identity = lambda *_: pytest.fail('navigated away from the shop')
    monkeypatch.setattr(owner, '_checkpoint', lambda: owner.stop.now() < 100 or pytest.fail('unbounded wait'))
    with pytest.raises(BatchStopped) as result:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(game.path.read_bytes())
    if case not in ('confirmed', 'signed_on_shelf'):
        assert str(result.value) != 'inspected_paid_shelf'
        assert saved['state']['shop_balance_due'] == initial['state']['shop_balance_due']
        if case == 'wrong_shelf':
            assert game.inputs == ['complete'] and saved['pending']['action']['type'] == 'shop_buy_close'
        else:
            assert game.inputs == [] and saved == initial
        return
    assert str(result.value) == 'inspected_paid_shelf' and not saved['pending']
    assert game.inputs == (['complete'] if case == 'confirmed' else [])
    end = saved['state']
    assert end['last_action'] == dict(type='shop_buy_close', quote=last['quote'])
    assert end['last_after']['gold'] == end['last_after']['shop_reading']['balance'] == 6770
    assert end['gold'] == 6770 and 'shop_balance_due' not in end
    assert end['known_relic_ids'] == [*state['known_relic_ids'], 14005] and 'owned_relic_ids' not in end
    assert saved['completed'] == initial['completed'] and not saved['finished']
