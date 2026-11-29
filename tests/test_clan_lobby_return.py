import pytest

from pcr_maa.clan_battle_daily_native import NativeClanDailyAdapter


@pytest.fixture
def lobby_entry():
    adapter = object.__new__(NativeClanDailyAdapter)
    adapter.calibration = {'daily': {'execution': {'pages': {}}}}
    adapter.plan = {'account_id': 'test-account'}
    actions = []
    pages = ['CBPage_lobby']

    def wait(names, *, seconds):
        assert seconds == 10
        page = pages.pop(0)
        if page not in names:
            raise RuntimeError('guide_trial_page_timeout')
        return page

    def run(node, *, click):
        assert click
        actions.append(node)

    adapter.wait = wait
    adapter.run = run
    adapter.account_binding_valid = lambda plan: False
    adapter._verify_account = lambda plan: actions.append(('verify', plan['account_id']))
    return adapter, pages, actions


@pytest.mark.parametrize('via_home', [True, False])
def test_lobby_origin_routes_through_account_verification_and_back_to_clan(lobby_entry, via_home):
    adapter, pages, actions = lobby_entry
    if via_home:
        pages.append('LabyClientGameHomeObserved')
    pages.extend(['CBPage_adventure', 'LabyClientMainMenuObserved', 'CBPage_adventure', 'CBPage_lobby'])
    adapter.enter_lobby()
    assert actions == [
        'CBAction_back_to_adventure', *(['LabyClientHomeToAdventure'] if via_home else []),
        'LabyClientOpenMainMenuOnce', ('verify', 'test-account'),
        'LabyClientMenuToAdventureOnce', 'CBAction_open_clan',
    ]
    assert not pages


@pytest.mark.parametrize('pages_after_back,expected_actions', [
    (['title_screen'], ['CBAction_back_to_adventure']),
    (['LabyClientGameHomeObserved', 'CBPage_lobby'], ['CBAction_back_to_adventure', 'LabyClientHomeToAdventure']),
])
def test_unknown_lobby_exit_or_unverified_adventure_stops_before_opening_menu(lobby_entry, pages_after_back, expected_actions):
    adapter, pages, actions = lobby_entry
    pages.extend(pages_after_back)
    with pytest.raises(RuntimeError, match='guide_trial_page_timeout'):
        adapter.enter_lobby()
    assert actions == expected_actions
