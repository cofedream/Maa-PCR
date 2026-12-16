"""Append-only, parent-pinned navigation abort proof; never execution permission."""
import argparse
import json
from pathlib import Path
import re

from .onekey_history import path_in, require
from .onekey_reconcile import (LegacyAdbTrace, NAVIGATION, ProofKind, decode, native_tasks, navigation_detail,
                               read, same_detail, sha, verify_action_receipt)
from .preset_execution import Journal

DISPOSITION = 'verified_navigation_abort_v1'
LEDGER = Path('.runtime/schedule-onekey-work/ledger')


def verify_native(log, receipts, game_day, native_uuid):
    """Complete sequential task/action proof, not a search for absent Clicks."""
    # v5.13 text OnEventNotify stream, with process boundaries, not filtered events.
    text = log.decode('utf-8')
    require(log.endswith(b'\n') and text.count('[Logger] MAA Process Start') >= 1
            and text.count('[Logger] Close log') == 1, 'incomplete_log_envelope')
    require(text.rindex('MAA Process Start') < text.index('!!!OnEventNotify!!!')
            < text.rindex('!!!OnEventNotify!!!') < text.index('[Logger] Close log'),
            'incomplete_log_envelope')
    tasks = native_tasks(text, game_day, native_uuid, len(receipts), ProofKind.NAVIGATION)
    states = []
    for task, receipt in zip(tasks, receipts):
        native, entry = receipt['native'], receipt['entry']
        require(type(native.get('task_id')) is int and task['start']['entry'] == entry
                and task['start']['task_id'] == native['task_id']
                and native.get('native_ok') is True, 'task_receipt_binding')
        actual = [name for name, _ in task['actions']]
        if entry == 'OneKeyExecRead':
            names = ['OneKeyExecRead', 'OneKeyExecSnapshot']
        else:
            require(entry.startswith('OneKeyDo_') and entry[9:] in NAVIGATION,
                    'consumer_or_unknown_task')
            target = entry.replace('Do_', 'Input_')
            sent = target in actual
            names = [entry, target] if sent else [entry, '', 'OneKeyStop']
            states.append('completed' if sent else 'not_started')
            guards = [(n,p) for n,p in task['guards'].values() if n.startswith('OneKeyInput_')]
            require(guards and all(n == target and p == ('Succeeded' if sent else 'Failed')
                    for n,p in guards) and (not sent or len(guards) == 1), 'guard_boundary_unproven')
        verify_action_receipt(native, actual, names, 'receipt_action_order', 'failed_guard_receipt_invalid')
    return states


def events(data):
    lines = data.splitlines(keepends=True)
    require(lines and all(line.endswith(b'\n') for line in lines), 'torn_or_empty_journal')
    result = [decode(line) for line in lines]
    require(all(isinstance(e, dict) and (e.get('state') ==
                ('in_flight' if i % 2 == 0 else 'settled')
                or i % 2 and e.get('state') == 'historical_unknown'
                and e.get('operation') == 'schedule_onekey') for i,e in enumerate(result)),
            'invalid_journal_sequence')
    return result


def verify_dispatches(log, device):
    """v5.13 ADB command backend only; every process launch is accounted for.

    Other backends are unsupported, not treated as zero input. Coordinates use
    Maa's positive half-up scaling from normalized 1280x720 to logged raw size.
    """
    active, launched = None, False
    trace = LegacyAdbTrace(device, backend_error='unsupported_native_backend',
                           size_error='raw_resolution_changed_or_unsupported')
    inputs = 0
    for line in log.decode('utf-8').splitlines():
        if not line:
            continue
        command = trace.input_command(line)
        if '!!!OnEventNotify!!!' in line:
            match = re.search(r'\[msg=([^\]]+)\] \[details=(\{.*\})\]\s*$', line)
            msg, body = match.groups()
            d = decode(body)
            if msg == 'Node.Action.Starting':
                active, launched = d['name'], False
            elif msg == 'Node.Action.Succeeded':
                require(not active.startswith('OneKeyInput_') or launched, 'missing_input_dispatch')
                active = None
        if command is None:
            continue
        require(active is not None and active.startswith('OneKeyInput_') and not launched and trace.size,
                'unknown_or_unbound_dispatch')
        trace.verify_input(command, navigation_detail(active))
        inputs += 1
        launched = True
    require(trace.verified, 'native_backend_unverified')
    return inputs


