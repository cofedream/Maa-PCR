"""A guild-menu read can retire only the original attempt to open the difficulty selector."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_account, screen_guild_entry
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_guild_resume import reconcile_reopened_difficulty
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, OPERATION, RUN, UID, Replay, guild_frame


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.runtime/clan-nov28/lab-screen-run/open-difficulty-r4'
HOME_SHA = '11a878321d90d35d590244dc6ad0eecfec81f89e7a37d2e15b498e53fcad3cde'
BEFORE_SHA = '7bcc135fb0f9e94a4faae30843d5f905f2e32e3f6627bfd835d94e1b9a7d6017'
OPEN = dict(type='open_difficulty', guild_id=5, difficulty=3)


def checkpoint():
    before = guild_frame([1, 2, 3], {'1': [158, 545, 66, 36], '2': [518, 545, 66, 36],
                                      '3': [878, 545, 66, 36]}, BEFORE_SHA)
    home = dict(scene='labyrinth_home', handler='entry', tickets=43, ticket_count=43,
                run_active=False, frame=HOME_SHA)
    state = dict(run_id=RUN, guild_id=5, target_guild_id=5, difficulty=3, actual_difficulty=2,
                 completed={'5': 0}, entry_tickets=43, last_action={'type': 'open_departure'},
                 last_before=home, last_after=before)
    return deepcopy(dict(version=1, revision=4, run_id=RUN, binding=BINDING, state=state,
                         settings=Settings((Goal(5, 1, 'attempts'),), difficulty=3).payload(),
                         completed={'5': 0}, pending=dict(id=OPERATION, action=OPEN, before=before), finished=False))


def guild(read_id):
    words = [('黎明界迷宫', [80, 21, 140, 28]), ('请选择要同行的公会。', [515, 105, 252, 31]),
             ('难度变更', [1089, 76, 72, 23])]
    for x, name in zip((158, 518, 878), ('美食殿堂', '破晓之星', '咲恋救济院')):
        words.extend([(name, [x - 23, 452, 112, 33]), ('选择', [x, 545, 66, 36])])
    return dict(screen_guild_entry.classify(words, None, badge=2), scene='guild', handler='entry',
                frame='a' * 64, guild_read_id=read_id)


class DifficultyReplay(Replay):
    def __init__(self, monkeypatch, pages, **kwargs):
        super().__init__(monkeypatch, pages[0], **kwargs)
        self.pages = pages
        self.guild_reads = 0
        self.plans = []
        self.settings = Settings.parse(checkpoint()['settings'])

    def observe(self):
        if self.page != 'guild':
            return super().observe()
        index = min(self.guild_reads, len(self.pages) - 1)
        self.guild_reads += 1
        return deepcopy(self.pages[index])

    def reconcile(self, action, before, after):
        return screen_guild_entry.reconcile(action, before, after)

    def choose_action(self, seen, progress, decision):
        self.plans.append(screen_guild_entry.choose(self, seen, progress, decision))
        raise BatchStopped('inspected_difficulty_plan')

    def dispatch(self, action, seen):
        pytest.fail(f'unexpected action during readback: {action}')


def resume(path, row, game):
    path.write_text(json.dumps(row), encoding='utf-8')
    account = screen_account.read_account_id(game)
    store = ScreenRunStore(path.parent, dict(BINDING, account_id=account), row['settings'])
    recovery = screen_account.restore_after_identity(game, store.state, store.pending)
    if recovery is not None:
        reconcile_reopened_difficulty(store, recovery)
    return store


def verify_reopened(path, row, game):
    store = resume(path, row, game)
    assert store.revision == row['revision'] + 1 and store.pending is None and store.completed == {'5': 0}
    assert game.profile_reads == 1 and game.guild_reads == 2
    assert game.inputs == ['open_labyrinth', 'open_departure']
    assert store.state['actual_difficulty'] == 2 and store.state['difficulty'] == 3
    persisted = json.loads(path.read_text(encoding='utf-8'))
    original = row['pending']
    assert persisted['difficulty_menu_receipts'][original['id']] == dict(
        original=original, home=game.home, first=game.pages[0], second=game.pages[1], resolution='menu_reopened')
    game.set_progress(store.state)
    action = screen_guild_entry.choose(game, game.pages[1], game.progress, None)
    assert action == OPEN
    assert store.begin(action, game.pages[1]) != original['id']
    x, y, width, height = screen_guild_entry._action_box(action, game.pages[1])
    assert (x + width // 2, y + height // 2) == (1125, 54)
    assert original['before']['controls']['open_difficulty'] == [1089, 76, 72, 23]


def test_unchanged_guild_on_two_independent_reads_renews_only_the_menu_intent(tmp_path, monkeypatch):
    verify_reopened(tmp_path / 'current.json', checkpoint(), DifficultyReplay(monkeypatch, [guild(51), guild(52)]))


def test_actual_difficulty_dialog_settles_the_first_open_without_a_second_click(tmp_path, monkeypatch):
    row = checkpoint()
    dialog = dict(scene='difficulty', handler='entry', levels=[1, 2, 3], selected_level=2,
                  controls={'3': [374, 303, 8, 8], 'cancel': [423, 620, 65, 33]}, frame='b' * 64,
                  guild_read_id=41)
    game = DifficultyReplay(monkeypatch, [dialog])
    store = resume(tmp_path / 'current.json', row, game)
    assert store.pending == row['pending']
    with pytest.raises(BatchStopped, match='inspected_difficulty_plan'):
        run_screen_batch(game, None, store, game.settings, account_id=UID, checkpoint=lambda: None)
    assert store.pending is None and store.state['last_action'] == OPEN
    assert game.plans == [dict(type='pick_difficulty', guild_id=5, difficulty=3)]
    assert game.inputs == ['open_labyrinth', 'open_departure']
    assert 'difficulty_menu_receipts' not in json.loads(store.path.read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', ['wrong_account', 'wrong_device', 'spent_ticket', 'active',
                                  'same_read', 'missing_read', 'difficulty_changed', 'different_guilds',
                                  'other_goal', 'paid_run', 'select_guild', 'confirm_departure'])
def test_inconsistent_or_economic_state_cannot_retire_the_menu_intent(tmp_path, monkeypatch, case):
    row = checkpoint()
    first, second = guild(51), guild(52)
    if case == 'wrong_device':
        row['binding']['device'] = 'other-device'
    elif case == 'same_read':
        second['guild_read_id'] = first['guild_read_id']
    elif case == 'missing_read':
        del second['guild_read_id']
    elif case == 'difficulty_changed':
        second['difficulty'] = 3
    elif case == 'different_guilds':
        second['visible_guild_ids'] = [4, 5, 6]
    elif case == 'other_goal':
        row['pending']['action']['guild_id'] = 4
    elif case == 'paid_run':
        row['state']['departure_receipt'] = dict(guild_id=5, entry_tickets=43, home_tickets=42)
    elif case in ('select_guild', 'confirm_departure'):
        row['pending']['action']['type'] = case
    game = DifficultyReplay(monkeypatch, [first, second], uid=UID + 1 if case == 'wrong_account' else UID,
                            tickets=42 if case == 'spent_ticket' else 43, active=case == 'active')
    path = tmp_path / 'current.json'
    with pytest.raises(BatchStopped):
        store = resume(path, row, game)
        # Other, valid recovery routes can leave an idle account on its home
        # screen. Their pending inputs still cannot use this menu receipt.
        assert case == 'select_guild' and store.pending == row['pending']
        reconcile_reopened_difficulty(store, dict(difficulty_home=game.home, first_guild=first, second_guild=second))
    assert json.loads(path.read_text(encoding='utf-8')) == row
    assert not set(game.inputs).difference({'open_labyrinth', 'open_departure'})


@pytest.mark.private_replay
def test_original_r4_journal_with_unchanged_ticket_count(tmp_path, monkeypatch):
    if not (EVIDENCE / 'sources.json').is_file():
        pytest.skip('November 28 private guild difficulty R4 journal unavailable')
    source = json.loads((EVIDENCE / 'sources.json').read_text(encoding='utf-8'))
    data = (EVIDENCE / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 4 and row['pending']['before']['frame'] == BEFORE_SHA
    assert source['same_run']['input']['sent_xy'] == [1139, 97]
    assert source['frames']['before']['raw_sha256'] == source['frames']['stopped']['raw_sha256'] == BEFORE_SHA
    for frame in ('home', 'before', 'stopped', 'earlier_guild', 'earlier_modal'):
        image = source['frames'][frame]
        assert any(sha256(path.read_bytes()).hexdigest() == image['png_sha256'] for path in ROOT.glob(image['file']))
    assert source['earlier_independent']['actions'][0]['normalized_xy'] == [1126.67, 52]
    game = DifficultyReplay(monkeypatch, [guild(61), guild(62)])
    game.home = row['state']['last_before']
    verify_reopened(tmp_path / 'current.json', row, game)
