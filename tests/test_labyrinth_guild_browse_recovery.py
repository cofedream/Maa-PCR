"""Recover a pending guild-carousel swipe using an editable profile and an idle home."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import profile, screen_account, screen_entry, screen_guild_entry
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


UID = 791001  # Synthetic. The player's profile image was not retained.
BINDING = dict(server='cn-bilibili', device='replay-display', account_id=UID)
ACTION = dict(type='browse_guild', direction='previous', guild_id=3, difficulty=2)
RUN = '1' * 32
OPERATION = '2' * 32
BEFORE_FRAME = '5672739961b982383fcaa786b3da5ab93112fa371742bb4bfac7bf18fa468dd7'
DEFAULT_FRAME = '2100f1eaa87e308ae74f2c88ef14c8c1fa4a605d2c0b99580b207e8270f50aac'
HOME_FRAME = 'ce4f59d3d4eabf4c431ac3100a5b041569e1366ea14c4df7e204470a5df1beb5'
EVIDENCE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-screen-run/browse-guild-r8'


def guild_frame(ids, controls, frame):
    return dict(scene='guild', handler='entry', difficulty=2, frame=frame,
                visible_guild_ids=ids, controls={**controls, 'open_difficulty': [1089, 76, 72, 23]})


BEFORE = guild_frame([5, 6, 7], {'5': [369, 545, 65, 36], '6': [729, 545, 65, 36],
                                  '7': [1089, 545, 65, 36]}, BEFORE_FRAME)
DEFAULT = guild_frame([7, 8, 9], {'7': [337, 546, 64, 35], '8': [696, 545, 65, 36],
                                   '9': [1057, 546, 65, 35]}, DEFAULT_FRAME)


def checkpoint():
    state = dict(run_id=RUN, guild_id=3, target_guild_id=3, difficulty=2, actual_difficulty=2,
                 completed={'3': 0}, entry_tickets=43, last_action=ACTION, last_before=DEFAULT, last_after=BEFORE)
    return deepcopy(dict(version=1, revision=8, run_id=RUN, binding=BINDING,
                         settings=Settings((Goal(3, 1, 'attempts'),), difficulty=2).payload(),
                         state=state, completed={'3': 0}, pending=dict(id=OPERATION, action=ACTION, before=BEFORE),
                         finished=False))


def profile_readback(uid):
    words = ['简介', '生成简介', '变更角色', '玩家 ID', str(uid), 'ID 复制']
    rows = []
    for (name, (box, _)), text in zip(profile._LABELS.items(), words, strict=True):
        word = dict(box=box, text=text, score=.98)
        rows.append(dict(name=name, algorithm='OCR', box=box,
                         detail=dict(all=[word], filtered=[word], best=word)))
    root = dict(name=profile.PROFILE_NODE, completed=True, recognition=rows,
                action=dict(name=profile.PROFILE_NODE, success=True, raw={}))
    return dict(native_ok=True, tasker_inited=True, task_id=1, nodes=[root])


class Replay:
    def __init__(self, monkeypatch, guild, *, uid=UID, tickets=43, active=False):
        self.tasker = SimpleNamespace(stopping=False)
        self.progress = {}
        self.stop = lambda: False
        self.settings = SimpleNamespace(difficulty=2)
        self.page = 'client_home'
        self.guild = guild
        self.uid = uid
        self.home = dict(scene='labyrinth_home', handler='entry', frame=HOME_FRAME,
                         run_active=active, ticket_count=tickets, tickets=tickets)
        self.inputs = []
        self.profile_reads = 0
        monkeypatch.setattr(screen_account, '_install', lambda _: None)
        monkeypatch.setattr(screen_account, '_page', lambda _: self.page)
        monkeypatch.setattr(screen_account, '_click', self.profile_click)
        monkeypatch.setattr(screen_account, '_wait', lambda *_: None)
        monkeypatch.setattr(screen_account, 'observe_profile', self.profile)
        monkeypatch.setattr(screen_entry, 'dispatch', self.navigation)

    def profile(self, tasker, *, stopped):
        assert self.page == 'profile' and tasker is self.tasker and not stopped()
        self.profile_reads += 1
        return profile_readback(self.uid)

    def profile_click(self, port, node):
        source, destination = {
            'LabyClientHomeToAdventure': ('client_home', 'adventure'),
            'LabyClientOpenMainMenuOnce': ('adventure', 'menu'),
            'LabyClientOpenProfileOnce': ('menu', 'profile'),
            'LabyClientProfileBackOnce': ('profile', 'menu'),
            'LabyClientMenuToAdventureOnce': ('menu', 'adventure'),
        }[node]
        assert self.page == source
        self.page = destination

    def navigation(self, port, action, before):
        kind = action['type']
        self.inputs.append(kind)
        if kind == 'open_labyrinth':
            assert self.page == before['scene'] == 'adventure'
            self.page = 'labyrinth_home'
        elif kind == 'open_departure':
            assert self.page == 'labyrinth_home' and before['run_active'] is False and before['tickets'] == 43
            self.page = 'guild'
        else:
            pytest.fail(f'unexpected game input during recovery: {kind}')

    def observe(self):
        if self.page == 'adventure':
            return dict(scene=self.page, handler='entry', frame='a' * 64)
        return deepcopy(self.home if self.page == 'labyrinth_home' else self.guild)

    def set_progress(self, state):
        self.progress = state


def resume(directory, row, game):
    from pcr_maa.labyrinth.screen_guild_resume import reconcile_reopened_guild
    path = directory / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    account = screen_account.read_account_id(game)
    store = ScreenRunStore(directory, dict(BINDING, account_id=account), row['settings'])
    recovered = screen_account.restore_after_identity(game, store.state, store.pending)
    if recovered is not None:
        reconcile_reopened_guild(store, recovered)
    return store, recovered


def after_swipe():
    # Recorded native OCR, including the alternative character used in the CN label.
    from test_labyrinth_screen_guild_entry import SCROLLED_WORDS
    observed = screen_guild_entry.classify(SCROLLED_WORDS, None, badge=2)
    return dict(observed, handler='entry',
                frame='3802e3764329a5c114696ba8e93337ca0fabd487aec6338f50a0ea55d0c58257')


@pytest.mark.parametrize('reset', [False, True])
def test_reopens_menu_after_same_account_and_same_ticket_count(tmp_path, monkeypatch, reset):
    view = DEFAULT if reset else after_swipe()
    game = Replay(monkeypatch, view)
    row = checkpoint()
    store, recovered = resume(tmp_path, row, game)
    assert game.profile_reads == 1 and game.inputs == ['open_labyrinth', 'open_departure']
    assert recovered['home']['ticket_count'] == 43 and recovered['guild'] == view
    assert store.revision == 9 and store.pending is None and store.completed == {'3': 0}
    recorded = json.loads(store.path.read_text(encoding='utf-8'))
    assert recorded['guild_browse_receipts'][OPERATION] == dict(
        original=row['pending'], home=game.home, list=view, resolution='menu_reopened' if reset else 'observed_progress')
    assert store.state == dict(row['state'], last_action={'type': 'open_departure'}, last_before=game.home,
                               last_after=view)
    game.set_progress(store.state)
    next_action = screen_guild_entry.choose(game, view, game.progress, None)
    assert next_action['type'] == ('browse_guild' if reset else 'select_guild')
    assert next_action['guild_id'] == 3
    if reset:
        assert next_action['direction'] == 'previous'
        new_id = store.begin(next_action, view)
        assert new_id != row['pending']['id'] and store.pending['before'] == view


def test_other_profile_cannot_open_or_consume_the_saved_intent(tmp_path, monkeypatch):
    row = checkpoint()
    game = Replay(monkeypatch, DEFAULT, uid=UID + 1)
    with pytest.raises(BatchStopped, match='screen_checkpoint_binding_changed'):
        resume(tmp_path, row, game)
    assert game.profile_reads == 1 and not game.inputs
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row


@pytest.mark.parametrize(('tickets', 'active'), [(42, False), (44, False), (43, True), (43, None)])
def test_ticket_or_run_state_change_preserves_revision_eight(tmp_path, monkeypatch, tickets, active):
    row = checkpoint()
    game = Replay(monkeypatch, DEFAULT, tickets=tickets, active=active)
    with pytest.raises(BatchStopped):
        resume(tmp_path, row, game)
    assert game.inputs == ['open_labyrinth']
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row


@pytest.mark.parametrize('paid', ['select_guild', 'confirm_departure'])
def test_paid_actions_are_never_retired_as_menu_navigation(tmp_path, monkeypatch, paid):
    from pcr_maa.labyrinth.screen_guild_resume import reconcile_reopened_guild
    row = checkpoint()
    row['pending']['action'] = dict(type=paid, guild_id=3, difficulty=2)
    game = Replay(monkeypatch, DEFAULT)
    if paid == 'confirm_departure':
        with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
            resume(tmp_path, row, game)
        store = ScreenRunStore(tmp_path, BINDING, row['settings'])
    else:
        store, recovered = resume(tmp_path, row, game)
        assert recovered is None
    assert game.inputs == ['open_labyrinth']
    with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
        reconcile_reopened_guild(store, dict(home=game.home, guild=DEFAULT))
    assert store.pending == row['pending'] and store.revision == 8


def test_reopened_menu_with_different_difficulty_preserves_pending_operation(tmp_path, monkeypatch):
    row = checkpoint()
    game = Replay(monkeypatch, dict(DEFAULT, difficulty=3))
    with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
        resume(tmp_path, row, game)
    assert game.inputs == ['open_labyrinth', 'open_departure']
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row


@pytest.mark.private_replay
def test_pinned_revision_eight_checkpoint_and_original_screenshot_hashes(tmp_path, monkeypatch):
    source = EVIDENCE / 'sources.json'
    if not source.is_file():
        pytest.skip('November 28 private checkpoint and source screenshots unavailable')
    provenance = json.loads(source.read_text(encoding='utf-8'))
    path = EVIDENCE / 'redacted-checkpoint.json'
    assert sha256(path.read_bytes()).hexdigest() == provenance['redacted_checkpoint_sha256']
    assert provenance['source_checkpoint_sha256'] == 'a6e55b96a17f65fc0cd3fea7b2bdc5fcaceb0ed9a75932fcf887ac943c2b33d2'
    for image in provenance['frames'].values():
        image_path = Path(__file__).resolve().parents[1] / image['file']
        assert sha256(image_path.read_bytes()).hexdigest() == image['png_sha256']
    row = json.loads(path.read_text(encoding='utf-8'))
    assert row['revision'] == 8 and row['pending']['before'] == BEFORE
    game = Replay(monkeypatch, after_swipe())
    store, recovered = resume(tmp_path, row, game)
    assert store.revision == 9 and store.pending is None
    assert recovered['guild']['visible_guild_ids'] == [2, 3, 4, 5]
    assert game.inputs == ['open_labyrinth', 'open_departure']
