"""Wire format for the local Labyrinth decision service. Inputs come from confirmed game state."""


class DecisionPayloadError(ValueError):
    """The observed state or the returned recommendation is not usable."""


_INT_MAX = 2**31 - 1
_CHOICE_IDS = {"unit_choice": "unit_id", "relic_choice": "relic_id", "ticket_choice": "ticket_id"}


def _integer(value, name, minimum=0, maximum=_INT_MAX):
    if type(value) is not int or not minimum <= value <= maximum:
        raise DecisionPayloadError(f"invalid {name}")
    return value


def _object(value, name):
    if type(value) is not dict:
        raise DecisionPayloadError(f"invalid {name}")
    return value


def _array(value, name, minimum=0, maximum=None):
    if type(value) is not list or len(value) < minimum or (maximum is not None and len(value) > maximum):
        raise DecisionPayloadError(f"invalid {name}")
    return value


def _unique(values, name):
    if len(values) != len(set(values)):
        raise DecisionPayloadError(f"duplicate {name}")
    return values


def _ids(value, name, *, distinct=True):
    ids = [_integer(item, name, 1) for item in _array(value, name)]
    return _unique(ids, name) if distinct else ids


def _fields(source, *, positive=(), nonnegative=()):
    _object(source, "record")
    result = {name: _integer(source.get(name), name, 1) for name in positive}
    result.update((name, _integer(source.get(name), name)) for name in nonnegative)
    return result


def _bool(value, name):
    if type(value) is not bool:
        raise DecisionPayloadError(f"invalid {name}")
    return value


def _request_id(value):
    if type(value) is not str or not value.strip():
        raise DecisionPayloadError("missing request_id")
    return value


def _choices(kind, observed):
    unit = kind == "unit_choice"
    key = _CHOICE_IDS[kind]
    fields = ("choice_num", key) if unit else ("choice_num", key, "count")
    choices = [_fields(row, positive=fields) for row in _array(observed.get("choices"), "choices", 1)]
    _unique([row["choice_num"] for row in choices], "choice_num")
    if unit and len(choices) != 3:
        raise DecisionPayloadError("unit_choice needs three candidates")
    result = {"choices": choices}
    if unit and "boss_quest_ids" in observed:
        ids = _ids(observed["boss_quest_ids"], "boss_quest_ids")
        result["boss_quest_ids"] = _array(ids, "boss_quest_ids", maximum=10)
    if unit and "future_ex_regions" in observed:
        regions = _ids(observed["future_ex_regions"], "future_ex_regions")
        result["future_ex_regions"] = [_integer(region, "future_ex_regions", 1, 5) for region in regions]
    return result


def _route(observed, request):
    if observed.get("map_complete") is not True:
        raise DecisionPayloadError("path needs a complete current-region map")
    _integer(request["region"], "region", 1, 5)
    for key in ("enter_id", "difficulty", "block_id"):
        _integer(request[key], key, 1)
    blocks = {}
    for row in _array(observed.get("map"), "map", 1, 1024):
        block = _fields(row, positive=("block_id", "column", "region"))
        uid = block["block_id"]
        if block["region"] != request["region"] or uid in blocks:
            raise DecisionPayloadError("ambiguous current-region map")
        block["block_type"] = _integer(row.get("block_type"), "block_type", -1, 8)
        block["next_block_ids"] = _ids(row.get("next_block_ids"), "next_block_ids")
        block["cleared"] = _bool(row.get("cleared"), "cleared")
        if "boss_unit_ids" in row:
            block["boss_unit_ids"] = _ids(row["boss_unit_ids"], "boss_unit_ids", distinct=False)
        blocks[uid] = block
    if request["block_id"] not in blocks or not blocks[request["block_id"]]["cleared"]:
        raise DecisionPayloadError("current completed block missing")
    for block in blocks.values():
        if any(uid not in blocks for uid in block["next_block_ids"]):
            raise DecisionPayloadError("incomplete map edges")
    return {"map": list(blocks.values())}


def _shop(observed):
    result = _fields(observed, nonnegative=("reset_count", "refresh_cost", "reset_limit"))
    items = []
    for row in _array(observed.get("items"), "items", maximum=9):
        item = _fields(row, positive=("lineup_id", "reward_id", "count"), nonnegative=("reward_type", "price", "sold"))
        item["availability"] = _integer(row.get("availability"), "availability", -1)
        items.append(item)
    _unique([row["lineup_id"] for row in items], "lineup_id")
    result["items"] = items
    return result


def _parties(value):
    parties = [_ids(party, "party") for party in _array(value, "parties", maximum=3)]
    for party in parties:
        _array(party, "party", maximum=5)
    _unique([uid for party in parties for uid in party], "party member")
    return parties


def _team(observed):
    result = _fields(observed, positive=("quest_id", "party_count"))
    if result["party_count"] not in (1, 3):
        raise DecisionPayloadError("invalid party_count")
    attempts = []
    for row in _array(observed.get("past_attempts"), "past_attempts"):
        _object(row, "past_attempt")
        outcome = row.get("outcome")
        if outcome not in ("unknown", "defeat", "victory"):
            raise DecisionPayloadError("invalid attempt outcome")
        attempts.append({"parties": _parties(row.get("parties")), "outcome": outcome})
    result["past_attempts"] = attempts
    if "existing_parties" in observed:
        result["existing_parties"] = _parties(observed["existing_parties"])
    if "unit_npc_flags" in observed:
        flags = []
        for row in _array(observed["unit_npc_flags"], "unit_npc_flags"):
            flag = _fields(row, positive=("unit_id",))
            flag["is_npc"] = _bool(row.get("is_npc"), "is_npc")
            flags.append(flag)
        _unique([flag["unit_id"] for flag in flags], "unit_npc_flags")
        result["unit_npc_flags"] = flags
    return result


