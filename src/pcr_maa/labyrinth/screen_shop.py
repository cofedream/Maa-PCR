"""Single-input shop steps for the screen-only owner and its durable action log."""
from . import shop_execution as shop
from .batch import BatchStopped
from .roles import strategy_value
from .screen_relic_policy import bind_offers, policy
from .screen_shop_lineup import reward_identity
from .strategies import MARKS, Relic, choose_relic, shop_relic


SCENES = frozenset(('shop', 'shop_confirmation', 'shop_complete', 'shop_exit_confirmation'))
_STATES = {'shop', 'confirmation', 'complete', 'refresh_confirmation', 'exit_confirmation'}
_IMPRINT_RESULT = {'unit_choice', 'ticket_choice', 'free_role_reward', 'joined', 'event_animation'}


def _adapter(port):
    if getattr(port, '_screen_shop', None) is None:
        port._screen_shop = shop.MaaShop(port.tasker, lambda **fields: fields)
        port._screen_shop.observer.stopped = port.stop
    return port._screen_shop


def observed_fields(value):
    """Keep only observations that can be rechecked after persisting an intent."""
    if (value.get('state') not in _STATES or value.get('same_frame') is not True
            or value.get('status') != 'observed'):
        return None
    result = {'scene': 'shop', 'shop_state': value['state'], 'shop_reading': value}
    if value['state'] == 'shop':
        if type(value.get('balance')) is not int or value['balance'] < 0:
            return None
        result['gold'] = value['balance']
        items = []
        for item in value['items']:
            reward = reward_identity(item)
            items.append(item if reward is None else dict(item, reward_type=reward[0], reward_id=reward[1]))
        result['shop_reading'] = dict(value, items=items)
    return result


def observe(port, scene, *, quote_preview=False):
    # Both refresh and exit dialogs match the generic confirmation template.
    # The currency and body text on the dedicated frame distinguish them.
    try:
        adapter = _adapter(port)
        value, _receipt = adapter._capture_quote_preview() if quote_preview else adapter._capture()
    except BatchStopped as error:
        if str(error) == 'shop_readback_unknown':
            return None
        raise
    view = observed_fields(value)
    if view and view['shop_state'] == 'shop':
        progress = getattr(port, 'progress', {})
        options = policy(strategy_value(port.settings, 'strategy', None), progress)
        bind_shelf(view, progress, options)
    return view


def bind_shelf(view, progress, options):
    rows = [(item['slot'], item['relic']['mark'], item['current_stacks'], item['relic']['bonus'],
             item.get('purchasable') is True)
            for item in view['shop_reading']['items']
            if item.get('kind') == 'relic' and item.get('verified') is True]
    return bind_offers(view, rows, progress.get('relic_stacks', {}), options)


def _item_quote(shelf, item):
    relic = item.get('relic') or {}
    quote = dict(gold=shelf['balance'], price=item['price'], slot=item['slot'],
                kind=item['kind'], name=item['name'], catalog_id=item.get('catalog_id'),
                mark=relic.get('mark'), bonus=relic.get('bonus'))
    if 'reward_id' in item:
        quote.update(reward_type=item['reward_type'], reward_id=item['reward_id'])
    return quote


def _confirm_identity(reading, quote):
    if reading.get('state') != 'confirmation':
        return None
    try:
        _, price = shop.confirmation_terms(reading, mark=quote['mark'], bonus=quote['bonus'])
        identity = shop._item_identity(reading, quote['name'], quote['kind'],
                                       expected_catalog_id=quote['catalog_id'])
    except BatchStopped:
        return None
    if price == quote['price'] and len(reading['words'].get('Confirm', ())) == 1:
        return identity
    return None


