"""Estimate shop income from isolated wins, keeping normal and EX payouts separate.

A correct enemy prediction does not establish the eventual fight timer. Only
an isolated, confirmed win between two verified map balances is evidence.
Nothing here authorizes a move, a purchase, a retry or a new game.
"""
from dataclasses import dataclass

from .batch import GameRunSession
from .equipment_state import _receipt
from .route_planning import BOSS, EVENT, EX, NORMAL, SHOP, START
from .routes import Route
from .score_economy import battle_payout, project_score, usable_pace


def _usable(state):
    if type(state) is not dict:
        return False
    guild = state.get('guild_id')
    nodes = state.get('enhance_node_ids')
    revived = state.get('revived_blocks', ())
    return (type(guild) is int and 1 <= guild <= 10
            and type(nodes) in (list, tuple, set, frozenset)
            and all(type(i) is int and i in (11, 21, 31, 41) for i in nodes)
            and len(set(nodes)) == len(nodes)
            and type(revived) in (list, tuple, set, frozenset) and not revived
            and state.get('conflict', False) is False and state.get('pending_rewards', False) is False
            and state.get('gold_verified') is True and state.get('inventory_verified') is True
            and type(state.get('gold')) is int and 0 <= state['gold'] <= 9_999_999
            and type(state.get('units')) is int and 3 + (guild == 5) <= state['units'] <= 999
            and type(state.get('relics')) is int and 1 <= state['relics'] <= 999)


@dataclass(frozen=True)
class _Wallet:
    prefix: tuple
    frame: int
    gold: int
    units: int
    relics: int


def _earned(kind, delta, guild, enhancements):
    """Inference from isolated coins, not direct timer or team observation."""
    if delta <= 0:
        return
    bonuses = {NORMAL: (0,), EX: (300,), BOSS: (2300, 1400, 0)}
    matches = [(i, s) for i, fixed in enumerate(bonuses[kind], 1) for s in range(91)
               if battle_payout(s, guild, enhancements, fixed=fixed) == delta]
    if not matches:
        return
    # A first team at zero seconds and a second at ninety pay the same.
    team, seconds = matches[0] if len(matches) == 1 else (None, None)
    return dict(income=delta, inferred_seconds=seconds, inferred_team=team if kind == BOSS else None)


