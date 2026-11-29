import hashlib
import json

from pcr_maa.labyrinth import screen_shop_lineup as lineup


def test_relic_requires_the_same_frame_icon():
    item = dict(kind='relic', verified=True, catalog_id=32002)
    assert lineup.reward_identity(item) is None
    item['identity_source'] = 'static_icon'
    assert lineup.reward_identity(item) == (26, 32002)
    assert lineup.reward_identity(dict(item, verified=False)) is None
    assert lineup.reward_identity(dict(item, catalog_id=True)) is None


def test_ticket_uses_the_catalog_name_and_preserves_random_or_choice(tmp_path, monkeypatch):
    path = lineup.component_directory(tmp_path) / 'data/game_catalog.json'
    path.parent.mkdir(parents=True)
    rows = [{'name': '治疗型职能的随机印记', 'item_id': 31006000},
            {'name': '治疗型职能的选择印记', 'item_id': 11006000}]
    raw = json.dumps({'tables': {'labyrinth_summon_unit': rows}}).encode()
    path.write_bytes(raw)
    monkeypatch.setattr(lineup, '_CATALOG_HASH', hashlib.sha256(raw).hexdigest())
    item = dict(kind='role_imprint', verified=True, name='治疗型职能的随机印记')
    assert lineup.reward_identity(item, repository=tmp_path) == (25, 31006000)
    assert lineup.reward_identity(dict(item, name='治疗型職能的選擇印記'), repository=tmp_path) == (25, 11006000)
    assert lineup.reward_identity(dict(item, name='治疗型职能印记'), repository=tmp_path) is None
    assert lineup.reward_identity(dict(item, verified=False), repository=tmp_path) is None


def test_unavailable_or_changed_catalog_never_supplies_a_ticket_id(tmp_path):
    item = dict(kind='role_imprint', verified=True, name='治疗型职能的随机印记')
    assert lineup.reward_identity(item, repository=tmp_path) is None
    path = lineup.component_directory(tmp_path) / 'data/game_catalog.json'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'not the pinned catalog')
    assert lineup.reward_identity(item, repository=tmp_path) is None