def unpaid_relic_quote_matches(view, quote, *, preview_balance=False):
    """Require the catalog-backed unpaid dialog and, on reconnect, both preview amounts."""
    from .screen_move_resume import _digest

    if not isinstance(view, dict) or not isinstance(quote, dict):
        return False
    gold, price = quote.get('gold'), quote.get('price')
    if (quote.get('kind') != 'relic' or type(gold) is not int or type(price) is not int
            or not 0 < price <= gold or type(quote.get('catalog_id')) is not int or quote['catalog_id'] <= 0
            or type(quote.get('bonus')) is not int or quote['bonus'] <= 0
            or not isinstance(quote.get('name'), str) or not quote['name'] or quote.get('mark') not in MARKS):
        return False
    reading = view.get('shop_reading')
    if (view.get('scene') != 'shop' or view.get('handler') != 'shop' or view.get('shop_state') != 'confirmation'
            or not _digest(view.get('frame')) or not isinstance(reading, dict) or reading.get('state') != 'confirmation'
            or reading.get('source') != 'maa' or reading.get('same_frame') is not True
            or reading.get('status') != 'observed'):
        return False
    catalog, words = reading.get('dialog_catalog'), reading.get('words')
    if (not isinstance(catalog, dict) or not isinstance(words, dict)
            or any(catalog.get(key) != quote[key] for key in ('name', 'mark', 'bonus'))):
        return False
    for field in ('DialogTitle', 'DialogBody', 'Confirm'):
        row = words.get(field)
        if not isinstance(row, list) or not row or any(not isinstance(w, dict)
                or not isinstance(w.get('text'), str) or not shop._box(w.get('box')) for w in row):
            return False
    if ([w['text'] for w in words['DialogTitle']] != ['购买确认']
            or [w['text'] for w in words['Confirm']] != ['确认']
            or _confirm_identity(reading, quote) != 'native_observed_catalog'):
        return False
    return not preview_balance or shop.quote_preview_balance_matches(reading, gold, price)


def _receipt_quote(quote):
    """Use the confirmed icon's catalog spelling only for post-payment reads."""
    if (quote.get('identity_method') != 'native_observed_catalog' or quote.get('kind') != 'relic'
            or 'reward_id' not in quote):
        return quote
    from .relic_recognition import load_catalog

    ident = quote.get('catalog_id')
    if (type(ident) is not int or type(quote['reward_id']) is not int or quote['reward_id'] != ident
            or quote.get('reward_type') != 26 or type(quote.get('bonus')) is not int
            or not isinstance(quote.get('name'), str) or not quote['name']):
        return None
    catalog = load_catalog().by_id
    fact = catalog.get(ident)
    if not fact or (fact.mark, fact.bonus) != (quote.get('mark'), quote['bonus']):
        return None
    if fact.name == quote['name']:
        return quote
    # Never treat a second known item as an OCR variant of this one.
    if any(other.name == quote['name'] for other in catalog.values()):
        return None
    return dict(quote, name=fact.name)


def saved_unpaid_relic_quote(state, *, payment=None):
    """Verify the settled shelf selection before treating its preview as a continuation."""
    from .config import valid_guild_id
    from .screen_map_registration import _nodes
    from .screen_move_resume import _digest

    action = state.get('last_action') or {}
    move = state.get('move_target') or {}
    previous = state.get('last_before') or {}
    last = state.get('last_after') or {}
    if not all(isinstance(value, dict) for value in (action, move, previous, last)):
        return None
    encounter = move.get('encounter') or {}
    origin = move.get('map') or {}
    if not isinstance(encounter, dict) or not isinstance(origin, dict):
        return None
    target = move.get('target')
    target_node = _nodes(origin).get(target) if type(target) is int else None
    if (action.get('type') != 'shop_buy_quote' or state.get('shop_balance_due') is not None
            or state.get('external_run') or not valid_guild_id(state.get('actual_guild_id'))
            or state['actual_guild_id'] != state.get('target_guild_id')
            or move.get('kind') != 'shop' or encounter.get('kind') != 'shop'
            or encounter.get('scene') != 'shop' or not _digest(encounter.get('frame'))
            or not _digest(origin.get('frame_sha256')) or origin.get('region') != state.get('region')
            or not target_node or target_node[2] != 'shop' or origin.get('current') == target
            or not all(_digest(view.get('frame')) for view in (previous, last))
            or previous['frame'] == last['frame']):
        return None
    quote = action.get('quote')
    if not isinstance(quote, dict):
        return None
    expected = quote
    if payment is not None:
        if (payment != dict(quote, identity_method='native_observed_catalog')
                or 'reward_id' not in quote):
            return None
        expected = _receipt_quote(payment)
    if not unpaid_relic_quote_matches(last, expected):
        return None
    reading = previous.get('shop_reading') or {}
    if (not isinstance(reading, dict) or previous.get('scene') != 'shop' or previous.get('handler') != 'shop'
            or previous.get('shop_state') != 'shop' or reading.get('state') != 'shop'
            or reading.get('source') != 'maa' or reading.get('same_frame') is not True
            or reading.get('status') != 'observed' or type(quote.get('slot')) is not int
            or not 0 <= quote['slot'] <= 2
            or any(type(gold) is not int or gold != quote['gold']
                   for gold in (state.get('gold'), previous.get('gold'), reading.get('balance')))
            or not isinstance(reading.get('items'), list)):
        return None
    items = [item for item in reading['items'] if isinstance(item, dict) and item.get('slot') == quote['slot']]
    if len(items) != 1:
        return None
    item = items[0]
    if payment is not None and (item.get('identity_source') != 'static_icon'
                                or item.get('catalog_name') != expected['name']):
        return None
    if (item.get('verified') is not True or item.get('purchasable') is not True
            or item.get('kind') != 'relic' or item.get('name') != quote['name'] or item.get('price') != quote['price']
            or not isinstance(item.get('relic'), dict)
            or ('reward_id' in item and 'reward_type' not in item)):
        return None
    return quote if _item_quote(reading, item) == quote else None


