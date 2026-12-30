"""Offline migration and retry-count-only checks for the player settings."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.labyrinth.routes import Policy
from pcr_maa.labyrinth.run_statistics import _forecast_fields
from pcr_maa.labyrinth.score_budget import ScoreBudget
from test_labyrinth_score_history import report
from test_labyrinth_score_run import Maps


def plan(**route):
    policy = dict(mode="smart_score", score_action="opening")
    policy.update(route)
    return dict(version=1, goals=[dict(guild_id=1, clears=1)], route=policy)


def test_simple_smart_settings_are_canonical_and_keep_custom_target():
    config = Settings.parse(plan())
    assert config.difficulty == 5
    assert Settings(config.goals).difficulty == 5
    assert config.reroll and config.policy.score_max_rerolls == 2
    assert config.policy.target_score == 50_000
    assert config.policy.score_screening == "smart" and config.policy.score_action == "opening"
    for target in (1, 49_321, 50_000, 999_999):
        config = Settings.parse(plan(target_score=target, score_max_rerolls=9999))
        assert config.policy.target_score == target
        assert Settings.parse(config.payload()) == config


@pytest.mark.parametrize("difficulty,reference", [(1, 12000), (2, 30000), (3, 35000), (4, 42500), (5, 50000)])
def test_empty_target_follows_selected_difficulty_without_enabling_legacy_zero(difficulty, reference):
    default = Settings.parse(dict(plan(), difficulty=difficulty))
    assert default.difficulty == difficulty and default.policy.target_score == reference
    assert default.reroll
    disabled = Settings.parse(dict(plan(target_score=0), difficulty=difficulty))
    assert disabled.policy.target_score == reference and not disabled.reroll
    custom = Settings.parse(dict(plan(target_score=49321), difficulty=difficulty))
    assert custom.policy.target_score == 49321 and custom.reroll


def test_explicit_compact_reroll_does_not_inherit_an_unrelated_legacy_veto():
    raw = dict(plan(), reroll=True, route=dict(mode="smart_score", score_max_rerolls=340))
    config = Settings.parse(raw)
    assert config.reroll and config.policy.score_action == "opening"
    assert config.policy.score_max_rerolls == 340 and config.policy.target_score == 50000
    assert not Settings.parse(dict(raw, max_seconds=1)).reroll
    assert not Settings.parse(dict(raw, route=dict(raw["route"], score_ticket_limit=1))).reroll


def test_legacy_smart_options_are_read_only_and_old_history_can_still_be_replayed():
    raw = dict(plan(score_action="continuous", score_screening="strict", target_score=47125,
                    score_estimate_filter=True, score_min_probability=30, score_max_rerolls=341,
                    score_ticket_limit=1, score_time_limit=60), max_seconds=1, refresh_shop=False,
               buy_relics=False)
    original = deepcopy(raw)
    settings = Settings.parse(raw)
    saved = settings.payload()
    assert raw == original
    assert saved["refresh_shop"] and not saved["buy_relics"]
    assert "max_seconds" not in saved
    assert not {"score_estimate_filter", "score_min_probability", "score_time_limit",
                "score_ticket_limit"}.intersection(saved["route"])
    assert settings.policy.score_action == "opening" and settings.policy.score_screening == "smart"
    assert settings.policy.score_max_rerolls == 341 and settings.policy.target_score == 47125
    assert Settings.parse(saved) == settings
    legacy = Policy(**raw["route"])
    assert legacy.score_action == "continuous" and legacy.score_screening == "strict"


@pytest.mark.parametrize("source", [
    dict(plan(target_score=47100), reroll=False), plan(score_action="hint", target_score=48000),
    plan(target_score=0), plan(score_max_rerolls=0), plan(score_time_limit=5400),
    dict(plan(), route=dict(mode="smart_score", target_score=49999)),
])
def test_old_veto_or_unlimited_target_never_enables_new_automatic_retire(source):
    config = Settings.parse(source)
    assert not config.reroll and config.policy.score_action == "hint"
    assert config.policy.score_max_rerolls == 0
    assert config.policy.target_score == (source["route"].get("target_score") or 50000)
    assert Settings.parse(config.payload()) == config
    assert not ScoreBudget(config, lambda: 0).automatic


@pytest.mark.parametrize("mode", ["smart_score", "value"])
def test_ready_resume_allows_retired_caps_only(tmp_path, mode):
    binding = Maps().binding
    raw = plan(target_score=48120)
    if mode != "smart_score":
        raw["route"] = dict(mode=mode)
    current = Settings.parse(raw).payload()
    original = dict(deepcopy(current), max_seconds=500)
    if mode == "smart_score":
        original["route"].update(score_ticket_limit=1, score_time_limit=60,
                                 score_estimate_filter=False, score_min_probability=5)
    record = RunRecord(tmp_path, "b" * 32, binding)
    record.append("started", settings=original)
    record.checkpoint(original, "ready", {1: 0}, {1: 0})
    assert RunRecord.recover(tmp_path, binding, current)["run_id"] == record.run_id
    # The append-only original row remains old after saving the next READY.
    record.checkpoint(current, "ready", {1: 0}, {1: 0})
    assert RunRecord.recover(tmp_path, binding, current)["run_id"] == record.run_id
    for key, value in (("difficulty", 1), ("reroll", False), ("refresh_shop", False)):
        assert RunRecord.recover(tmp_path, binding, dict(current, **{key: value})) is None
    if mode == "smart_score":
        for key, value in (("target_score", 51000), ("score_max_rerolls", 1),
                           ("score_action", "hint"), ("score_screening", "strict")):
            changed = dict(current, route=dict(current["route"], **{key: value}))
            assert RunRecord.recover(tmp_path, binding, changed) is None
        for key, value in (("score_ticket_limit", False), ("score_time_limit", "60"),
                           ("score_estimate_filter", True), ("score_min_probability", 99)):
            changed = dict(original, route=dict(original["route"], **{key: value}))
            record.checkpoint(changed, "ready", {1: 0}, {1: 0})
            assert RunRecord.recover(tmp_path, binding, current) is None


@pytest.mark.parametrize("tickets", [10002, 19989, 19990, 29988])
def test_cumulative_openings_are_telemetry_not_an_extra_limit(tickets):
    facts = dict(report(), rerolls=9999, tickets=tickets)
    saved = _forecast_fields(facts)
    assert saved["tickets"] == tickets and saved["rerolls"] == 9999
    assert _forecast_fields(dict(facts, rerolls=10000)) is None
    assert _forecast_fields(dict(facts, tickets=29989)) is None


@pytest.mark.parametrize("screening", ["smart", "normal", "strict"])
def test_archived_smart_summaries_replay_without_modifying_original_fields(tmp_path, screening):
    from scripts.compare_labyrinth_routes import _read
    from test_labyrinth_score_run import run, settings

    outcome, _, _ = run(tmp_path, settings(score_action="hint"))
    assert outcome["batch_complete"]
    summary, = (tmp_path / "statistics").glob("*/*.json")
    modern = _read(summary)
    row = json.loads(summary.read_bytes())
    row["route_policy"].update(score_time_limit=1800, score_ticket_limit=5,
                               score_min_probability=5, score_screening=screening,
                               score_estimate_filter=False)
    original = json.dumps(row).encode("utf8")
    old = tmp_path / "archive.json"
    old.write_bytes(original)
    assert _read(old) == modern and old.read_bytes() == original
    for key in ("score_time_limit", "score_ticket_limit", "score_min_probability", "score_estimate_filter"):
        damaged = deepcopy(row)
        del damaged["route_policy"][key]
        old.write_text(json.dumps(damaged), encoding="utf8")
        with pytest.raises(ValueError, match="invalid_replay"):
            _read(old)
    for key, value in (("score_ticket_limit", False), ("score_time_limit", -1),
                       ("score_min_probability", 200), ("score_estimate_filter", 1)):
        damaged = deepcopy(row)
        damaged["route_policy"][key] = value
        old.write_text(json.dumps(damaged), encoding="utf8")
        with pytest.raises(ValueError):
            _read(old)
