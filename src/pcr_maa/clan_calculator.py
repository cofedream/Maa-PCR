"""Estimate trial priorities with the optional local PCRCalculator process."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from .clan_calculator_inputs import battle_request
from .clan_calculator_master import open_master, resolve_target
from .clan_calculator_runtime import run_batch, verify_install
from .i18n import t


MAX_INPUT = 32 * 1024 * 1024
# Bump when a different engine, resource policy, or response interpretation is used.
ESTIMATE_FORMAT = "pcr-calculator-2.11.0/jp10067700-10066500/v1"


def _json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _stamp(value):
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _no_score(reason):
    return {"damage": None, "reason": reason}


def _cached(directory, key):
    try:
        with (directory / (key + ".json")).open("rb") as handle:
            data = handle.read(4097)
        if len(data) > 4096:
            return None
        entry = json.loads(data)
        value = entry["value"]
        if (entry["key"] == key and hmac.compare_digest(entry["digest"], _stamp([key, value]))
                and type(value["damage"]) is int and value["damage"] >= 0
                and value["outcome"] in (0, 1, 2)):
            return value
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _save(directory, key, value):
    # A completed calculation is still useful if the user cannot write the cache.
    path = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".estimate-", delete=False) as file:
            path = Path(file.name)
            file.write(_json_bytes({"key": key, "value": value, "digest": _stamp([key, value])}))
        os.replace(path, directory / (key + ".json"))
    except OSError:
        pass
    finally:
        if path is not None and path.exists():
            try:
                path.unlink()
            except OSError:
                pass


def _sample(request, reply):
    if not isinstance(reply, dict) or reply.get("Success") is not True:
        raise ValueError("计算器未能完成这场战斗。首次加载素材后可以重新试算。")
    once = reply.get("OnceResult")
    if not isinstance(once, dict):
        raise ValueError("计算器没有返回单场结算。")
    expected = [row["unitId"] for row in request["PlayerList"]]
    enemies = reply.get("EnemyList")
    units = reply.get("PlayerList")
    damage = once.get("currentDamage")
    result = reply.get("Result")
    if (type(result) is not int or result not in (0, 1, 2) or once.get("BattleResult") != result
            or type(damage) is not int or not 0 <= damage < 2**63
            or (reply.get("Stats") or {}).get("TotalDamage") != damage
            or type(reply.get("BattleFrames")) is not int or reply["BattleFrames"] <= 0
            or reply.get("CurrentSeed") != request["Settings"]["RandomSeed"]
            or once.get("randomSeed") != reply["CurrentSeed"]
            or type(units) is not list or len(units) != 5
            or [u.get("unitId") for u in units if isinstance(u, dict)] != expected
            or type(enemies) is not list or not enemies or not isinstance(enemies[0], dict)
            or enemies[0].get("enemyid") != request["GuildEnemyList"][0]):
        raise ValueError("计算器的 Boss、队伍或结算与本次请求不符。")
    return {"damage": damage, "outcome": result}


def _score(sample, limitations):
    outcome = {0: t('pcr.clan.calculator.score.outcome'), 1: t('pcr.clan.calculator.score.outcome_3'), 2: t('pcr.clan.calculator.score.outcome_2')}[sample["outcome"]]
    explanation = t('pcr.clan.calculator.score.explanation', outcome)
    if limitations:
        explanation += limitations
    return {"damage": sample["damage"], "reason": explanation}


def _estimate(executable, cache_dir, root, snapshot, jobs):
    deadline = time.monotonic() + 410
    version = snapshot.get("content_version")
    if snapshot.get("server") != "cn-bilibili" or type(version) is not str or not re.fullmatch(r"[0-9]{12}", version):
        raise ValueError("请先选择带有国服内容版本的角色资料。")
    verify_install(executable)
    directory = cache_dir / "estimates"
    output, pending = {}, {}
    with open_master(root, version) as master:
        for name, job in jobs.items():
            if time.monotonic() >= deadline:
                output[name] = _no_score(t('pcr.clan.calculator.estimate'))
                continue
            try:
                enemy = resolve_target(master.path, job)
                request, limitations = battle_request(master.path, snapshot, job, enemy)
                key = _stamp([ESTIMATE_FORMAT, version, master.sha256, request])
                hit = _cached(directory, key)
                if hit is not None:
                    output[name] = _score(hit, limitations)
                else:
                    pending.setdefault(key, (request, []))[1].append((name, limitations))
            except (ValueError, KeyError, TypeError) as error:
                output[name] = _no_score(str(error) if isinstance(error, ValueError) else t('pcr.clan.calculator.estimate_2'))
    keys = list(pending)
    for offset in range(0, len(keys), 32):
        chunk = keys[offset:offset + 32]
        remaining = deadline - time.monotonic()
        try:
            if remaining < 1:
                raise TimeoutError("计算超时，已完成的结果可在下次排刀继续使用。")
            responses = run_batch(executable, cache_dir, version, [pending[k][0] for k in chunk],
                                  timeout=remaining)
            if not isinstance(responses, list) or len(responses) != len(chunk):
                raise ValueError("计算器返回的作业数与请求不符。")
        except (OSError, RuntimeError, ValueError) as error:
            for k in keys[offset:]:
                for name, _ in pending[k][1]:
                    output[name] = _no_score(str(error))
            break
        # On a cold start the engine can spend its 60-second battle watchdog loading
        # bundles, return Success=false, and retain the files for the next attempt.
        retry = [i for i, row in enumerate(responses) if isinstance(row, dict)
                 and row.get("Success") is False and "StartByServer" in str(row.get("Message", ""))]
        remaining = deadline - time.monotonic()
        if retry and remaining > 65:
            try:
                again = run_batch(executable, cache_dir, version, [pending[chunk[i]][0] for i in retry],
                                  timeout=remaining)
                if len(again) == len(retry):
                    for i, replacement in zip(retry, again):
                        responses[i] = replacement
            except (OSError, RuntimeError, ValueError):
                pass  # Keep the original business failures in their own rows.
        for k, response in zip(chunk, responses):
            request, labels = pending[k]
            try:
                sample = _sample(request, response)
            except (ValueError, TypeError, AttributeError) as error:
                for name, _ in labels:
                    output[name] = _no_score(str(error) if isinstance(error, ValueError) else t('pcr.clan.calculator.estimate_3'))
                continue
            _save(directory, k, sample)
            for name, limitations in labels:
                output[name] = _score(sample, limitations)
    return output


def evaluate(message):
    if not isinstance(message, dict):
        raise ValueError("计算器请求格式无效。")
    jobs = message.get("jobs", {})
    if type(jobs) is not dict or not all(isinstance(k, str) and k for k in jobs):
        raise ValueError("计算器作业列表格式无效。")
    checking = message.get("check_install") is True
    try:
        path = Path(message["executable"])
        if checking:
            verify_install(path)
            return {"ok": True, "reason": t('pcr.clan.calculator.evaluate')}
        if not jobs:
            return {"results": {}}
        if type(message.get("snapshot")) is not dict:
            raise ValueError("角色快照无效，请重新选择本号资料。")
        results = _estimate(path, Path(message["cache_dir"]), Path(message["product_root"]),
                            message["snapshot"], jobs)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
        reason = str(error)
        if isinstance(error, (KeyError, TypeError)):
            reason = t('pcr.clan.calculator.evaluate.reason')
        if checking:
            return {"ok": False, "reason": reason}
        results = {name: _no_score(reason) for name in jobs}
    return {"results": results}


def main():
    try:
        raw = sys.stdin.buffer.readline(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError("候选输入超过 32 MiB，请减少本次候选数。")
        value = evaluate(json.loads(raw))
    except (ValueError, OSError) as error:
        value = {"ok": False, "reason": str(error)}
    sys.stdout.buffer.write(_json_bytes(value) + b"\n")


if __name__ == "__main__":
    main()
