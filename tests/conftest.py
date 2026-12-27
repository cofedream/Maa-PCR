import pytest
from pathlib import Path
from uuid import uuid4
import os


def output_root():
    project = Path(__file__).resolve().parents[1]
    recovery = os.environ.get('PCR_RECOVERY_TEST_OUTPUT')
    if recovery:
        root = Path(recovery).resolve()
        assert root.is_relative_to(project / '.runtime/unsettled-recovery-20260929')
        return root
    dungeon = os.environ.get('PCR_DUNGEON_TEST_OUTPUT')
    if dungeon:
        root = Path(dungeon).resolve()
        assert root.is_relative_to(project / '.runtime/dungeon-result-fix-20260929')
        return root
    normal = os.environ.get('PCR_NORMAL_TEST_OUTPUT')
    if normal:
        root = Path(normal).resolve()
        assert root.is_relative_to(project / '.runtime/normal-integration-20260928')
        return root
    selected = os.environ.get('PCR_HISTORY_TEST_OUTPUT')
    if selected:
        root = Path(selected).resolve()
        assert root.is_relative_to(project / '.runtime/schedule-final-sprint-20260928/history')
        return root
    return project / '.runtime/confirmation-timing-work'


def pytest_configure(config):
    # Never reuse/clean a directory created by another process or identity.
    import pcr_maa.native as native
    session = output_root() / ("pytest-" + uuid4().hex)
    session.mkdir(parents=True)
    import tempfile
    temporary = session / 'stdlib-temp'
    temporary.mkdir()
    tempfile.tempdir = str(temporary)
    if config.option.basetemp is None:
        config.option.basetemp = str(session / "tmp")
    native.RUNTIME = session


@pytest.fixture(autouse=True)
def forbid_real_adb(monkeypatch):
    import maa.controller
    from maa.toolkit import Toolkit

    def forbidden(*args, **kwargs):
        raise AssertionError("Tests must never construct real AdbController")

    monkeypatch.setattr(maa.controller, "AdbController", forbidden)
    monkeypatch.setattr(Toolkit, 'find_adb_devices', forbidden)


@pytest.fixture(autouse=True)
def confine_test_logs(monkeypatch):
    """CLI regression tests may select their own product log location."""
    import pcr_maa.native as native
    original = native.setup
    root = output_root()
    def setup():
        if not native.RUNTIME.is_relative_to(root):
            native.RUNTIME = root / ('test-cli-' + uuid4().hex)
        original()
    monkeypatch.setattr(native, 'setup', setup)


@pytest.fixture(scope='session')
def character_pack():
    """Initialize the runtime character pack once for marked tests."""
    from pcr_maa.character import dataset

    pack = dataset.pack_dir()
    if dataset.pack_ready(pack):
        return pack
    try:
        dataset.initialize_pack_sync()
    except Exception as error:
        pytest.fail(f'character data initialization failed: {error}', pytrace=False)
    if not dataset.pack_ready(pack):
        pytest.fail('character data initialization left no verified pack', pytrace=False)
    return pack


# Public tests that consume assets from the downloaded runtime character pack.
# Modules outside this set stay offline; new role-data consumers should either
# request the ``character_pack`` fixture directly or be added here.
CHARACTER_PACK_TEST_MODULES = frozenset({
    'test_axis_runner',
    'test_character_catalog',
    'test_clan_battle_daily_native',
    'test_clan_battle_native',
    'test_clan_opening',
    'test_clan_opening_fast_path',
    'test_clan_pause_retry',
    'test_clan_pipeline_capability',
    'test_clan_regular_empty_inventory',
    'test_guide_completed_return',
    'test_guide_control_check',
    'test_guide_hud_frames',
    'test_guide_identity',
    'test_guide_opening',
    'test_guide_progress_reconcile',
    'test_guide_second_stage',
    'test_guide_stage82',
    'test_guide_stage85',
    'test_guide_stage86',
    'test_guide_stage88',
    'test_guide_start_handoff',
    'test_guide_start_reconcile',
    'test_guide_third_stage',
    'test_guide_trial',
    'test_guide_trial_characters',
    'test_guide_trial_progress',
    'test_guide_trial_resume',
    'test_guide_victory_recovery',
    'test_labyrinth_avatar_final_performance',
    'test_labyrinth_card_crop_scales',
    'test_labyrinth_character_port',
    'test_labyrinth_confirmation_budgets',
    'test_labyrinth_control_anchor120',
    'test_labyrinth_free_role_replay',
    'test_labyrinth_guild_range',
    'test_labyrinth_joined_confirmation',
    'test_labyrinth_opening_clipped_cards',
    'test_labyrinth_opening_transition',
    'test_labyrinth_reward_name_bounds',
    'test_labyrinth_roles',
    'test_labyrinth_roster_assignment',
    'test_labyrinth_roster_hard_clamp',
    'test_labyrinth_round2_speed',
    'test_labyrinth_screen_link_choice',
    'test_labyrinth_screen_link_navigation',
    'test_labyrinth_screen_opening_invite',
    'test_labyrinth_vision_performance',
})


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(item.path).stem in CHARACTER_PACK_TEST_MODULES:
            item.add_marker(pytest.mark.requires_character_pack)


@pytest.fixture(autouse=True)
def ensure_character_pack_for_marked_test(request):
    if request.node.get_closest_marker('requires_character_pack'):
        request.getfixturevalue('character_pack')