class Evidence:
    """Read-only byte snapshot; recheck all inspected files before returning/appending."""
    def __init__(self, root):
        require('..' not in root.parts and root.resolve() == root, 'linked_or_noncanonical_project')
        path_in(root, root)
        self.root, self.files = root, {}

    def read(self, path):
        path = path_in(self.root, path)
        data = read(self.root, path)
        require(path not in self.files or self.files[path] == data, 'evidence_changed')
        self.files[path] = data
        return data

    def ref(self, ref):
        require(isinstance(ref, dict) and set(ref) == {'path','sha256'}, 'invalid_file_reference')
        data = self.read(ref['path'])
        require(sha(data) == ref['sha256'], 'evidence_sha_mismatch')
        return data

    def recheck(self):
        for path, data in self.files.items():
            require(read(self.root, path) == data, 'evidence_changed')


def terminal(parent, operation, manifest_path, pin):
    return dict(state='settled', operation=operation, intent_id=parent['intent_id'],
        game_day=parent['game_day'], device=parent['device'], disposition=DISPOSITION,
        outcome='aborted_before_consumer', settlement_verified=False, consumer_input_sent=False,
        grants_execution_permission=False,
        reconciliation=dict(manifest=manifest_path, manifest_sha256=pin))


def verify_bundle(evidence, manifest_path, pin, root_data):
    root = evidence.root
    manifest_path = str(path_in(root, manifest_path).relative_to(root))
    bundle_bytes = evidence.read(manifest_path)
    require(sha(bundle_bytes) == pin, 'manifest_sha_mismatch')
    bundle = decode(bundle_bytes)
    require(bundle.get('version') == 1 and bundle.get('kind') == 'navigation_abort', 'manifest_format')
    approval = bundle['approval']
    require(approval.get('authority') == 'parent' and approval.get('approved') is True
            and approval.get('scope') == 'append_navigation_abort_only', 'parent_approval_required')
    require(bool(evidence.ref(approval['evidence'])), 'empty_parent_approval')
    binding = bundle['binding']
    intent = binding['intent_id']
    require(isinstance(intent, str) and re.fullmatch('[0-9a-f]{32}', intent), 'invalid_intent')
    action_path = root/LEDGER/'actions'/intent/'transactions.jsonl'
    action_data = evidence.read(action_path)
    prefixes = []
    for key, data in (('root_prefix', root_data), ('action_prefix', action_data)):
        spec = bundle[key]
        size = spec['size']
        require(type(size) is int and 0 < size <= len(data)
                and sha(data[:size]) == spec['sha256'], 'prefix_sha_mismatch')
        prefix = events(data[:size])
        require(len(prefix) % 2 == 1, 'prefix_not_in_flight')
        prefixes.append(prefix)
    roots, actions = prefixes
    parent = roots[-1]
    require(parent.get('operation') == 'schedule_onekey' and parent.get('intent_id') == intent
            and parent.get('device') == binding['device'] and parent.get('game_day') == binding['game_day'],
            'intent_device_day_binding')
    device = binding['device']
    require(isinstance(device, dict) and set(device) == {'serial','input_display','screenshot_display'}
            and isinstance(device['serial'], str) and device['serial']
            and type(device['input_display']) is int and device['input_display'] >= 0
            and isinstance(device['screenshot_display'], str) and device['screenshot_display'],
            'invalid_device_binding')
    # Maa's legacy ADB UUID removes punctuation from the serial. Physical display
    # is bound by the pinned parent report, never inferred from this lossy UUID.
    require(binding['native_uuid'] == re.sub('[^a-zA-Z0-9]', '', device['serial']), 'native_uuid_binding')
    report_path = path_in(root, bundle['report']['path'])
    log_path = path_in(root, bundle['native_log']['path'])
    require(report_path.parent.name == binding['run_id'] and log_path.is_relative_to(report_path.parent),
            'run_binding')
    report = decode(evidence.ref(bundle['report']))
    require(report.get('device') == device and report.get('game_day') == binding['game_day']
            and report.get('authorizations') == parent.get('authorizations')
            and report.get('outcome') == 'unknown'
            and all(report.get(k) is False for k in ('one_key_attempted','schedule_executed','daily_complete'))
            and all(k not in report or report[k] is False for k in
                    ('consumer_input_sent','consumption_sent','settlement_verified')),
            'report_binding_or_consumer')
    if 'navigation_context' in report:
        context = report['navigation_context']
        require(context.get('run_id') == intent and context.get('device') == device
                and context.get('game_day') == binding['game_day']
                and context.get('session_id') == binding['session_id'], 'report_context_binding')
    receipts = report['receipts']
    require(isinstance(receipts, list) and receipts and receipts[0]['entry'] == 'OneKeyExecRead',
            'missing_initial_read')
    log = evidence.ref(bundle['native_log'])
    states = verify_native(log, receipts, binding['game_day'], binding['native_uuid'])
    require(verify_dispatches(log, device) == states.count('completed'), 'dispatch_coverage_mismatch')
    frames = {}
    for ref in bundle['frames']:
        p = path_in(root, ref['path'])
        require(p not in frames, 'duplicate_frame')
        frames[p] = sha(evidence.ref(ref))
    used, capture = set(), 0
    for receipt in receipts:
        reading = receipt['reading']
        p = path_in(root, reading['screenshot'])
        require(p.is_relative_to(report_path.parent) and p in frames
                and frames[p] == reading.get('image_sha256')
                and reading.get('session_id') == binding['session_id']
                and reading.get('acquisition') == 'current_tasker_capture'
                and type(reading.get('capture_index')) is int and reading['capture_index'] > capture
                and str(reading.get('captured_at')).startswith(binding['game_day']+'T'), 'frame_binding')
        capture = reading['capture_index']
        used.add(p)
    require(used == set(frames), 'frame_inventory_mismatch')
    def check_frame_refs(value):
        if isinstance(value, dict):
            if 'screenshot' in value:
                p = path_in(root, value['screenshot'])
                require(p in frames and frames[p] == value.get('image_sha256'), 'nested_frame_unverified')
            for child in value.values():
                check_frame_refs(child)
        elif isinstance(value, list):
            for child in value:
                check_frame_refs(child)
    check_frame_refs(report)
    for line in log.decode('utf-8').splitlines():
        if '!!!OnEventNotify!!!' in line:
            match = re.search(r'\[details=(\{.*\})\]\s*$', line)
            check_frame_refs(decode(match[1]))
    ops = [e['operation'] for e in actions[::2]]
    require(report.get('sent') == ops and len(ops) == len(states) and len(set(ops)) == len(ops),
            'action_receipt_coverage')
    cursor = 1
    for i, op in enumerate(ops):
        base = op.split(':')[0]
        require(base in NAVIGATION and re.fullmatch(r'[a-z_]+(?::[0-9]+)?', op), 'non_navigation_intent')
        before = receipts[cursor-1]['reading']
        require(cursor < len(receipts) and receipts[cursor]['entry'] == 'OneKeyDo_'+base
                and actions[2*i].get('image_sha256') == before['image_sha256'], 'action_intent_receipt_binding')
        source, target, _ = NAVIGATION[base]
        require(before.get('state') == source and before.get('reason') is None, 'navigation_source_unknown')
        if states[i] == 'completed':
            guard = receipts[cursor]['reading']
            require(guard.get('state') == source and guard.get('reason') is None,
                    'navigation_guard_page_unknown')
        for event in actions[2*i:2*i+2]:
            require(event.get('game_day') == binding['game_day'] and event.get('operation') == op
                    and not event.get('disposition'), 'action_binding')
            for key in ('device','intent_id','session_id'):
                require(key not in event or event[key] == binding[key], 'action_binding')
        cursor += 1
        if i < len(ops)-1:
            require(states[i] == 'completed' and cursor < len(receipts)
                    and receipts[cursor]['entry'] == 'OneKeyExecRead'
                    and actions[2*i+1].get('image_sha256') == receipts[cursor]['reading']['image_sha256']
                    and receipts[cursor]['reading'].get('state') == target
                    and receipts[cursor]['reading'].get('reason') is None,
                    'navigation_completion_missing')
            cursor += 1
    require(cursor == len(receipts), 'extra_receipt')
    require(report.get('reason') == 'input_unverified_no_retry:'+ops[-1], 'abort_boundary_unsupported')
    root_end = terminal(parent, 'schedule_onekey', manifest_path, pin)
    action_end = terminal(parent, ops[-1], manifest_path, pin)
    root_suffix = root_data[bundle['root_prefix']['size']:]
    action_suffix = action_data[bundle['action_prefix']['size']:]
    root_closed, action_closed = bool(root_suffix), bool(action_suffix)
    require(not root_closed or same_detail(events_terminal(root_suffix), root_end), 'invalid_root_terminal')
    require(not action_closed or same_detail(events_terminal(action_suffix), action_end), 'invalid_action_terminal')
    require(root_closed == action_closed, 'half_written_abort_no_resend')
    return dict(bundle=bundle, parent=parent, root_end=root_end, action_end=action_end,
                closed=root_closed, action_path=action_path, states=states)


