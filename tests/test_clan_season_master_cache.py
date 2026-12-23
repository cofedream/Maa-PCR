from pathlib import Path

import pytest

from scripts.inspect_clan_targets import cached_master_identity
from test_labyrinth_database_parity import installed


def test_season_uses_current_pcr_data_cache_without_an_update(tmp_path):
    cache, _ = installed(tmp_path)
    snapshot = cache.snapshot()
    path, identity = cached_master_identity(cache.data_dir)
    assert path == Path(snapshot.path)
    assert identity == {'sha256': snapshot.sha256, 'content_version': '202610141448'}


def test_season_falls_back_to_previous_verified_master_after_current_damage(tmp_path):
    cache, service = installed(tmp_path)
    previous = cache.snapshot()
    service.latest = 202610241448
    assert cache.update()['status'] == 'updated'
    current = cache.snapshot()
    assert current.version == '202610241448'
    (cache.directory / '202610241448.db').write_bytes(b'broken')
    path, identity = cached_master_identity(cache.data_dir)
    assert path == Path(previous.path)
    assert identity == {'sha256': previous.sha256, 'content_version': '202610141448'}


@pytest.mark.parametrize('damage', ['missing', 'broken'])
def test_season_rejects_cache_without_a_verified_database(tmp_path, damage):
    cache, _ = installed(tmp_path)
    if damage == 'broken':
        (cache.directory / '202610141448.db').write_bytes(b'broken')
        target = cache.data_dir
    else:
        target = tmp_path / 'install'
    with pytest.raises(ValueError, match='current CN master cache'):
        cached_master_identity(target)
    if damage == 'missing':
        assert not target.exists()
