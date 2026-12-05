"""Resume only the bound shop purchase preview; never infer payment."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth import screen_shop
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_formation_continuation_owner import TeamPage
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_move_resume import fork
from test_labyrinth_paid_departure_resume import paid_checkpoint
from test_labyrinth_relic_area_owner import open_owner


def word(text, x, y, width):
    return dict(text=text, box=[x, y, width, 20])


def quote_checkpoint():
    row = paid_checkpoint()
    row.update(revision=272, pending=None)
    item = dict(kind='relic', catalog_id=24004, reward_type=26, reward_id=24004,
                verified=True, purchasable=True, slot=1, name='炎王巨剑', price=2100,
                relic=dict(mark='强化', bonus=2))
    shelf = dict(scene='shop', handler='shop', shop_state='shop', gold=2860, frame='8' * 64,
                 shop_reading=dict(state='shop', balance=2860, items=[item], source='maa',
                                   same_frame=True, status='observed'))
    action = dict(type='shop_buy_quote', quote=screen_shop._item_quote(shelf['shop_reading'], item))
    reading = dict(state='confirmation', source='maa', same_frame=True, status='observed',
                   dialog_catalog=dict(id=24004, name='炎王巨剑', mark='强化', bonus=2),
                   words=dict(
                       DialogTitle=[word('购买确认', 582, 101, 113)],
                       Confirm=[word('确认', 755, 560, 60)],
                       DialogBody=[word('要消耗阿尔法金币×2100', 515, 158, 245),
                                   word('购买以下道具吗？', 550, 182, 168), word('炎王巨剑', 365, 238, 99),
                                   word('系列效果', 492, 424, 85), word('【强化+2】', 644, 427, 101)]))
    dialog = dict(scene='shop', handler='shop', shop_state='confirmation', frame='9' * 64,
                  shop_reading=reading)
    origin = fork('6' * 64)['map']
    origin['region'] = 3
    origin['nodes'][1]['kind'] = 'shop'
    row['state'].update(gold=2860, region=3, actual_guild_id=3, target_guild_id=3,
                        last_before=shelf, last_after=dialog, last_action=action, move_target=dict(
                            kind='shop', map=origin, target=1,
                            encounter=dict(kind='shop', scene='shop', frame='7' * 64)))
    fresh = deepcopy(dialog)
    fresh['frame'] = 'a' * 64
    fresh['shop_reading']['words']['QuoteBalance'] = [
        word('持有阿尔法金币', 385, 504, 145), word('2,860', 678, 498, 62),
        word('760', 878, 500, 37)]
    return row, fresh


class UnpaidShop(TeamPage):
    def observe(self, *, shop_quote_preview=False):
        self.observations.append(shop_quote_preview)
        return deepcopy(self.view)

    def choose_action(self, before, progress, decision):
        return screen_shop.choose(self, before, progress, decision)

    def dispatch(self, action, before):
        saved = json.loads(self.path.read_bytes())
        assert saved['pending']['action'] == action
        assert action['type'] == 'shop_buy_confirm'
        assert saved['state'].get('shop_balance_due') is None
        raise BatchStopped('inspected_new_purchase_intent')


@pytest.mark.parametrize('case', ['match', 'foreign_item', 'wrong_price', 'wrong_before', 'wrong_after',
                                  'no_balance', 'wrong_mark', 'uncertain', 'paid', 'pending', 'wrong_account',
                                  'debited', 'shelf_mismatch', 'stale_transaction'])
def test_only_the_bound_unpaid_preview_can_continue(tmp_path, monkeypatch, case):
    row, fresh = quote_checkpoint()
    readings = fresh['shop_reading']['words']
    if case == 'foreign_item':
        fresh['shop_reading']['dialog_catalog']['id'] += 1
    elif case == 'wrong_price':
        readings['DialogBody'][0]['text'] = '要消耗阿尔法金币×2101'
    elif case == 'wrong_before':
        readings['QuoteBalance'][1]['text'] = '2,861'
    elif case == 'wrong_after':
        readings['QuoteBalance'][2]['text'] = '761'
    elif case == 'no_balance':
        readings['QuoteBalance'].pop()
    elif case == 'wrong_mark':
        readings['DialogBody'][-1]['text'] = '【弱体+2】'
    elif case == 'uncertain':
        fresh['shop_reading']['same_frame'] = False
    elif case == 'paid':
        fresh['shop_reading']['state'] = fresh['shop_state'] = 'complete'
    elif case == 'pending':
        row['pending'] = dict(id='4' * 32, action=dict(type='shop_buy_confirm',
            quote=row['state']['last_action']['quote']), before=row['state']['last_after'])
    elif case == 'debited':
        row['state']['shop_balance_due'] = dict(before=2860, price=2100, kind='relic')
    elif case == 'shelf_mismatch':
        row['state']['last_before']['shop_reading']['items'][0]['catalog_id'] += 1
    elif case == 'stale_transaction':
        row['state']['move_target']['encounter']['kind'] = 'relic'
    game = UnpaidShop(fresh)
    owner, area, game.path = open_owner(tmp_path, monkeypatch, row, game)
    game.read_account_id = lambda: (_ for _ in ()).throw(BatchStopped('screen_account_requires_logged_menu'))
    if case == 'wrong_account':
        owner.request.account_id = BINDING['account_id'] + 1
    monkeypatch.setattr(owner, '_checkpoint', lambda: None)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(game.path.read_bytes())
    assert not game.inputs
    if case == 'match':
        assert str(stopped.value) == 'inspected_new_purchase_intent'
        assert game.observations == [True, False]
        assert saved['revision'] == row['revision'] + 1 and saved['completed'] == row['completed']
        assert saved['pending']['action']['quote']['identity_method'] == 'native_observed_catalog'
    else:
        assert str(stopped.value) != 'inspected_new_purchase_intent' and saved == row
