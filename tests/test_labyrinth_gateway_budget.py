"""Offline retry accounting around a reconciled, empty gateway failure."""
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.labyrinth.score_budget import ScoreBudget
from test_labyrinth_score_run import Maps, settings


def start(directory, **options):
    config = settings(goals=[dict(guild_id=1, clears=1), dict(guild_id=2, clears=1)], **options)
    record = RunRecord(directory, "9" * 32, Maps().binding)
    record.append("started", settings=config.payload())
    budget = ScoreBudget(config, lambda: 0.)
    budget.attach(record, None)
    return config, record, budget


def read(record):
    return [json.loads(line) for line in record.path.read_text(encoding="utf-8").splitlines()]


def test_gateway_retry_is_an_extra_attempt_without_a_fake_retirement(tmp_path):
    config, record, budget = start(tmp_path, score_max_rerolls=1)
    key = budget.reserve(1)
    budget.retry_after_gateway(1, key)
    assert (budget.tickets, budget.rerolls) == (1, 1)
    first, ticket, retry = read(record)
    assert first["stage"] == "started" and ticket["stage"] == "score_ticket"
    assert retry["stage"] == "score_gateway_retry" and retry["operation_id"] == key
    assert "enter_id" not in retry and "reason" not in retry
    record.checkpoint(config.payload(), "ready", {1: 0, 2: 0}, {1: 0, 2: 0}, score_budget=budget.snapshot())
    assert RunRecord.recover(tmp_path, Maps().binding, config.payload()) is None
    with pytest.raises(BatchStopped, match="score_budget_unknown"):
        budget.retry_after_gateway(1, key)
    with pytest.raises(BatchStopped, match="score_budget_unknown"):
        budget.reserve(2)
    with pytest.raises(BatchStopped, match="score_budget_unknown"):
        budget.reserve(1, enter_id=22, reason="hard_filter")
    fresh = budget.reserve(1)
    assert fresh != key and (budget.tickets, budget.rerolls) == (2, 1)
    with pytest.raises(BatchStopped, match="score_reroll_limit"):
        budget.retry_after_gateway(1, fresh)
    with pytest.raises(BatchStopped, match="score_reroll_limit"):
        budget.reserve(1, enter_id=22, reason="hard_filter")
    record.append("cleared", enter_id=22, guild_id=1, difficulty=1, frame=3, completed={1: 1, 2: 0})
    record.checkpoint(config.payload(), "ready", {1: 1, 2: 0}, {1: 0, 2: 0}, score_budget=budget.snapshot())
    ready = RunRecord.recover(tmp_path, Maps().binding, config.payload())
    restored = ScoreBudget(config, lambda: 10.)
    restored.attach(RunRecord(tmp_path, record.run_id, Maps().binding, resume=True), ready)
    assert (restored.tickets, restored.rerolls) == (2, 1)
    with pytest.raises(BatchStopped, match="score_reroll_limit"):
        restored.check_retry()
    restored.reserve(2)
    assert restored.tickets == 3


@pytest.mark.parametrize("case", ["guild", "bool", "unknown", "duplicate", "consumed", "settled", "pending"])
def test_only_unconsumed_matching_enter_can_be_charged(tmp_path, case):
    config, record, budget = start(tmp_path)
    key = budget.reserve(1)
    guild = 1
    if case == "guild":
        guild = 2
    elif case == "bool":
        guild = True
    elif case == "unknown":
        key = "e" * 32
    elif case == "duplicate":
        budget.retry_after_gateway(1, key)
    elif case == "consumed":
        budget.reserve(1)
    elif case == "settled":
        record.append("cleared", enter_id=22, guild_id=1, difficulty=1, frame=3, completed={1: 1, 2: 0})
    elif case == "pending":
        budget.reserve(1, enter_id=22, reason="hard_filter")
    before = record.path.read_bytes()
    with pytest.raises(BatchStopped, match="score_budget_unknown"):
        budget.retry_after_gateway(guild, key)
    assert record.path.read_bytes() == before


@pytest.mark.parametrize("opts", [dict(score_action="hint"), dict(score_max_rerolls=0)])
def test_gateway_retry_cannot_bypass_consent_or_zero_limit(tmp_path, opts):
    _, record, budget = start(tmp_path, **opts)
    key = budget.reserve(1)
    with pytest.raises(BatchStopped, match="score_reroll_limit"):
        budget.retry_after_gateway(1, key)
    assert [r["stage"] for r in read(record)] == ["started", "score_ticket"]


@pytest.mark.parametrize("fault", ["different_entry", "different_guild", "bad_count", "used_twice", "retired",
                                   "reused_oid", "wrong_next_guild", "missing_next", "bool_guild", "out_of_order"])
def test_replay_rejects_unpaired_gateway_retries(tmp_path, fault):
    config, record, budget = start(tmp_path)
    key = budget.reserve(1)
    budget.retry_after_gateway(1, key)
    budget.reserve(1)
    saved = budget.snapshot()
    rows = read(record)
    retry, fresh = rows[2:4]
    if fault == "different_entry":
        retry["operation_id"] = "d" * 32
    elif fault == "different_guild":
        retry["guild_id"] = 2
    elif fault == "bad_count":
        retry["rerolls"] = 0
    elif fault == "used_twice":
        rows.insert(3, dict(retry, rerolls=2))
        fresh["rerolls"] = saved["rerolls"] = 2
    elif fault == "retired":
        retry["enter_id"] = 23
    elif fault == "reused_oid":
        fresh["operation_id"] = key
    elif fault == "wrong_next_guild":
        fresh["guild_id"] = 2
    elif fault == "missing_next":
        del rows[-1]
        saved["tickets"] = 1
    elif fault == "bool_guild":
        retry["guild_id"] = True
    elif fault == "out_of_order":
        rows[1], rows[2] = rows[2], rows[1]
    record.path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(BatchStopped, match="score_budget_unknown"):
        ScoreBudget(config, lambda: 0.).attach(record, dict(score_budget=saved))
