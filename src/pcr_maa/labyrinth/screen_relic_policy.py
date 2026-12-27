"""Carry verified mark levels across free rewards and shop purchases."""
from .roles import strategy_value
from .strategies import MARKS


def policy(strategy, progress):
    from .relic_planning import from_screen
    return dict(
        planning=lambda: from_screen(progress),
        area=progress.get('region'), locked_focus=progress.get('relic_focus'),
        priority=strategy_value(strategy, 'relic_mark_priority', ()),
    )


def bind_offers(view, offers, *, observed=None):
    """Capture only measured counts. The confirmed receipt determines the acquired mark."""
    seen = dict(observed or {})
    awards = {}
    for slot, mark, current, bonus, eligible in offers:
        if mark not in MARKS or type(current) is not int or not 0 <= current <= 30:
            continue
        seen[mark] = current
        if eligible:
            awards[str(slot)] = dict(mark=mark, current=current, bonus=bonus)
    if awards:
        view['relic_awards'] = awards
    if seen:
        view['relic_observed_stacks'] = seen
    return view


def remember_view(state, view):
    if view.get('scene') == 'map':
        from .screen_relic_preview import _values
        levels = _values(view.get('map') or {})
        count = view.get('relic_count')
        if type(count) is int and count >= 0:
            if state.get('relic_stacks_count', count) != count:
                state.pop('relic_stacks', None)
            state['relic_stacks_count'] = count
    else:
        levels = view.get('relic_observed_stacks') or {}
    if levels:
        state['relic_stacks'] = {**state.get('relic_stacks', {}), **levels}


def record_acquisition(state, award):
    """The caller has verified the awarded relic or the final shelf balance."""
    if type(state.get('relic_stacks_count')) is int:
        state['relic_stacks_count'] += 1
    if not award:
        # An older receipt has the identity but no imprint information.
        state.pop('relic_stacks', None)
        return
    mark = award['mark']
    state['relic_stacks'] = {**state.get('relic_stacks', {}),
                             mark: min(30, award['current'] + award['bonus'])}
    if award.get('focus') in MARKS:
        state['relic_focus'] = award['focus']
