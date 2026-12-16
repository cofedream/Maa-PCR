"""Only a terminal connection failure allows trying the second transport."""
from types import SimpleNamespace

import pytest

from pcr_maa import capture_performance, mumu_capture, native
from pcr_maa.device import SERIAL
from pcr_maa.labyrinth import client_capture
from pcr_maa.labyrinth.batch import BatchStopped

LOCAL = dict(adb_path='mumu/adb.exe', serial=SERIAL)


@pytest.fixture
def controller(monkeypatch):
    from maa import controller
    masks, reports, results = [], [], []

    class Adb:
        def __init__(self, adb, serial, mask, inputs, *, config):
            assert serial == SERIAL and int(inputs) == 1
            masks.append((int(mask), config['command']))

        def set_screenshot_target_short_side(self, size):
            return size == 720

        def post_connection(self):
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return SimpleNamespace(succeeded=result, done=True)

    def report(*args, **kwargs):
        reports.append(kwargs)
        return None

    monkeypatch.setattr(controller, 'AdbController', Adb)
    monkeypatch.setattr(capture_performance, 'begin_capture_report', report)
    monkeypatch.setattr(mumu_capture, 'local_adb', lambda c: c['adb_path'] == LOCAL['adb_path'])
    monkeypatch.delenv('PCR_MUMU_CAPTURE', raising=False)
    return masks, reports, results


@pytest.mark.parametrize('protocol,server,changes,expected', [
    (True, 'cn-bilibili', {}, True),
    (False, 'cn-bilibili', {}, False),
    (True, 'cn-other', {}, False),
    (True, 'cn-bilibili', dict(serial='192.0.2.3:16384'), False),
    (True, 'cn-bilibili', dict(serial='127.0.0.1:5555'), False),
    (True, 'cn-bilibili', dict(adb_path='other/adb.exe'), False),
])
def test_local_protocol_only(controller, protocol, server, changes, expected):
    for display in (None, (1, '777')):
        _, binding = client_capture.capture_plan(LOCAL | changes, server, display, lambda: None, protocol=protocol)
        assert bool(binding.get('local_protocol_raw')) is expected


@pytest.mark.parametrize('fast', [True, False])
def test_fallback_keeps_display_and_uses_original_adb(controller, monkeypatch, fast):
    masks, reports, results = controller
    results.extend([False, True])
    if fast:
        monkeypatch.setenv('PCR_MUMU_CAPTURE', '1')
        monkeypatch.setattr(client_capture, 'launched_display', lambda *_: (7, '723'))
        monkeypatch.setattr(mumu_capture, 'prepare', lambda *_: ['validated-worker'])
    plan = client_capture.capture_plan(LOCAL, 'cn-bilibili', (7, '723'), lambda: None, protocol=True)
    assert client_capture.connect(None, 'test', None, LOCAL, plan)
    assert [mask for mask, _ in masks] == [4, 6]
    assert [r['requested'] for r in reports] == [4, 6]
    assert reports[0]['display_binding'].get('raw_provider') == ('MuMuExternalRenderer' if fast else None)
    assert 'raw_provider' not in reports[1]['display_binding']
    assert ' -d 723 |' in masks[1][1]['ScreencapRawWithGzip'][-1]
    assert masks[0][1]['Click'] == masks[1][1]['Click']
    assert plan[1].get('raw_provider') == reports[0]['display_binding'].get('raw_provider')


@pytest.mark.parametrize('result,reason', [(True, None), (TimeoutError(), 'controller_connection_timeout'),
                                           (None, 'controller_connection_failed'), (False, 'stopped')])
def test_one_connection_only_when_ready_stopped_or_uncertain(controller, result, reason):
    masks, _, results = controller
    results.append(result)
    plan = client_capture.capture_plan(LOCAL, 'cn-bilibili', None, lambda: None, protocol=True)
    from pcr_maa.labyrinth.owned_runtime import StopSignal
    stop = StopSignal(None)
    if result is False:
        stop.request()
    token = native.RUN_CONTROL.set(stop)
    try:
        if reason:
            with pytest.raises(BatchStopped, match=reason):
                client_capture.connect(None, 'test', None, LOCAL, plan)
        else:
            assert client_capture.connect(None, 'test', None, LOCAL, plan)
    finally:
        native.RUN_CONTROL.reset(token)
    assert [mask for mask, _ in masks] == [4]

