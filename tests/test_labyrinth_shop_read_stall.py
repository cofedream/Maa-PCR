"""Shop readback stalls are bounded per frame and retried only after an idle stop."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native, player_log
from pcr_maa.labyrinth import autoplay, shop_execution as shops
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.timing import Timings
from test_native_stop_bounds import Clock, Job, Tasker


def read_value(balance=360):
    return dict(state='shop', words={}, buttons={}, same_frame=True, source='maa',
        status='observed', refresh_allowed=False, refresh_price=None, refresh_known=False,
        refresh_enabled=None, stock_state='ready', balance=balance, items=[])


def receipt_for(entry, value):
    row = dict(detail=value)
    return dict(native_ok=True, tasker_inited=True, task_id=41,
        nodes=[dict(name=entry, completed=True, action=None,
            recognition=dict(all=[row], filtered=[row], best=row))])


class StallingOwner(Tasker):
    """The first ``stalls`` observation tasks never finish; later reads succeed."""
    def __init__(self, clock, *, stalls=1, stop_idle=True):
        super().__init__()
        self.clock, self.stalls = clock, stalls
        self.stop_job = Job() if stop_idle else Job(done=False)
        self.observations = []
    def post_task(self, entry):
        self.observations.append((entry, native.RUN_DEADLINE.get() - self.clock.now))
        if len(self.observations) <= self.stalls:
            self.running = True
            self.job = Job(done=False)
        else:
            self.job = Job(detail=receipt_for(entry, read_value()))
        return super().post_task(entry)


class SlowOwner(Tasker):
    """A live recognition may take seconds; it must still finish inside the budget."""
    def __init__(self, clock, *, seconds):
        super().__init__()
        self.clock, self.seconds, self.observations = clock, seconds, []
    def post_task(self, entry):
        self.observations.append((entry, native.RUN_DEADLINE.get() - self.clock.now))
        clock, due = self.clock, self.clock.now + self.seconds
        class Delayed(Job):
            @property
            def done(self):
                return clock.now >= due
        self.job = Delayed(done=False, detail=receipt_for(entry, read_value()))
        return super().post_task(entry)


@pytest.fixture
def stall(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(native, 'time', clock)
    monkeypatch.setattr('pcr_maa.native.active_now', clock.monotonic)
    monkeypatch.setattr(native, '_STOP_SLEEP', clock.sleep)
    monkeypatch.setattr(native, '_BLOCKED_TASKERS', [])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *args: None)
    def identity(detail, *, check=None, **kwargs):
        if check is not None:
            check()
        return detail
    monkeypatch.setattr(native, '_receipt', identity)
    messages = []
    monkeypatch.setattr(player_log, 'text', messages.append)
    token = native.RUN_DEADLINE.set(float('inf'))
    yield clock, messages
    native.RUN_DEADLINE.reset(token)


def shop_for(owner):
    shop = shops.MaaShop.__new__(shops.MaaShop)
    shop.tasker, shop.timings = owner, Timings()
    return shop


def wait(shop):
    return shop._wait_state(NS(checkpoint=lambda: None), 'shop',
        accept=lambda value: value['balance'] == 360, reason='purchase_result_unknown')


def test_stalled_frame_is_stopped_and_read_once_more(stall):
    clock, messages = stall
    owner = StallingOwner(clock)
    value, receipt = wait(shop_for(owner))
    assert value['balance'] == 360 and receipt['native_ok'] is True
    assert [entry for entry, _ in owner.observations] == [shops.NODE, shops.NODE]
    # The stalled frame consumed the full single-frame budget; the retry only gets
    # what is left of the 30s business wait.
    first, second = (budget for _, budget in owner.observations)
    assert first == shops.SHOP_READ_BUDGET
    assert 0 < second < first
    assert owner.stops == 1 and not native.tasker_blocked(owner)
    assert native.RUN_DEADLINE.get() == float('inf')
    message, = messages
    assert '阶段=单帧取图超时' in message and '等待页=shop' in message
    assert '原生任务=LabyShopStateObserved（task=41，停止后空闲=是）' in message
    assert '将重读一帧' in message


def test_quarantined_owner_is_never_retried(stall):
    clock, messages = stall
    owner = StallingOwner(clock, stop_idle=False)
    with pytest.raises(BatchStopped, match='^purchase_result_unknown$') as caught:
        wait(shop_for(owner))
    assert isinstance(caught.value.__cause__, RuntimeError)
    assert [entry for entry, _ in owner.observations] == [shops.NODE]
    assert owner.stops == 1 and native.tasker_blocked(owner)
    assert native.RUN_DEADLINE.get() == float('inf')
    message, = messages
    assert '停止后空闲=否' in message and '不再重读' in message


def test_repeated_stalls_stop_at_the_business_deadline(stall):
    clock, messages = stall
    owner = StallingOwner(clock, stalls=99)
    with pytest.raises(BatchStopped, match='^purchase_result_unknown$'):
        wait(shop_for(owner))
    assert len(owner.observations) == 1 + shops.SHOP_READ_STALL_RETRIES
    assert owner.stops == 1 + shops.SHOP_READ_STALL_RETRIES
    assert clock.now == pytest.approx(30)
    assert [('将重读一帧' in message, '不再重读' in message) for message in messages] \
        == [(True, False), (False, True)]
    assert native.RUN_DEADLINE.get() == float('inf')


def test_slow_but_live_frame_is_not_a_stall(stall):
    clock, messages = stall
    owner = SlowOwner(clock, seconds=12.096)
    value, _ = wait(shop_for(owner))
    assert value['balance'] == 360
    assert owner.stops == 0 and messages == []
    assert owner.observations == [(shops.NODE, shops.SHOP_READ_BUDGET)]
    assert native.RUN_DEADLINE.get() == float('inf')


def test_shared_stall_evidence_helpers_classify_one_timeout(stall):
    error = RuntimeError('Native task exceeded 90 seconds or inspection deadline')
    assert native.wait_timeout(error) and native.stall_transcript(error) == ''
    error.native_task = ('LabyShopStateObserved', 41)
    error.native_stop = dict(idle=False)
    assert native.stall_transcript(error) == \
        '原生任务=LabyShopStateObserved（task=41，停止后空闲=否）'
    assert not native.retry_after_stall(error, NS(_handle=None))
    error.native_stop = dict(idle=True)
    assert native.retry_after_stall(error, NS(_handle=None))
    assert not native.wait_timeout(BatchStopped('purchase_result_unknown'))
