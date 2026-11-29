"""Check the write boundary between closing the purchase receipt and recording its debit."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_shop import observed_fields
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_paid_shop_owner import DUMP, PaidShop, paid
from test_labyrinth_relic_area_owner import open_owner


def real_shelf(entry):
    reading = entry['reading']
    assert reading['state'] == 'shop' and reading['balance'] == 6770
    # The two original SDK observations came from different native tasks.
    # When its screenshot is unavailable this is a replay token, not a pixel hash.
    token = sha256(f"native shelf task {entry['task_id']}".encode('ascii')).hexdigest()
    return dict(observed_fields(reading), handler='shop', frame=entry.get('frame') or token)


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['atomic_close', 'legacy_shelf', 'legacy_other_balance'])
def test_paid_armor_close_is_atomic_and_old_debit_only_resumes_on_its_shelf(tmp_path, monkeypatch, paid, case):
    row, received, _ = paid
    live = DUMP / 'cold-resume-8b.json'
    if not live.is_file():
        pytest.skip('private 8B recovery and the two actual post-close shelf observations unavailable')
    receipts = json.loads(live.read_bytes())['shelf_reads']
    assert [entry['task_id'] for entry in receipts] == [200000143, 200000205]
    first, second = [real_shelf(entry) for entry in receipts]
    state = row['state']
    original_ids = list(state['known_relic_ids'])
    quote = state['last_action']['quote']
    close = dict(type='shop_buy_close', quote=quote)
    if case == 'atomic_close':
        game = PaidShop(received, first)
    else:
        # R597 was observed by the normal GUI journal; no complete copy of that
        # intermediate ledger survived. Reconstruct just the old two-write gap
        # from the real bound R595, confirmed close, and its first real shelf.
        row['revision'] = 597
        state.update(last_action=close, last_before=deepcopy(received), last_after=first, gold=6770)
        if case == 'legacy_other_balance':
            second['gold'] = second['shop_reading']['balance'] = 6769
        game = PaidShop(second, second)
    owner, area, game.path = open_owner(tmp_path, monkeypatch, row, game)
    def unknown_account():
        raise BatchStopped('unverified_current_screen')
    game.read_account_id = unknown_account
    game.restore_after_identity = lambda *_: pytest.fail('left a paid shop to resume')
    def after_commit():
        current = json.loads(game.path.read_bytes())
        if case == 'atomic_close' and not current['pending'] and current['state']['last_action'] == close:
            raise BatchStopped('inspected_first_close_commit')
        assert owner.stop.now() < 100
    monkeypatch.setattr(owner, '_checkpoint', after_commit)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(game.path.read_bytes())
    if case == 'legacy_other_balance':
        assert str(stopped.value) == 'unverified_current_screen'
        assert game.inputs == [] and saved == row
        return
    if case == 'atomic_close':
        assert str(stopped.value) == 'inspected_first_close_commit'
        assert game.inputs == ['complete'] and game.observations.count('shop') == 1
    else:
        assert str(stopped.value) == 'inspected_paid_shelf'
        assert game.inputs == []
    end = saved['state']
    assert not saved['pending'] and 'shop_balance_due' not in end and end['gold'] == 6770
    assert end['known_relic_ids'] == [*original_ids, 14005] and 'owned_relic_ids' not in end
