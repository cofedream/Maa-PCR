"""Three-card relic offers and their acquisition modal in a screen-only run."""
from .. import native
from . import relics
from .batch import BatchStopped
from .screen_readback import is_read_miss
from .screen_relic_policy import bind_offers, policy
from .screen_relic_preview import observed_stacks


SCENES = frozenset({'relic_reward', 'item_reward'})
_CLOSE = 'LabyScreenRelicCloseOnce'
_FOLLOWING = frozenset({
    'map', 'unit_choice', 'free_role_reward', 'ticket_choice', 'joined',
    'event', 'chest', 'area_transition', 'final_clear',
})


def _reader(port):
    reader = getattr(port, '_screen_relic_reader', None)
    if reader is None:
        nodes = relics.relic_pipeline()
        close = nodes['LabyRelicObtainedCloseOnce']
        nodes[_CLOSE] = dict(close, all_of=[*close['all_of'], 'LabyRelicObtainedStaticGuard'])
        if not port.tasker.resource.override_pipeline(nodes):
            raise BatchStopped('relic_runtime_unavailable')
        reader = relics.MaaRelicReward(port.tasker, None)
        port._screen_relic_reader = reader
    return reader


def _selection(progress):
    pending = progress.get('pending')
    if pending:
        action = pending['action']
        if action.get('type') in ('select_relic', 'close_relic'):
            return action
    else:
        action = progress.get('last_action') or {}
        if action.get('type') == 'select_relic' and (progress.get('last_after') or {}).get('scene') == 'relic_obtained':
            return action
    return None


def _detail_read(reader, node):
    with reader.timings.measure('page_wait'):
        receipt = native.run(reader.tasker, node)
    if not receipt.get('native_ok') and is_read_miss(receipt, node):
        raise BatchStopped('screen_detail_readback_unknown')
    return receipt


def _offers(reader, *, observing=False):
    offers = reader.read_offers(read=lambda node: _detail_read(reader, node)) if observing else reader.read_offers()
    if any(offer.identity is None for offer in offers):
        raise BatchStopped('relic_identity_unknown')
    return offers


def _actions(offers):
    return [dict(type='select_relic', choice_num=offer.slot + 1, relic_id=offer.identity['id'],
                 name=offer.identity['name'], remaining=offer.remaining) for offer in offers]


def observe(port, scene):
    if scene.kind == 'relic_reward':
        offers = _offers(_reader(port), observing=True)
        actions = _actions(offers)
        port._screen_relic_offers = offers
        choices = [dict(choice_num=a['choice_num'], relic_id=a['relic_id'], count=1) for a in actions]
        view = dict(scene='relic_choice', choices=choices, candidate_actions=actions,
                    remaining=offers[0].remaining)
        rows = [(o.slot, o.mark, o.current, o.bonus, True) for o in offers]
        return bind_offers(view, rows, port.progress.get('relic_stacks', {}),
                           policy(port.settings.strategy, port.progress),
                           observed=observed_stacks(port, view, port.progress))
    if scene.kind != 'item_reward':
        return None
    source = _selection(port.progress)
    if source is None:
        return None
    reader = _reader(port)
    name, uid = source['name'], source['relic_id']
    with relics.obtained_guard(port.tasker, name, icon=True, static=True, relic_id=uid):
        receipt = _detail_read(reader, 'LabyRelicObtainedObserved')
        obtained = relics.relic_obtained(receipt, name, icon=True, static=True, relic_id=uid)
    if obtained['relic_id'] != uid or obtained['quantity'] != 1 or not obtained['inventory_added']:
        raise BatchStopped('relic_result_mismatch')
    close = dict(source, type='close_relic')
    return dict(scene='relic_obtained', relic_id=uid, quantity=1, remaining=source['remaining'],
                added_relic_ids=[uid], candidate_actions=[close], inventory_added=True,
                identity_method=obtained['identity_method'], relic_name=obtained['relic_name'],
                observed_result_text=obtained['observed_result_text'],
                result_read_id=receipt['task_id'], result_frame=obtained.get('result_frame'))


def choose(port, before, progress, decision):
    if before['scene'] == 'relic_obtained':
        return before['candidate_actions'][0]
    if before['scene'] != 'relic_choice':
        return None
    actions = before['candidate_actions']
    reply = port.suggest(decision, 'relic_choice', dict(choices=before['choices']), before, progress)
    if reply is not None:
        if reply.get('action') == 'select' and type(reply.get('choice_num')) is int:
            return next((action for action in actions if action['choice_num'] == reply['choice_num']), None)
        if reply.get('action') != 'noop':
            return None
    offers = port._screen_relic_offers
    if actions != _actions(offers):
        return None
    options = policy(port.settings.strategy, progress)
    stocks = {**progress.get('relic_stacks', {}), **{offer.mark: offer.current for offer in offers},
              **observed_stacks(port, before, progress)}
    selected = relics.choose_offer(offers, stocks, **options)
    if selected is None:
        selected = relics.choose_visible_offer(offers, **options)
        if selected is not None:
            from .. import player_log
            player_log.text(f'按当前可见卡面选择第{selected.slot + 1}张遗物「{selected.identity["name"]}」。')
    return actions[selected.slot] if selected is not None else None


def dispatch(port, action, before):
    if action not in before['candidate_actions']:
        raise BatchStopped('relic_input_unknown')
    reader = _reader(port)
    if action['type'] == 'select_relic' and before['scene'] == 'relic_choice':
        offers = _offers(reader)
        if _actions(offers) != before['candidate_actions']:
            raise BatchStopped('relic_offers_changed')
        with relics.selection_guard(port.tasker, offers, action['choice_num'] - 1, icon=True):
            return reader._run('LabyRelicSelectOnce', input=True)
    if action['type'] == 'close_relic' and before['scene'] == 'relic_obtained':
        with relics.obtained_guard(port.tasker, action['name'], icon=True, static=True, relic_id=action['relic_id']):
            return reader._run(_CLOSE, input=True)
    raise BatchStopped('relic_input_unknown')


def reconcile(action, before, after):
    if action not in before.get('candidate_actions', ()):
        return False
    if action['type'] == 'select_relic':
        return (before['scene'] == 'relic_choice' and after.get('scene') == 'relic_obtained'
                and after.get('relic_id') == action['relic_id'] and after.get('quantity') == 1
                and after.get('added_relic_ids') == [action['relic_id']])
    if action['type'] != 'close_relic' or before['scene'] != 'relic_obtained':
        return False
    if action['remaining'] > 1:
        return after.get('scene') == 'relic_choice' and after.get('remaining') == action['remaining'] - 1
    return after.get('scene') in _FOLLOWING
