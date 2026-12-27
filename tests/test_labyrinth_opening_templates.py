"""Both opening modes must preserve saved trios and resolve the same visible candidates."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import opening, roles, screen_opening_invite, strategies
from pcr_maa.labyrinth.config import Strategy


ROOT = Path(__file__).resolve().parents[1]
GUILDS = json.loads((ROOT / 'gui/MFAAvalonia/MFAAvalonia/Pcr/labyrinth-guilds.json')
                    .read_text(encoding='utf-8'))['guilds']
ROSTERS = {g['id']: [u for person in g['persons'] for u in person['units']] for g in GUILDS}
OLD_GUILD_8 = [['1038'], ['1026'], ['1128']]


def _settings(guild, saved):
    strategy = Strategy.parse({'opening_rosters': saved, 'guild_units': {str(guild): ROSTERS[guild]}})
    assert strategy.payload()['opening_rosters'] == saved
    return NS(strategy=Strategy.parse(strategy.payload()))


def _screen_picks(settings, guild, visible):
    selected = []
    for _ in range(4):
        before = dict(scene='opening', guild_id=guild, opening_step='select',
                      opening_selected=selected, visible_roles=visible)
        action = screen_opening_invite.choose(NS(settings=settings), before,
                                              dict(opening_active=True, guild_id=guild), None)
        if action is None or action['type'] == 'opening_invite':
            return selected, action
        assert action['type'] == 'opening_select'
        selected.append(action['role'])
    pytest.fail('opening never reached a three-person invitation')


def _protocol_picks(monkeypatch, settings, guild, visible):
    # Exercise the production slot loop and CharacterNavigation.seek, stopping
    # at the invitation boundary. No controller, native job or ledger is opened.
    roster = tuple(ROSTERS[guild])
    profiles = {uid: NS(data={}) for uid in (*roster, '1801')}
    monkeypatch.setattr(roles, 'configured_optimizer', lambda strategy: NS(profiles=profiles))
    selected = []

    def read(*args, expected_roster, **kwargs):
        assert expected_roster == roster
        return dict(count=len(selected), selected=selected.copy(),
                    cards=[dict(character_id=uid, selected=uid in selected, trusted=True)
                           for uid in visible]), {}

    def wait_for(batch, page, accept, **kwargs):
        result = read(expected_roster=kwargs['expected_roster'])
        assert accept(result[0])
        return result

    class InvitationReached(Exception):
        pass

    def run(name, params, *, input):
        assert input and tuple(params['expected_roster']) == roster
        assert params['expected_selected'] == sorted(selected)
        if name == 'InviteOnce':
            assert len(selected) == len(set(selected)) == 3
            raise InvitationReached
        assert name == 'ToggleOnce' and params['role_id'] in visible
        selected.append(params['role_id'])
        return None, {}

    characters = NS(read=read, wait_for=wait_for, run=run)
    batch = NS(settings=settings, checkpoint=lambda: None, observation=lambda value, **kw: value,
               transaction=lambda operation, fields, send: send('offline'))
    tasker = NS(resource=NS(override_pipeline=lambda nodes: True))
    picker = opening.MaaOpening(tasker, lambda **kw: kw, characters=characters)
    monkeypatch.setattr(picker, '_run', lambda name: {})
    with pytest.raises(InvitationReached):
        picker.invite(batch, 1, guild_id=guild, slots=settings.strategy.opening_rosters.get(str(guild)))
    return selected


@pytest.mark.parametrize('guild,saved,missing,expected', [
    (2, {}, (), ['1089', '1088', '1003']),
    (2, {}, ('1088',), ['1089', '1002', '1003']),
    (2, {}, ('1088', '1003'), ['1089', '1002', '1225']),
    (2, {'2': [['1089'], ['1002', '1088'], ['1225']]}, (), ['1089', '1002', '1225']),
    (8, {}, (), ['1033', '1026', '1038']),
    (8, {'8': OLD_GUILD_8}, (), ['1038', '1026', '1128']),
    (8, {'2': [['1089'], ['1088'], ['1003']]}, (), ['1033', '1026', '1038']),
])
def test_both_modes_keep_slot_order_and_respect_saved_choices(monkeypatch, guild, saved, missing, expected):
    settings = _settings(guild, saved)
    visible = [uid for uid in ROSTERS[guild] if uid not in missing]
    assert _protocol_picks(monkeypatch, settings, guild, visible) == expected
    picks, action = _screen_picks(settings, guild, visible)
    assert picks == expected and action['type'] == 'opening_invite'
    if str(guild) not in saved:
        assert strategies.opening_roster(guild, visible) == tuple(expected)


def test_old_custom_single_healer_does_not_inherit_a_default_fallback():
    settings = _settings(2, {'2': [['1089'], ['1088'], ['1003']]})
    picks, action = _screen_picks(settings, 2, ['1089', '1002', '1003'])
    assert action is None and picks == ['1089', '1003']


def test_no_unrelated_substitute_or_second_healer():
    assert strategies.opening_roster(2, ['1089', '1226', '1003']) is None
    assert strategies.next_opening_role(2, ['1088', '1002', '1003'], ['1089', '1002']) == '1003'
    assert strategies.opening_roster(8, ['1038', '1026', '1128']) is None


@pytest.mark.parametrize('guild', range(1, 11))
def test_default_trio_selectable_from_gui_list_for_every_departure(guild):
    trio = strategies.opening_roster(guild, ROSTERS[guild])
    assert trio and len(set(trio)) == 3
    port = NS(settings=_settings(guild, {}))
    assert screen_opening_invite._slots(port, guild) == opening.UPSTREAM_OPENING_SLOTS[guild]


@pytest.mark.parametrize('variant', ['11', '31', '61'])
def test_park_distinguishes_the_two_mahiru_forms(monkeypatch, character_pack, variant):
    from pcr_maa.labyrinth import character_recognition as recognition
    from test_labyrinth_roster_assignment import BOXES, _frame_with_icons

    frame = _frame_with_icons((('1128', '31'), ('1038', '31'), ('1033', variant)))
    # The same Wind badge cannot distinguish the two forms. Use the actual
    # icon pack, put the old pick first and exercise roster-scoped matching.
    for x, y, width, height in BOXES:
        frame[y + int(height * .76):y + height, x + int(width * .78):x + width] = (0, 255, 95)
    monkeypatch.setattr(recognition, 'detect_grid', lambda *args, **kw: BOXES)
    view = recognition.CharacterRecognizer().recognize(
        frame, 'opening', expected_roster=ROSTERS[8], observed_count=0)
    visible = [c['character_id'] for c in sorted(view['cards'], key=lambda c: c['box'][0])
               if c['trusted'] and c['attribute'] == 'WIND']
    assert visible == ['1128', '1038', '1033']
    assert strategies.next_opening_role(8, visible, ()) == '1033'
