"""Match a verified reply to the action the screen handler actually chose on that frame."""

_CARDS = {
    'unit_choice': ('select_unit', 'unit_id'),
    'ticket_choice': ('select_ticket', 'ticket_id'),
    'relic_choice': ('select_relic', 'relic_id'),
}


def adopted_choice(kind, reply, observation, selected_action):
    """The caller supplies only a reply received during this choose_action call."""
    if not all(isinstance(value, dict) for value in (reply, observation, selected_action)):
        return False
    try:
        return _matches(kind, reply, observation, selected_action)
    except (AttributeError, KeyError, TypeError, ValueError):
        # Incomplete or older observation shapes cannot establish attribution.
        return False


def _matches(kind, reply, observation, selected_action):
    scene = observation.get('scene')
    operation = selected_action.get('type')
    if kind == 'path' and reply.get('action') == 'move' and scene == 'map' and operation == 'move':
        from .screen_map import _kind, _node, _options
        graph = observation['map']
        block = observation.get('block_id')
        current = _node(graph, graph['current'])
        if not (graph.get('complete') is True and graph.get('service_map') and current
                and type(block) is int and block > 0 and current.get('block_id') == block):
            return False
        options = (_node(graph, uid) for uid in _options(graph))
        matches = [node for node in options if node.get('block_id') == reply['next_block_id']]
        return (len(matches) == 1 and selected_action.get('target') == matches[0]['id']
                and selected_action.get('kind') == _kind(matches[0]))
    if kind == 'team' and reply.get('action') == 'team' and scene == 'team':
        from .screen_formation import _EDIT, _role
        if (operation not in _EDIT and operation != 'start_battle'
                or not selected_action.get('plan_note', '').startswith('采用决策器推荐的队伍。')):
            return False
        tables = [sorted(_role(uid) for uid in party) for party in reply['parties']]
        capacity = 3 if observation['page'] == 'boss' else 1
        return (len(tables) <= capacity and selected_action.get('page') == observation['page']
                and selected_action.get('tables') == tables + [[] for _ in range(capacity - len(tables))])
    choice = reply.get('choice_num')
    if reply.get('action') != 'select' or type(choice) is not int or choice < 1:
        return False
    if kind == 'relic_choice' and scene == 'shop' and operation == 'shop_buy_quote':
        from .screen_shop import _item_quote
        shelf = observation['shop_reading']
        items = [item for item in shelf['items'] if item['slot'] == choice - 1
                 and item.get('reward_type') == 26 and item.get('kind') == 'relic'
                 and item.get('verified') is True and item.get('purchasable') is True]
        return len(items) == 1 and selected_action.get('quote') == _item_quote(shelf, items[0])
    if scene != kind or selected_action not in observation.get('candidate_actions', ()):
        return False
    if kind == 'event' and operation == 'event_select':
        return (selected_action.get('event_id') == observation['event_id']
                and any(row['choice_num'] == choice and row['choice_id'] == selected_action['choice_id']
                        for row in observation['options']))
    if kind in _CARDS:
        action_type, identity = _CARDS[kind]
        return (operation == action_type and selected_action.get('choice_num') == choice
                and any(row['choice_num'] == choice and row[identity] == selected_action[identity]
                        for row in observation['choices']))
    return False