def events_terminal(data):
    require(data.endswith(b'\n') and len(data.splitlines()) == 1, 'extra_or_torn_terminal')
    return decode(data)


def reconcile(*, root, manifest, expected_manifest_sha256, expected_root_sha256,
              expected_action_sha256, apply=False):
    result = dict(outcome='rejected', settlement_verified=False, consumer_input_sent=None,
                  grants_execution_permission=False, daily_complete=False)
    try:
        require(type(apply) is bool, 'explicit_boolean_apply_required')
        root = Path(root).absolute()
        ledger = Journal(root/LEDGER)
        def validate():
            evidence = Evidence(root)
            data = evidence.read(ledger.path)
            proof = verify_bundle(evidence, manifest, expected_manifest_sha256, data)
            require(proof['bundle']['root_prefix']['sha256'] == expected_root_sha256
                    and proof['bundle']['action_prefix']['sha256'] == expected_action_sha256,
                    'explicit_prefix_sha_required')
            from .onekey_history import navigation_history
            navigation_history(ledger, data, proof['parent']['game_day'], proof['parent']['device'],
                               evidence=evidence, pending=not proof['closed'])
            evidence.recheck()
            return evidence, proof
        evidence, proof = validate()
        if proof['closed']:
            result['outcome'] = 'already_aborted'
        elif not apply:
            result['outcome'] = 'eligible_navigation_abort'
        else:
            actions = Journal(proof['action_path'].parent)
            # Only apply may create locks. Existing paths must still be safe.
            for journal in (ledger, actions):
                lock = journal.directory/'transaction.lock'
                if lock.exists() or lock.is_symlink():
                    path_in(root, lock)
            with ledger.locked(), actions.locked():
                evidence, proof = validate()
                require(not proof['closed'], 'concurrent_abort')
                actions.append(proof['action_end'])
                # Recheck all original evidence except the intentionally appended child.
                evidence.files[actions.path] += encode(proof['action_end'])
                evidence.recheck()
                ledger.append(proof['root_end'])
                validate()
            result['outcome'] = 'aborted_before_consumer'
        result['navigation_input_states'] = proof['states']
        result['consumer_input_sent'] = False
    except (Exception, KeyboardInterrupt) as exc:
        result['reason'] = str(exc) or type(exc).__name__
    return result


def encode(event):
    return (json.dumps(event, ensure_ascii=False, separators=(',', ':'))+'\n').encode('utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--expected-manifest-sha256', required=True)
    parser.add_argument('--expected-root-sha256', required=True)
    parser.add_argument('--expected-action-sha256', required=True)
    parser.add_argument('--apply', action='store_true')
    result = reconcile(**vars(parser.parse_args(argv)))
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result['outcome'] == 'rejected' else 0


if __name__ == '__main__':
    raise SystemExit(main())