class NormalReturns:
    """Ephemeral. Create a new instance for every selected protocol map."""

    def __init__(self, batch):
        self.batch = batch
        self._session = self._enhancements = self._before = self._won = None
        self._count = self._total = self._ex_count = self._ex_total = self._offset = 0

    def _owner(self, route):
        batch = self.batch
        handle = getattr(batch, '_game_session', None)
        if (type(handle) is not GameRunSession or type(route) is not Route
                or handle.route is not route or route.source != 'protocol'
                or handle.run_id != batch.run_id or handle.binding != batch.binding
                or type(handle.difficulty) is not int or handle.difficulty != 5
                or batch.settings.difficulty != 5 or type(batch.last_frame) is not int
                or batch.last_frame < handle.accepted_frame):
            return None
        # Replanning replaces the session's route, but retains these facts.
        # Caller has already verified the live game owner at the map boundary.
        return (handle.run_id, handle.binding, route.enter_id, handle.guild_id, handle.creation_operation_id,
                handle.protocol_map_sha256, handle.accepted_frame, getattr(batch.stopped, 'paused_seconds', 0.))

    @staticmethod
    def _pace(count, total):
        # Two reference fights damp unusually quick first wins.
        return max(15, min(75, (total + 2 * 45) // (count + 2)))

    def shop_pace(self, route, offset):
        """Only the last observed prefix can inform this shop or event."""
        if (self._before is None or self._owner(route) != self._session
                or self._offset != offset or self._before.prefix != route.nodes[:offset]):
            return {}
        samples = ((NORMAL, self._count, self._total), (EX, self._ex_count, self._ex_total))
        return {kind: self._pace(n, total) for kind, n, total in samples if n >= 2}

    def record(self, route, node, result):
        """Called for every accepted battle result, including defeat and revival."""
        before, self._before = self._before, None
        self._won = None
        if before is None or self._owner(route) != self._session:
            return
        i = len(before.prefix)
        if (i >= len(route.nodes) or route.nodes[:i] != before.prefix or node is not route.nodes[i]
                or node.block_type not in (NORMAL, EX, BOSS) or node.area != before.prefix[-1].area
                or node.block_type == BOSS and node.area != 3
                or node.block_id not in before.prefix[-1].next_ids
                or not _receipt(self.batch, route, node, result) or result['frame'] <= before.frame
                or type(result.get('enter_id')) is not int or type(result.get('block_id')) is not int
                or result.get('battle_finished') is not True or result.get('outcome') != 'won'):
            return
        self._won = (before, node, result['frame'])

    def observe(self, route, offset, state):
        """Return only bounded pace inputs. A retry cannot reuse a pre-fight balance."""
        pending, self._won = self._won, None
        self._before = None
        owner = self._owner(route)
        if (owner is None or type(offset) is not int or not 0 < offset < len(route.nodes)
                or not _usable(state) or state['guild_id'] != self.batch._game_session.guild_id):
            return {}
        enhancements = frozenset(state['enhance_node_ids'])
        if self._session != owner or self._enhancements != enhancements:
            self._session, self._enhancements = owner, enhancements
            self._count = self._total = self._ex_count = self._ex_total = self._offset = 0
            pending = None
        if offset <= self._offset:
            return {}
        self._offset = offset
        current = _Wallet(route.nodes[:offset], self.batch.last_frame, state['gold'], state['units'], state['relics'])
        self._before = current
        if pending is not None:
            before, node, frame = pending
            kind = node.block_type
            tail = current.prefix[len(before.prefix):]
            crossed = len(tail) == 2 and tail[1].block_type == START and tail[1].area == node.area + 1
            if (current.frame >= frame and current.prefix[:len(before.prefix)] == before.prefix
                    and (len(tail) == 1 or crossed) and tail[0] is node
                    and current.units == before.units + (2 if kind == BOSS else 1)
                    and current.relics == before.relics + (kind != NORMAL)):
                earned = _earned(kind, current.gold - before.gold, state['guild_id'], enhancements)
                if earned:
                    stats = getattr(self.batch, 'statistics', None)
                    if stats:
                        stats.event('battle_income', block_id=node.block_id, **earned)
                    if kind == NORMAL:
                        self._count += 1
                        self._total += earned['inferred_seconds']
                    elif kind == EX:
                        self._ex_count += 1
                        self._ex_total += earned['inferred_seconds']
        hint = {}
        if self._count >= 2:
            hint.update(normal_samples=self._count, normal_remaining_seconds=self._pace(self._count, self._total))
        if self._ex_count >= 2:
            hint.update(ex_samples=self._ex_count, ex_remaining_seconds=self._pace(self._ex_count, self._ex_total))
        return hint


def preview(route, difficulty, offset, state):
    """Use on the incumbent and at most one proposed change, never every candidate."""
    if (type(difficulty) is not int or difficulty != 5 or type(route) is not Route or route.source != 'protocol'
            or type(offset) is not int or not 0 < offset < len(route.nodes) or not _usable(state)
            or state.get('buy_relics', True) is not True):
        return {}
    pending = set()
    for node in route.nodes[offset:]:
        if node.block_type == SHOP:
            break
        pending.add(node.block_type)
    else:
        return {}
    hint = {}
    for kind, name in ((NORMAL, 'normal'), (EX, 'ex')):
        # Unknown event income dominates the observed EX adjustment. Revisit
        # it after the event has settled, using the new absolute wallet.
        if kind not in pending or (kind == EX and EVENT in pending):
            continue
        count = state.get(name + '_samples')
        seconds = state.get(name + '_remaining_seconds')
        if (type(count) is int and 2 <= count <= sum(n.block_type == kind for n in route.nodes[:offset])
                and usable_pace(seconds)):
            hint[name + '_samples'] = count
            hint[name + '_remaining_seconds'] = seconds
    if not hint:
        return {}
    row = project_score(route, difficulty, offset, dict(state, smart_scenarios=False),
                        normal_preview=hint.get('normal_remaining_seconds'), ex_preview=hint.get('ex_remaining_seconds'))
    if 'pace_score' not in row:
        return {}
    return dict(hint, next_shop_block_id=row['next_shop_block_id'], next_shop_gold=row['next_shop_gold'],
                pace_shop_gold=row['pace_shop_gold'], pace_score=row['pace_score'])
