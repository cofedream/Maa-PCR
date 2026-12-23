from unittest.mock import patch

import pytest

from pcr_maa import clan_calculator as calc
from test_labyrinth_database_parity import installed


def request(enemy=401811401):
    return {"PlayerList": [{"unitId": value} for value in (105601, 129501, 181201, 117001, 129301)],
            "GuildEnemyList": [enemy], "Settings": {"RandomSeed": 666}}


def result(battle):
    return {"Success": True, "Result": 2, "CurrentSeed": 666, "BattleFrames": 5399,
            "OnceResult": {"currentDamage": 12345, "randomSeed": 666, "BattleResult": 2},
            "Stats": {"TotalDamage": 12345}, "PlayerList": battle["PlayerList"],
            "EnemyList": [{"enemyid": battle["GuildEnemyList"][0]}, {"enemyid": 401811411}]}


@pytest.mark.parametrize("change", [
    lambda row: row.update(Success=False),
    lambda row: row.update(CurrentSeed=1),
    lambda row: row.update(BattleFrames=0),
    lambda row: row["OnceResult"].update(currentDamage=12346),
    lambda row: row["EnemyList"].reverse(),
    lambda row: row.update(PlayerList=row["PlayerList"][::-1]),
])
def test_response_must_match_requested_five_in_actual_set_order_and_boss(change):
    battle = request()
    response = result(battle)
    assert calc._sample(battle, response)["damage"] == 12345
    change(response)
    with pytest.raises(ValueError):
        calc._sample(battle, response)


def test_cache_deduplicates_equal_inputs_and_preserves_each_jobs_explanation(tmp_path, monkeypatch):
    config = {"executable": str(tmp_path / "server.exe"), "cache_dir": str(tmp_path),
              "product_root": str(tmp_path), "snapshot": {"server": "cn-bilibili", "content_version": "202611131613"},
              "jobs": {"one": {"enemy": 1}, "duplicate": {"enemy": 1}, "failed": {"enemy": 2}}}

    version = config["snapshot"]["content_version"]
    data_dir = installed(tmp_path, version=version)
    monkeypatch.setenv("PCR_DATA_DIR", str(data_dir))

    batches = []

    def run(executable, directory, version, requests, **kwargs):
        batches.append([b["GuildEnemyList"][0] for b in requests])
        return [result(b) if b["GuildEnemyList"] == [1] else {"Success": False} for b in requests]

    with (patch.object(calc, "verify_install") as check,
          patch.object(calc, "resolve_target", side_effect=lambda db, job: job["enemy"]),
          patch.object(calc, "battle_request", side_effect=lambda db, snap, job, enemy: (request(enemy), "装备强化未知。")),
          patch.object(calc, "run_batch", side_effect=run)):
        first = calc.evaluate(config)["results"]
        again = calc.evaluate(config)["results"]
        assert batches == [[1, 2], [2]]
        assert check.call_count == 2
        assert len(list((tmp_path / "estimates").glob("*.json"))) == 1
        # A repaired database can have the same versioned filename but different bytes.
        other = installed(tmp_path, data_dir=tmp_path / "other", version=version, position=400)
        name = f"{version}.db"
        (data_dir / "db" / name).write_bytes((other / "db" / name).read_bytes())
        assert calc.evaluate(config)["results"] == first
        assert batches == [[1, 2], [2], [1, 2]]
    assert first == again
    assert first["one"] == first["duplicate"]
    assert first["one"]["damage"] == 12345 and "装备强化未知" in first["one"]["reason"]
    assert first["failed"]["damage"] is None
    assert len(list((tmp_path / "estimates").glob("*.json"))) == 2


def test_install_check_does_not_need_account_and_errors_do_not_prevent_unscored_jobs(tmp_path):
    with patch.object(calc, "verify_install", side_effect=ValueError("版本不匹配")):
        checked = calc.evaluate({"check_install": True, "executable": str(tmp_path)})
        assert checked == {"ok": False, "reason": "版本不匹配"}
        scores = calc.evaluate({"executable": str(tmp_path), "product_root": str(tmp_path),
                                "cache_dir": str(tmp_path), "jobs": {"a": {}},
                                "snapshot": {"server": "cn-bilibili", "content_version": "202611131613"}})
        assert scores["results"]["a"] == {"damage": None, "reason": "版本不匹配"}


def test_first_download_watchdog_retries_only_unsuccessful_simulation(tmp_path, monkeypatch):
    monkeypatch.setenv("PCR_DATA_DIR", str(installed(tmp_path, version="202611131613")))
    battle = request()
    with (patch.object(calc, "verify_install"),
          patch.object(calc, "resolve_target", return_value=battle["GuildEnemyList"][0]),
          patch.object(calc, "battle_request", return_value=(battle, "")),
          patch.object(calc, "run_batch", side_effect=[
              [{"Success": False, "Message": "StartByServer 失败"}], [result(battle)]]) as run):
        got = calc._estimate(tmp_path / "exe", tmp_path, tmp_path,
                             {"server": "cn-bilibili", "content_version": "202611131613"}, {"a": {}})
        assert run.call_count == 2
        assert got["a"] == {"damage": 12345, "reason": "本地计算器估算，战斗到时。"}
