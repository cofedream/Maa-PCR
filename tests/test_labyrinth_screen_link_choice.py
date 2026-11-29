import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_link_choice as screen
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.replay import SavedImages
from test_labyrinth_links import FRAME, ROOT, FakeLinkTasker, obtained_receipt, receipt


@pytest.fixture
def scene_port(monkeypatch):
    port = SimpleNamespace(tasker=FakeLinkTasker(), settings=SimpleNamespace(strategy=None),
                           progress={}, suggest=lambda *_: None)
    frames = {'LabyLinkObserved': receipt(), 'LabyLinkObtainedObserved': obtained_receipt('水', 3)}
    sent = []

    def run(tasker, node, *, reset_hits=()):
        if reset_hits:
            assert reset_hits == (node,)
            sent.append(node)
            return dict(native_ok=True, nodes=[dict(name=node, completed=True, action=dict(success=True))])
        return frames[node]

    monkeypatch.setattr(native, 'run', run)
    return port, frames, sent


def test_three_real_card_slots_supply_the_decider_and_prove_item_before_close(scene_port):
    port, _, sent = scene_port
    offers = screen.observe(port, SimpleNamespace(kind='link_reward'))
    assert offers['choices'] == [
        dict(choice_num=i, ticket_id=t, count=3) for i, t in enumerate((31100000, 31200000, 31400000), 1)]
    requests = []

    def suggest(decision, kind, observed, current, progress):
        requests.append((kind, observed))
        return {'action': 'select', 'choice_num': 2}

    port.suggest = suggest
    select = screen.choose(port, offers, {}, None)
    assert select['element'] == '水'
    assert requests == [('ticket_choice', {'choices': offers['choices']})]
    screen.dispatch(port, select, offers)
    port.progress['pending'] = dict(action=select)
    result = screen.observe(port, SimpleNamespace(kind='item_reward'))
    assert screen.reconcile(select, offers, result)
    assert not set(result).intersection({'owned_unit_ids', 'added_unit_ids', 'owned_relic_ids', 'added_relic_ids'})
    port.progress = dict(last_action=select, last_after=result)
    assert screen.observe(port, SimpleNamespace(kind='item_reward')) == result
    close = screen.choose(port, result, port.progress, None)
    screen.dispatch(port, close, result)
    assert sent == ['LabyLinkSelectOnce', 'LabyLinkObtainedCloseOnce']
    assert not screen.reconcile(close, result, result)
    assert not screen.reconcile(close, result, {'scene': 'unknown'})
    assert not screen.reconcile(close, result, {'scene': 'map'})


def test_changed_offers_and_wrong_item_cannot_send_input(scene_port):
    port, frames, sent = scene_port
    offers = screen.observe(port, SimpleNamespace(kind='link_reward'))
    selected = screen.choose(port, offers, {}, None)
    assert selected['element'] == '火'
    frames['LabyLinkObserved'] = receipt(elements=('火', '暗', '风'))
    with pytest.raises(BatchStopped, match='link_offers_changed'):
        screen.dispatch(port, selected, offers)
    assert screen.observe(port, SimpleNamespace(kind='item_reward')) is None
    port.progress['pending'] = dict(action=selected)
    with pytest.raises(BatchStopped, match='link_result_mismatch'):
        screen.observe(port, SimpleNamespace(kind='item_reward'))
    assert not screen.reconcile(selected, offers, dict(scene='link_obtained', element='火', quantity=30,
                                                        ticket_id=31100000))
    assert not sent


def close_source(remaining=1):
    close = dict(type='close_ticket', element='火', count=3, ticket_id=31100000, remaining=remaining, choice_num=3)
    result = dict(scene='link_obtained', element='火', quantity=3, ticket_id=31100000,
                  frame='d011faa6eca147f53aa04ffc3f26e919a35a6aa03d4291a8783ec1e40efa6fb8', candidate_actions=[close])
    return close, result


def joined(*members):
    action = dict(type='close_joined', unit_ids=list(members))
    return dict(scene='joined', added_unit_ids=list(members), candidate_actions=[action])