def _dialog_matches(reading, quote, state):
    if reading.get('state') != state or len(reading.get('words', {}).get('Confirm', ())) != 1:
        return False
    try:
        body, price = shop.confirmation_terms(reading)
        if state == 'complete':
            expected = _receipt_quote(quote)
            if expected is not quote:
                # An OCR correction must name the exact catalog item and show
                # both balances, even when the ordinary dialog omits them.
                return paid_receipt_matches(observed_fields(reading), quote)
            if '购买了' not in body or not shop.paid_details_match(reading, quote):
                return False
            if quote.get('identity_method') not in ('native_observed_catalog', 'native_observed_icon'):
                shop._item_identity(reading, quote['name'], quote['kind'])
        elif ('更新' not in body and '刷新' not in body
              or shop.refresh_dialog_balance(reading) != quote['gold']):
            return False
    except BatchStopped:
        return False
    return price == quote['price']


def paid_receipt_matches(view, quote):
    """Match the purchase named on a completion receipt and both currency amounts."""
    if not isinstance(view, dict) or not isinstance(quote, dict):
        return False
    gold, price, name = quote.get('gold'), quote.get('price'), quote.get('name')
    if type(gold) is not int or type(price) is not int or not 0 < price <= gold or not isinstance(name, str) or not name:
        return False
    reading = view.get('shop_reading')
    if (view.get('scene') != 'shop' or view.get('shop_state') != 'complete' or not isinstance(reading, dict)
            or reading.get('state') != 'complete' or reading.get('same_frame') is not True
            or reading.get('status') != 'observed' or reading.get('source') != 'maa'):
        return False
    words = reading.get('words')
    if not isinstance(words, dict):
        return False
    for field in ('DialogTitle', 'DialogBody', 'Confirm'):
        row = words.get(field)
        if not isinstance(row, list) or not row or any(not isinstance(w, dict)
                or not isinstance(w.get('text'), str) or not shop._box(w.get('box')) for w in row):
            return False
    if (len(words['DialogTitle']) != 1 or words['DialogTitle'][0]['text'] not in ('购买完成', '购买完毕')
            or len(words['Confirm']) != 1 or words['Confirm'][0]['text'] != '确认'):
        return False
    try:
        expected = _receipt_quote(quote)
        return (expected is not None and shop.confirmation_terms(reading)[1] == price
                and shop.paid_details_match(reading, expected, require_all=True))
    except (BatchStopped, ValueError):
        return False


