"""Native image ownership and opt-in boundaries for the isolated screen worker."""
from types import SimpleNamespace

import numpy as np
import pytest
from maa.custom_recognition import CustomRecognition

from pcr_maa import frame_recognition as frame, native, ocr_diagnostics
from pcr_maa.replay import SavedImages


@pytest.fixture
def options(monkeypatch):
    changes = []

    class Owner:
        _own = True
        _handle = 123
        _ocr_diagnostics = object()

        @staticmethod
        def set_debug_mode(flag):
            changes.append(flag)
            return True

    monkeypatch.setattr(frame, 'Tasker', Owner)
    monkeypatch.setattr(frame, '_supported_binding', lambda: True)
    monkeypatch.setattr(frame.Library, 'version', lambda: 'v5.16.1')
    return Owner(), changes


def test_toggles_only_during_owned_synchronous_calls(options):
    owner, changes = options
    proxy = SimpleNamespace(_handle=owner._handle)
    def nested():
        assert changes == [False]
        return frame._run_child(proxy, str, 42)

    assert frame._run_child(proxy, int, '2') == 2
    with frame.outer_frame_diagnostics(owner):
        assert frame._run_child(SimpleNamespace(_handle=124), int, '3') == 3
        assert not changes
        with pytest.raises(RuntimeError, match='Overlapping'):
            with frame.outer_frame_diagnostics(owner):
                pytest.fail('overlap')
        assert frame._run_child(proxy, nested) == '42'
        with pytest.raises(ValueError):
            frame._run_child(proxy, int, 'invalid')
    assert frame._run_child(owner, bool, True)
    assert changes == [False, True, False, True] and frame._debug_owner is None


@pytest.mark.parametrize('why', ['borrowed', 'binding', 'version', 'disabled', 'proxy'])
def test_unowned_or_unsupported_taskers_keep_debug_options(options, monkeypatch, why):
    owner, changes = options
    if why == 'borrowed':
        owner._own = False
    elif why == 'binding':
        monkeypatch.setattr(frame, '_supported_binding', lambda: False)
    elif why == 'version':
        monkeypatch.setattr(frame.Library, 'version', lambda: 'v5.13.0')
    elif why == 'disabled':
        owner._ocr_diagnostics = None
    else:
        owner = SimpleNamespace(_handle=123)
    with frame.outer_frame_diagnostics(owner):
        assert frame._run_child(owner, str, 'ok') == 'ok'
    assert not changes


def test_rejected_option_does_not_repeat_or_hide_failures(options, monkeypatch):
    owner, calls = options
    with frame.outer_frame_diagnostics(owner):
        monkeypatch.setattr(frame.Tasker, 'set_debug_mode', lambda flag: False)
        frame._run_child(owner, calls.append, 'a')
        monkeypatch.setattr(frame.Tasker, 'set_debug_mode', lambda flag: not flag)
        with pytest.raises(RuntimeError, match='restore'):
            frame._run_child(owner, calls.append, 'b')
        with pytest.raises(RuntimeError, match='unavailable'):
            frame._run_child(owner, calls.append, 'c')
        with pytest.raises(RuntimeError, match='blocked'):
            native.run(owner, 'must_not_post')
    assert calls == ['a', 'b'] and frame._debug_owner is None
    assert not frame._child_lock.locked()


def test_outer_failure_keeps_exact_frame_and_foreign_jobs_keep_debug_images(tmp_path):
    if not frame._supported_binding() or frame.Library.version() != 'v5.16.1':
        pytest.skip('Only Maa 5.16.1 supports this isolated worker optimization')
    inner_images = []

    class Probe(CustomRecognition):
        def analyze(self, context, argv):
            reader = frame.same_frame_context(context, argv.image)
            hit = reader.run_recognition('InnerWhite', argv.image)
            detail = context.tasker.get_recognition_detail(hit.reco_id)
            inner_images.append((hit.hit, detail.raw_image is not None and bool(detail.raw_image.size)))
            return None

    resource = native.load_resource(cpu_only=True)
    probe = Probe()
    assert resource.register_custom_recognition('OuterProbe', probe)
    assert resource.override_pipeline({
        'InnerWhite': dict(recognition='ColorMatch', roi=[0, 0, 8, 8], method=4,
                           lower=[255, 255, 255], upper=[255, 255, 255], count=16),
        'OuterProbe': dict(recognition='Custom', custom_recognition='OuterProbe', action='DoNothing',
                           timeout=0, pre_delay=0, post_delay=0, next=[]),
    })
    image = np.full((720, 1280, 3), 255, dtype=np.uint8)
    controller = SavedImages([[image], [255 - image]])
    tasker = native.bind(resource, controller)
    collector = ocr_diagnostics.FailureDiagnostics(tmp_path, '1' * 32, 'labyrinth', {}).attach(tasker)
    try:
        with frame.outer_frame_diagnostics(tasker):
            assert not native.run(tasker, 'OuterProbe')['native_ok']
            row, pixels = collector.pending[-1]
            assert row['node'] == 'OuterProbe' and not row['hit']
            assert np.array_equal(pixels, image)
        controller.stage = 1
        assert not native.run(tasker, 'OuterProbe')['native_ok']
        assert np.array_equal(collector.pending[-1][1], 255 - image)
        assert inner_images == [(True, False), (False, True)]
        assert not controller.clicks and not controller.swipes
    finally:
        collector.finish(False)
        assert native.stop_tasker(tasker)['idle']
        assert frame.Tasker.set_debug_mode(False)


def test_composite_diagnostics_match_sdk_without_fetching_children(tmp_path, monkeypatch):
    if not frame._supported_binding() or frame.Library.version() != 'v5.16.1':
        pytest.skip('Requires the isolated 5.16.1 binding')
    resource = native.load_resource(cpu_only=True)
    image = native.read_image(native.ROOT / 'tests/data/home-entry-ui.png')
    controller = SavedImages([[image]])
    tasker = native.bind(resource, controller)
    collector = ocr_diagnostics.FailureDiagnostics(tmp_path, '2' * 32, 'labyrinth', {}).attach(tasker)
    try:
        assert native.run(tasker, 'ObserveHome')['native_ok']
        row, pixels = collector.pending[-1]
        reference = tasker.get_recognition_detail(row['reco_id'])
        assert row['node'] == reference.name and row['algorithm'] == reference.algorithm
        assert row['recognition'] == reference.raw_detail and row['hit'] == reference.hit
        assert np.array_equal(pixels, reference.raw_image)
        monkeypatch.setattr(tasker, 'get_recognition_detail', lambda *_: pytest.fail('recursive SDK read'))
        actual = frame.diagnostic_result(tasker, row['reco_id'])
        assert tasker.clear_cache()
        assert np.array_equal(actual.raw_image, image)
        assert not controller.clicks and not controller.swipes and controller.frame == 1
    finally:
        collector.finish(False)
        assert native.stop_tasker(tasker)['idle']
        assert frame.Tasker.set_debug_mode(False)