def build_request(kind, common, observed, request_id):
    """Build only the decision inputs. Unknown values must not be supplied as zeros or empty lists."""
    _object(observed, "observed")
    if type(kind) is not str:
        raise DecisionPayloadError("invalid decision kind")
    request = {"protocol_version": 1, "request_id": _request_id(request_id), "kind": kind}
    request.update(_fields(common, nonnegative=("enter_id", "region", "block_id", "difficulty", "gold")))
    request["owned_unit_ids"] = _ids(common.get("owned_unit_ids"), "owned_unit_ids")
    request["owned_relic_ids"] = _ids(common.get("owned_relic_ids"), "owned_relic_ids", distinct=False)
    if kind in _CHOICE_IDS:
        request.update(_choices(kind, observed))
    elif kind == "select_ticket":
        request.update(_fields(observed, positive=("ticket_id", "select_count")))
        candidates = _ids(observed.get("candidate_unit_ids"), "candidate_unit_ids")
        if len(candidates) < request["select_count"]:
            raise DecisionPayloadError("incomplete ticket candidates")
        request["candidate_unit_ids"] = candidates
    elif kind == "path":
        request.update(_route(observed, request))
    elif kind == "shop":
        request.update(_shop(observed))
    elif kind == "team":
        request.update(_team(observed))
    elif kind == "event":
        request.update(_fields(observed, positive=("event_id",)))
        options = [_fields(row, positive=("choice_num", "choice_id"),
                           nonnegative=("condition_type", "condition_value", "unit_id"))
                   for row in _array(observed.get("options"), "options", 1)]
        _unique([row["choice_num"] for row in options], "choice_num")
        request["options"] = options
    else:
        raise DecisionPayloadError("unsupported decision kind")
    return request


def _shop_action(request, response, reserve):
    buy = _ids(response.get("buy_lineup_ids"), "buy_lineup_ids")
    after = response.get("after")
    if after not in ("close", "refresh"):
        raise DecisionPayloadError("invalid shop follow-up")
    items = {row["lineup_id"]: row for row in request["items"]}
    total = 0
    for uid in buy:
        item = items.get(uid)
        if not item or item["sold"] != 0 or item["availability"] != 1 or item["reward_type"] not in (25, 26):
            raise DecisionPayloadError("purchase is not an available reward")
        total += item["price"]
    if total > request["gold"]:
        raise DecisionPayloadError("purchase exceeds observed balance")
    if buy:
        # The Owner buys one item and reads back the changed shop before planning again.
        return {"action": "buy", "lineup_id": buy[0]}
    if (after == "refresh" and request["reset_count"] < request["reset_limit"]
            and request["gold"] - request["refresh_cost"] >= reserve):
        return {"action": "refresh"}
    return {"action": "close"}


def verify_response(request, response, *, refresh_min_balance=0):
    """Bind the suggestion to its observation. The Owner verifies the game screen again before input."""
    _object(response, "response")
    request_id = _request_id(request.get("request_id"))
    if response.get("request_id") != request_id:
        raise DecisionPayloadError("stale decision response")
    kind = request["kind"]
    action = response.get("action")
    result = {"request_id": request_id, "action": action}
    if action == "noop":
        return result
    if action == "select" and (kind in _CHOICE_IDS or kind == "event"):
        choice = _integer(response.get("choice_num"), "choice_num", 1)
        key = "options" if kind == "event" else "choices"
        row = next((row for row in request[key] if row["choice_num"] == choice), None)
        if row is None:
            raise DecisionPayloadError("selection is not visible")
        if kind == "event" and not (row["condition_type"] == 0 or
                row["condition_type"] == 1 and request["gold"] >= row["condition_value"]):
            raise DecisionPayloadError("event condition not satisfied")
        result["choice_num"] = choice
    elif action == "select" and kind == "select_ticket":
        units = _ids(response.get("unit_ids"), "unit_ids")
        if len(units) != request["select_count"] or not set(units) <= set(request["candidate_unit_ids"]):
            raise DecisionPayloadError("invalid ticket selection")
        result["unit_ids"] = units
    elif action == "move" and kind == "path":
        uid = _integer(response.get("next_block_id"), "next_block_id", 1)
        blocks = {row["block_id"]: row for row in request["map"]}
        if uid not in blocks[request["block_id"]]["next_block_ids"] or blocks[uid]["cleared"]:
            raise DecisionPayloadError("selected block is not a reachable uncompleted neighbour")
        result["next_block_id"] = uid
    elif action == "shop_plan" and kind == "shop":
        result.update(_shop_action(request, response, _integer(refresh_min_balance, "refresh_min_balance")))
    elif action == "team" and kind == "team":
        parties = _parties(response.get("parties"))
        minimum = request["party_count"] if request["region"] == 5 else 1
        _array(parties, "suggested parties", minimum, request["party_count"])
        owned = set(request["owned_unit_ids"])
        if any(not party or not set(party) <= owned for party in parties):
            raise DecisionPayloadError("invalid suggested party")
        result["parties"] = parties
    elif action in ("manual", "retry_run") and kind == "team":
        result["action"] = "manual"
    else:
        raise DecisionPayloadError("unexpected decision action")
    return result