def _choose_relic(port, before, progress, decision, strategy, area, allow_area4, available):
    if not available:
        return None
    rows = [dict(item, relic=Relic(**item['relic'])) for item in available]
    stacks = shop.calibrated_stacks({**progress.get('relic_stacks', {}),
                                    **before.get('relic_observed_stacks', {})}, rows)
    options = dict(policy(strategy, progress), area=area)
    if set(stacks) == set(MARKS):
        selected = shop_relic(stacks, rows, balance=rows[0]['balance'],
                              allow_area4=allow_area4, final_shop=before.get('final_shop') is True, **options)
        chosen = next((item for item in available if selected and item['slot'] == selected['slot']), None)
        if chosen is None:
            return None
        peers = [i for i in available if i['relic']['mark'] == chosen['relic']['mark']
                 and i['relic']['bonus'] == chosen['relic']['bonus']]
    else:
        # Only score marks actually offered on the shelf. Keep the legacy
        # weights, without guessing an unseen debuff pivot or focus.
        useful = [row['relic'] for row in rows if row['current_stacks'] < 15]
        local = choose_relic(stacks, useful, visible_only=True, **options)
        if local is None:
            return None
        chosen = next(item for item in available if item['relic']['relic_id'] == local.choice.relic_id)
        # Reversing two candidates changes the winner only on a scoring tie.
        # Only ties can be handed to the optional external component.
        peers = [item for row, item in zip(rows, available) if row['relic'] in useful and
                 choose_relic(stacks, [row['relic'], local.choice], visible_only=True, **options).choice == row['relic']]

    # When buying one of these same-price relics, ask only which single relic is
    # preferable. We have no evidence for the offscreen stock or refresh count.
    peers = [i for i in peers if i['price'] == chosen['price'] and i.get('reward_type') == 26]
    if decision is not None and chosen in peers and len(peers) > 1:
        choices = [dict(choice_num=i['slot'] + 1, relic_id=i['reward_id'], count=1) for i in peers]
        answer = port.suggest(decision, 'relic_choice', {'choices': choices}, before, progress)
        if answer and answer.get('action') == 'select':
            return next((i for i in peers if i['slot'] + 1 == answer.get('choice_num')), chosen)
    return chosen


def _under_refresh_limit(strategy, progress):
    limit = strategy_value(strategy, 'shop_refresh_limit', 0)
    count = progress.get('shop_refresh_count', 0)
    return not limit or type(count) is int and 0 <= count < limit


def _shelf_action(port, before, progress, decision):
    reading = before['shop_reading']
    due = progress.get('shop_balance_due')
    if due and before['gold'] != due['before'] - due['price']:
        return None
    settings = port.settings
    leave = {'type': 'shop_leave'}
    if not strategy_value(settings, 'buy_relics', True):
        return leave
    strategy = strategy_value(settings, 'strategy', None)
    area = before.get('region', progress.get('region'))
    refresh_permitted = (strategy_value(settings, 'refresh_shop', True) and type(area) is int
                         and area >= strategy_value(strategy, 'refresh_from_area', 5))
    if area == 4 and not refresh_permitted and before.get('final_shop') is not True:
        return leave
    items = reading['items']
    rarity = strategy_value(strategy, 'area3_shop_min_relic_rarity', 0) if area == 3 else 0
    available = [item for item in items if item.get('purchasable') is True
                 and item.get('verified') is True and item['kind'] == 'relic'
                 and (not rarity or type(item.get('rarity')) is int and item['rarity'] >= rarity)]
    choice = _choose_relic(port, before, progress, decision, strategy, area,
                           refresh_permitted or before.get('final_shop') is True, available)
    if choice:
        return {'type': 'shop_buy_quote', 'quote': _item_quote(reading, choice)}
    price = shop.refresh_quote(reading)
    minimum = strategy_value(strategy, 'refresh_min_balance', 0)
    stock = reading.get('stock_state')
    exhausted = stock == 'exhausted' or bool(rarity and stock == 'ready' and not available)
    if (refresh_permitted and _under_refresh_limit(strategy, progress) and exhausted
            and shop._refresh_within_budget(reading, price, minimum)):
        return {'type': 'shop_refresh_quote', 'quote': {'gold': before['gold'], 'price': price}}
    if reading.get('stock_state') == 'unknown':
        return None
    imprint = min((i for i in items if i['kind'] == 'role_imprint' and i.get('purchasable')
                   and i.get('verified')), key=lambda i: (i['choice_imprint'], i['slot']), default=None)
    if imprint:
        return {'type': 'shop_buy_quote', 'quote': _item_quote(reading, imprint)}
    return leave


