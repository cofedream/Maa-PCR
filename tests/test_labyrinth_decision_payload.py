"""Offline contract between verified game observations and the local decision service."""

import pytest

from pcr_maa.labyrinth.decision_payload import (
    DecisionPayloadError,
    build_request,
    verify_response,
)


@pytest.fixture
def state():
    return {
        "enter_id": 17,
        "region": 3,
        "block_id": 30101,
        "difficulty": 5,
        "gold": 800,
        "owned_unit_ids": [102501, 130801, 110301, 107101, 107501],
        "owned_relic_ids": [],
    }


def request(kind, state, **observed):
    return build_request(kind, state, observed, "screen-17")


def response(action, **fields):
    return dict(request_id="screen-17", action=action, **fields)


def relics():
    return [dict(choice_num=i, relic_id=40000 + i, count=1) for i in (1, 2, 3)]


def shop(state, *, sold=0, availability=1, price=300, resets=0):
    item = dict(lineup_id=2, reward_type=26, reward_id=40002, count=1,
                price=price, sold=sold, availability=availability)
    return request("shop", state, items=[item], reset_count=resets, reset_limit=2, refresh_cost=600)


def region_map():
    return [
        dict(block_id=30101, region=3, column=1, block_type=1, cleared=True, next_block_ids=[30201]),
        dict(block_id=30201, region=3, column=2, block_type=2, cleared=False, next_block_ids=[30301]),
        dict(block_id=30301, region=3, column=3, block_type=8, cleared=False, next_block_ids=[]),
    ]


def test_known_empty_inventory_and_allowlisted_fields(state):
    choices = relics()
    choices[0]["screenshot"] = "private"
    private_state = dict(state, sdk_session="private", password="private")
    body = request("relic_choice", private_state, choices=choices, credential="private")
    assert body == dict(state, protocol_version=1, kind="relic_choice", request_id="screen-17", choices=relics())


@pytest.mark.parametrize(("key", "value"), [
    ("owned_unit_ids", None), ("owned_relic_ids", [None]),
    ("gold", True), ("gold", -1), ("block_id", "30101"),
])
def test_unknown_or_invalid_common_observations_rejected(state, key, value):
    with pytest.raises(DecisionPayloadError):
        request("relic_choice", dict(state, **{key: value}), choices=relics())


def test_missing_inventory_cannot_be_filled_with_an_empty_array(state):
    del state["owned_relic_ids"]
    with pytest.raises(DecisionPayloadError):
        request("relic_choice", state, choices=relics())


@pytest.mark.parametrize(("kind", "id_field"), [
    ("unit_choice", "unit_id"), ("relic_choice", "relic_id"), ("ticket_choice", "ticket_id"),
])
def test_choices_bound_to_the_visible_numbers(state, kind, id_field):
    choices = [dict(choice_num=i, **{id_field: 110000 + i}) for i in (1, 2, 3)]
    if kind != "unit_choice":
        for row in choices:
            row["count"] = 3
    body = request(kind, state, choices=choices)
    accepted = verify_response(body, response("select", choice_num=2))
    assert (accepted["request_id"], accepted["action"], accepted["choice_num"]) == ("screen-17", "select", 2)
    for invalid in (0, 4, True):
        with pytest.raises(DecisionPayloadError):
            verify_response(body, response("select", choice_num=invalid))
    choices[1]["choice_num"] = 1
    with pytest.raises(DecisionPayloadError):
        request(kind, state, choices=choices)


def test_delayed_or_unrelated_reply_never_reuses_a_selection(state):
    body = request("relic_choice", state, choices=relics())
    for reply in (dict(request_id="screen-16", action="select", choice_num=1), response("move", next_block_id=30201)):
        with pytest.raises(DecisionPayloadError):
            verify_response(body, reply)
    assert verify_response(body, response("noop"))["action"] == "noop"


def test_opening_ticket_uses_required_number_of_unique_visible_roles(state):
    visible = [103001, 104001, 105001]
    body = request("select_ticket", state, ticket_id=31001, select_count=2, candidate_unit_ids=visible)
    selected = verify_response(body, response("select", unit_ids=visible[:2]))
    assert selected["unit_ids"] == visible[:2]
    for ids in ([103001], [103001, 103001], [103001, 106001]):
        with pytest.raises(DecisionPayloadError):
            verify_response(body, response("select", unit_ids=ids))


def test_full_region_required_and_only_current_successor_may_be_chosen(state):
    blocks = region_map()
    with pytest.raises(DecisionPayloadError):
        request("path", state, map=blocks, map_complete=False)
    body = request("path", state, map=blocks, map_complete=True)
    assert "map_complete" not in body
    assert verify_response(body, response("move", next_block_id=30201))["next_block_id"] == 30201
    with pytest.raises(DecisionPayloadError):
        verify_response(body, response("move", next_block_id=30301))
    blocks[1]["cleared"] = True
    with pytest.raises(DecisionPayloadError):
        verify_response(request("path", state, map=blocks, map_complete=True), response("move", next_block_id=30201))


def test_shop_decision_returns_only_one_action_before_readback(state):
    reply = response("shop_plan", buy_lineup_ids=[2], after="refresh")
    action = verify_response(shop(state), reply, refresh_min_balance=750)
    assert action["action"] == "buy" and action["lineup_id"] == 2
    assert "after" not in action and "buy_lineup_ids" not in action


@pytest.mark.parametrize(("gold", "used", "action"), [(800, 0, "close"), (1100, 0, "refresh"), (1100, 2, "close")])
def test_shop_refresh_checks_quote_limit_and_balance_after_refresh(state, gold, used, action):
    body = shop(dict(state, gold=gold), resets=used)
    assert verify_response(body, response("shop_plan", buy_lineup_ids=[], after="refresh"),
                           refresh_min_balance=500)["action"] == action


@pytest.mark.parametrize("override", [dict(sold=1), dict(availability=0), dict(price=801)])
def test_shop_rejects_sold_disabled_or_unaffordable_item(state, override):
    with pytest.raises(DecisionPayloadError):
        verify_response(shop(state, **override), response("shop_plan", buy_lineup_ids=[2], after="close"))


def test_selected_event_must_meet_its_visible_condition(state):
    costs = [800, 801]
    options = [dict(choice_num=i, choice_id=22000+i, condition_type=1, condition_value=cost, unit_id=0)
               for i, cost in enumerate(costs, 1)]
    body = request("event", state, event_id=22, options=options)
    assert verify_response(body, response("select", choice_num=1))["choice_num"] == 1
    with pytest.raises(DecisionPayloadError):
        verify_response(body, response("select", choice_num=2))


def test_team_bound_to_owned_roster_and_restart_is_manual(state):
    party = state["owned_unit_ids"]
    body = request("team", state, quest_id=770312201, party_count=1, past_attempts=[])
    assert verify_response(body, response("team", parties=[party]))["parties"] == [party]
    for invalid in ([party[:4] + [party[0]]], [party[:4] + [999901]], [party, party]):
        with pytest.raises(DecisionPayloadError):
            verify_response(body, response("team", parties=invalid))
    for action in ("manual", "retry_run"):
        assert verify_response(body, response(action, defeat_count=5, max_retries=4))["action"] == "manual"
