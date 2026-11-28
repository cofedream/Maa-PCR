"""Shared screenshot backend configuration: names, default, UI order, mask mapping."""
import pytest

from pcr_maa import capture_backend as backend


def test_default_is_the_first_ui_backend_and_ui_is_a_subset():
    assert backend.DEFAULT in backend.ALL
    assert backend.UI[0] == backend.DEFAULT
    assert len(backend.UI) == 6
    assert set(backend.UI).issubset(set(backend.ALL))
    # raw-netcat is protocol-only: accepted but not offered in the settings UI.
    assert 'raw-netcat' in backend.ALL and 'raw-netcat' not in backend.UI
    # Only the MuMu 12 EmulatorExtras route has device evidence; the other
    # emulator variants are pre-configured and explicitly untested.
    assert 'emulator-extras' in backend.TESTED
    assert 'emulator-extras-ld' not in backend.TESTED
    assert 'emulator-extras-androws' not in backend.TESTED


def test_screencap_masks_are_distinct_maafw_single_methods():
    masks = {name: backend.screencap_mask(name) for name in backend.ALL}
    assert masks == backend.SCREENCAP_METHODS
    assert set(masks.values()) == {2, 4, 8, 32, 64}
    assert all(backend.screencap_mask(name) == 64 for name in backend.EMULATOR_EXTRAS)
    assert len(set(backend.EXPECTED_LOG_NAMES.values())) == len(backend.ALL)


@pytest.mark.parametrize('value', ['', 'bogus', None, 1, ['raw-gzip']])
def test_validate_rejects_unknown_backends(value):
    with pytest.raises(ValueError, match='capture_backend_invalid'):
        backend.validate(value)


def test_validate_passes_known_backends():
    for name in backend.ALL:
        assert backend.validate(name) == name