def choose(port, before, progress, decision):
    state = before['shop_state']
    if state == 'shop':
        return _shelf_action(port, before, progress, decision)
    last = progress.get('last_action') or {}
    quote = last.get('quote')
    reading = before.get('shop_reading') or {}
    if state == 'exit_confirmation' and last.get('type') == 'shop_leave':
        return {'type': 'shop_leave_confirm'}
    if not quote:
        return None
    if state == 'confirmation' and last.get('type') == 'shop_buy_quote':
        method = _confirm_identity(reading, quote)
        if method:
            return {'type': 'shop_buy_confirm', 'quote': dict(quote, identity_method=method)}
    if last.get('type') == 'shop_buy_confirm' and _dialog_matches(reading, quote, 'complete'):
        return {'type': 'shop_buy_close', 'quote': quote}
    if last.get('type') == 'shop_refresh_quote' and _dialog_matches(reading, quote, 'refresh_confirmation'):
        strategy = strategy_value(port.settings, 'strategy', None)
        minimum = strategy_value(strategy, 'refresh_min_balance', 0)
        if _under_refresh_limit(strategy, progress) and quote['gold'] - quote['price'] >= minimum:
            return {'type': 'shop_refresh_confirm', 'quote': quote}
    return None


def dispatch(port, action, before):
    op = action['type']
    if op == 'shop_leave':
        return port.runtime.perform(port.last_scene, 'leave_shop')
    adapter = _adapter(port)
    reading = before['shop_reading']
    if op == 'shop_leave_confirm':
        if reading.get('state') != 'exit_confirmation':
            raise BatchStopped('shop_exit_unknown')
        return adapter._input('exit_confirmation', reading['words']['Confirm'][0]['box'])
    quote = action['quote']
    cost = quote['price']
    if op == 'shop_buy_quote':
        item = next((i for i in reading['items'] if i.get('purchasable') is True
                     and _item_quote(reading, i) == quote), None)
        if item:
            return adapter._input('shop', item['box'], name=quote['name'], price=cost)
    if op == 'shop_refresh_quote' and reading.get('balance') == quote['gold']:
        return adapter._input('refresh', reading['words']['Refresh'][0]['box'],
                              price=cost, refresh_balance=quote['gold'])
    if op == 'shop_buy_confirm' and _confirm_identity(reading, quote) == quote['identity_method']:
        return adapter._input('confirmation', reading['words']['Confirm'][0]['box'], name=quote['name'],
                              price=cost, mark=quote['mark'], bonus=quote['bonus'],
                              catalog_id=quote['catalog_id'], identity_method=quote['identity_method'])
    if op == 'shop_buy_close' and _dialog_matches(reading, quote, 'complete'):
        name = None if quote['identity_method'] in ('native_observed_catalog', 'native_observed_icon') else quote['name']
        expected = _receipt_quote(quote)
        return adapter._input('complete', reading['words']['Confirm'][0]['box'], price=cost, name=name,
                              paid_quote={key: expected[key] for key in ('gold', 'price', 'name')},
                              full_receipt=paid_receipt_matches(before, quote))
    if op == 'shop_refresh_confirm' and _dialog_matches(reading, quote, 'refresh_confirmation'):
        return adapter._input('refresh_confirmation', reading['words']['Confirm'][0]['box'],
                              price=cost, dialog_balance=quote['gold'])
    raise BatchStopped('shop_quote_changed')


def reconcile(action, before, after):
    op, scene, state = action['type'], after.get('scene'), after.get('shop_state')
    if op == 'shop_leave':
        return scene == 'map' or state == 'exit_confirmation'
    if op == 'shop_leave_confirm':
        return scene == 'map'
    reading = after.get('shop_reading') or {}
    quote = action.get('quote') or {}
    if op == 'shop_buy_quote':
        return _confirm_identity(reading, quote) is not None
    if op == 'shop_buy_confirm':
        return _dialog_matches(reading, quote, 'complete')
    if op == 'shop_refresh_quote':
        return _dialog_matches(reading, quote, 'refresh_confirmation') or (
            state == 'shop' and after.get('gold') == quote['gold'] - quote['price'])
    if op == 'shop_buy_close' and quote['kind'] == 'role_imprint' and scene in _IMPRINT_RESULT:
        return True  # The outstanding debit must still be checked upon returning to the shelf.
    if op in ('shop_refresh_confirm', 'shop_buy_close'):
        return state == 'shop' and after.get('gold') == quote['gold'] - quote['price']
    return False
