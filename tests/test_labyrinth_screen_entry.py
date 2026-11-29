"""Early navigation must not spend a ticket on an ambiguous or exhausted card."""
import pytest

from pcr_maa.labyrinth import screen_entry as entry


@pytest.mark.parametrize('text,expected', [
    ('43/99', 43), ('0／99', 0), ('100/99', None), ('43', None),
    ('43/99枚', None), ('0/0', None), (None, None),
])
def test_ticket_count_requires_the_whole_current_and_capacity(text, expected):
    assert entry._ticket_amount(text) == expected


@pytest.mark.parametrize('progress', [
    {'actual_guild_id': 1}, {'actual_guild_id': 1, 'clear_seen': True},
    {'actual_guild_id': 1, 'final_boss_victory': True},
])
def test_idle_home_with_an_unsettled_guild_never_starts_a_new_game(progress):
    home = dict(scene='labyrinth_home', run_active=False, tickets=42)
    assert entry.choose(None, home, progress, None) is None


@pytest.mark.parametrize('scene,handler,expected', [
    ('joined', 'encounters', True), ('final_clear', 'settlement', True),
    ('character_animation', 'encounters', True), ('unknown', 'encounters', False),
    ('labyrinth_home', 'entry', False), ('joined', None, False),
])
def test_continue_accepts_a_verified_restored_encounter(scene, handler, expected):
    before = dict(scene='labyrinth_home', run_active=True)
    assert entry.reconcile(dict(type='continue_labyrinth'), before, dict(scene=scene, handler=handler)) is expected


def test_active_run_can_resume_with_zero_tickets():
    before = dict(scene='labyrinth_home', run_active=True, tickets=0)
    assert entry.choose(None, before, {}, None)['type'] == 'continue_labyrinth'
    assert entry.reconcile(dict(type='continue_labyrinth'), before, dict(scene='map'))


@pytest.mark.parametrize('active,tickets', [(False, 0), (False, None), (False, True), (None, 43)])
def test_unknown_or_unfunded_card_is_preserved(active, tickets):
    assert entry.choose(None, dict(scene='labyrinth_home', run_active=active, tickets=tickets), {}, None) is None


def test_final_clear_is_reconciled_before_starting_next_game():
    home = dict(scene='labyrinth_home', run_active=False, tickets=43)
    assert entry.choose(None, home, {'clear_seen': True, 'final_boss_victory': True}, None) is None
    assert entry.choose(None, home, {}, None) == {'type':'open_departure'}
    assert not entry.reconcile(dict(type='open_departure'), home, home)
    assert entry.reconcile(dict(type='open_departure'), home, dict(scene='guild'))