def test_recovery_checks_original_confirmed_item_before_pure_read(scene_port):
    port, frames, sent = scene_port
    close, result = close_source()
    port.progress['pending'] = dict(action=close, before=result)
    assert screen.pending_close(port.progress) == close
    frames['LabyLinkObtainedObserved'] = obtained_receipt('火', 3)
    assert screen.observe(port, SimpleNamespace(kind='item_reward'))['scene'] == 'link_obtained'
    for wrong in (obtained_receipt('水', 3), obtained_receipt('火', 2)):
        frames['LabyLinkObtainedObserved'] = wrong
        with pytest.raises(BatchStopped, match='link_result_mismatch'):
            screen.observe(port, SimpleNamespace(kind='item_reward'))
    frames['LabyLinkObtainedObserved'] = dict(native_ok=False)
    with pytest.raises(BatchStopped, match='link_result_unknown'):
        screen.observe(port, SimpleNamespace(kind='item_reward'))
    port.progress['pending']['before'] = dict(result, quantity=1)
    assert screen.pending_close(port.progress) is None
    with pytest.raises(BatchStopped, match='link_result_source_unknown'):
        screen.observe(port, SimpleNamespace(kind='item_reward'))
    port.progress['pending'] = {'action': {'type': 'close_relic'}}
    assert screen.observe(port, SimpleNamespace(kind='item_reward')) is None
    assert not sent


def test_three_imprints_can_grant_all_three_at_once_or_across_joined_pages():
    close, result = close_source()
    members = [100101, 100401, 100501]
    single_page = joined(*members)
    assert screen.reconcile(close, result, single_page)
    assert single_page['link_grant']['unit_ids'] == members
    assert single_page['link_grant']['source_frame'] == result['frame']
    assert screen.reconcile_joined_close(single_page['candidate_actions'][0], single_page, dict(scene='map'))

    close, result = close_source(remaining=2)
    first = joined(members[0])
    assert screen.reconcile(close, result, first)
    assert not screen.reconcile(close, result, dict(scene='ticket_choice', remaining=1))
    assert not screen.reconcile_joined_close(first['candidate_actions'][0], first, dict(scene='map'))
    for invalid in (first.copy(), joined(members[0], members[1]), joined(103601), joined(999999),
                    joined(members[1], members[1]), joined(*members, 101001)):
        assert not screen.reconcile_joined_close(first['candidate_actions'][0], first, invalid)
    second = joined(*members[1:])
    assert screen.reconcile_joined_close(first['candidate_actions'][0], first, second)
    assert second['link_grant']['unit_ids'] == members and first['link_grant']['unit_ids'] == members[:1]
    last = second['candidate_actions'][0]
    assert not screen.reconcile_joined_close(last, second, dict(scene='map'))
    assert not screen.reconcile_joined_close(last, second, dict(scene='ticket_choice', remaining=2))
    assert screen.reconcile_joined_close(last, second, dict(scene='ticket_choice', remaining=1))


def test_first_joined_page_requires_known_distinct_ids_matching_the_imprint():
    close, result = close_source()
    for invalid in (joined(), joined(103601), joined(999999), joined(100101, 100101),
                    joined(100101, 100401, 100501, 101001), dict(scene='map')):
        assert not screen.reconcile(close, result, invalid)
        assert 'link_grant' not in invalid
    assert not screen.reconcile(close, dict(result, ticket_id=31200000), joined(100101))


def test_native_choice_to_exact_acquisition_on_saved_frames(tmp_path, monkeypatch):
    directory = Path(os.getenv('MAA_PCR_LINK_FRAME_DIR', FRAME.parent))
    paths = [directory / name for name in ('observe-choice-after.png', 'observe-result-after.png')]
    if not all(path.is_file() for path in paths):
        pytest.skip('private link choice and acquisition PNGs are not distributed')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(ROOT / 'assets/resource')
    controller = SavedImages([[native.read_image(path)] for path in paths])
    tasker = native.bind(resource, controller)
    port = SimpleNamespace(tasker=tasker, suggest=lambda *_: None, progress={})
    try:
        offers = screen.observe(port, SimpleNamespace(kind='link_reward'))
        select = screen.choose(port, offers, {}, None)
        assert select['element'] == '火' and select['count'] == 3
        assert not controller.clicks
        screen.dispatch(port, select, offers)
        port.progress = {'pending': {'action': select}}
        result = screen.observe(port, SimpleNamespace(kind='item_reward'))
        assert screen.reconcile(select, offers, result)
        close = screen.choose(port, result, port.progress, None)
        screen.dispatch(port, close, result)
        assert len(controller.clicks) == 2 and not controller.swipes
        assert not screen.reconcile(close, result, result)
    finally:
        assert tasker.post_stop().wait().succeeded
