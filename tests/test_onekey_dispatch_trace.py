"""Historical Maa v5.13 command logs. These tests never invoke ADB."""
import json

import pytest

from pcr_maa import navigation_abort, onekey_completed_reconcile, onekey_reconcile

DEVICE = dict(serial="127.0.0.1:16384", screenshot_display="8", input_display=8)
START = "[Px123] [MaaAdbControllerCreate] | enter [address=127.0.0.1:16384] [input_methods=1] [screencap_methods=2]"
RESOLUTION = "[Px123] Resolution changed [raw.cols=1920] [raw.rows=1080]"


def dispatch(*command):
    args = json.dumps(["-s", DEVICE["serial"], *command])
    return f"[Px123] [MaaNS::ChildPipeIOStream::ChildPipeIOStream] [args_={args}] [child_0]"


def evidence():
    return "\n".join((
        START, RESOLUTION,
        dispatch("get-state"), dispatch("shell", "cat"), dispatch("exec-out", "screencap -p -d 8"),
        '[Px123] !!!OnEventNotify!!! [msg=Node.Action.Starting] [details={"name":"OneKeyInput_enter"}]',
        dispatch("shell", "input -d 8 tap 1526 863"),
        '[Px123] !!!OnEventNotify!!! [msg=Node.Action.Succeeded] [details={}]',
        '[Px123] !!!OnEventNotify!!! [msg=Node.Action.Starting] [details={"name":"OneKeyInput_down"}]',
        dispatch("shell", "input -d 8 swipe 1001 750 1001 431 1000"),
        '[Px123] !!!OnEventNotify!!! [msg=Node.Action.Succeeded] [details={}]',
    ))


def test_both_native_details_use_half_up_scaling():
    assert navigation_abort.verify_dispatches(evidence().encode(), DEVICE) == 2


@pytest.mark.parametrize("old,new,failure", [
    ("input_methods=1", "input_methods=2", "unsupported_native_backend"),
    ("screencap_methods=2", "screencap_methods=4", "unsupported_native_backend"),
    ("[Px123] Resolution", "[Px124] Resolution", "multiple_native_processes"),
    (START, START+"\n"+START, "native_backend_unverified"),
    ("raw.rows=1080", "raw.rows=720", "raw_resolution_changed_or_unsupported"),
    (RESOLUTION, "[Px123] Resolution changed [raw.cols=0] [raw.rows=0]", "raw_resolution_changed_or_unsupported"),
    (RESOLUTION, RESOLUTION+"\n[Px123] Resolution changed [raw.cols=1280] [raw.rows=720]",
     "raw_resolution_changed_or_unsupported"),
    ('"127.0.0.1:16384"', '"other"', "dispatch_serial_mismatch"),
    ("tap 1526 863", "tap 1525 863", "dispatch_target_or_display_mismatch"),
    ("431 1000", "431 500", "dispatch_target_or_display_mismatch"),
    ("input -d 8", "input -d 7", "dispatch_target_or_display_mismatch"),
    ("screencap -p -d 8", "screencap -p -d 7", "unknown_or_unbound_dispatch"),
    (dispatch("shell", "input -d 8 tap 1526 863"), "", "missing_input_dispatch"),
])
def test_native_dispatch_proof_stays_device_and_action_bound(old, new, failure):
    log = evidence()
    assert old in log
    with pytest.raises(ValueError, match=failure):
        navigation_abort.verify_dispatches(log.replace(old, new, 1).encode(), DEVICE)


@pytest.mark.parametrize("module", [onekey_reconcile, onekey_completed_reconcile])
def test_nested_duplicate_keys_never_form_receipts(module):
    with pytest.raises(ValueError, match="duplicate_json_key"):
        module.decode(b'{"outer":{"paid":true,"paid":false}}')
