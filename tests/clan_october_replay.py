"""Explicit access to October's archived calibration for offline replays only."""
from unittest.mock import patch

from pcr_maa import clan_battle_calibration as registry, native
from pcr_maa.clan_battle_calibration_data import _read, parse_index, read_profile


INDEX_PATH = 'tests/data/clan-october-index.json'
INDEX_SHA256 = '18d62c1d3c5e9c43f1771a281815cf46c7c65f621a8e3589e329d9eb05646c0e'


def october_entry():
    _, data = _read(native.ROOT, INDEX_PATH, INDEX_SHA256, limit=1024 * 1024)
    entry, = parse_index(native.ROOT, data)['entries']
    assert entry['content_version'] == '202610141448'
    return entry


def october_profile():
    """Return the verified layout with repository-relative paths for fixture copies."""
    return read_profile(native.ROOT, october_entry())


def load_calibration(plan, *, capability='simulation'):
    """Exercise the normal loader and restore both pins before returning to the test."""
    with patch.multiple(registry, INDEX_PATH=INDEX_PATH, INDEX_SHA256=INDEX_SHA256):
        return registry.load_calibration(plan, capability=capability)
