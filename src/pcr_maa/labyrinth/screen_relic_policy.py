"""Carry observed mark levels and the player's relic focus through one screen-only run."""
from .roles import strategy_value
from .strategies import MARKS, Relic, choose_relic


def policy(strategy, progress):
    return dict(
        area=progress.get('region'), locked_focus=progress.get('relic_focus'),
        priority=strategy_value(strategy, 'relic_mark_priority', ()),
        baseline_last_area=strategy_value(strategy, 'baseline_last_area', 3),
        baseline_target=strategy_value(strategy, 'baseline_target', 4),
        debuff_pivot_minimum=strategy_value(strategy, 'debuff_pivot_minimum', 12),
        debuff_pivot_tolerance=strategy_value(strategy, 'debuff_pivot_tolerance', 2),
    )


def bind_offers(view, offers, counts, options, *, observed=None):
    """Keep the pre-purchase levels and the strategy's focus for the actual reward receipt."""
    seen = dict(observed or {})
    awards = {}
    for slot, mark, current, bonus, eligible in offers:
        if mark not in MARKS or type(current) is not int or not 0 <= current <= 30:
            continue
        seen[mark] = current
        if eligible:
            awards[str(slot)] = dict(mark=mark, current=current, bonus=bonus)
    levels = {**counts, **seen}
    if awards and set(levels) == set(MARKS):
        candidates = [Relic(slot, row['mark'], row['bonus']) for slot, row in awards.items()]
        choice = choose_relic(levels, candidates, **options)
        if choice and choice.phase != 'baseline':
            for row in awards.values():
                if (row['mark'], row['bonus']) == (choice.choice.mark, choice.choice.bonus):
                    row['focus'] = choice.focus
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
