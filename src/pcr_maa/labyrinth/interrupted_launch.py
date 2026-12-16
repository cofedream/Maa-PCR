"""Prove a display handoff stopped after launch and before the first client page input."""
from dataclasses import dataclass
import json
import re

from .batch import BatchStopped
from .launch_command import launch_command, launch_component
from .servers import get_server


@dataclass(frozen=True)
class InterruptedLaunch:
    enter_id: int
    guild_id: int
    difficulty: int
    creation_id: str
    launch_id: str

    def matches(self, value):
        return all(type(value.get(k)) is int and value[k] == getattr(self, k)
                   for k in ('enter_id', 'guild_id', 'difficulty'))

    def fields(self):
        return dict(previous_creation_id=self.creation_id, previous_launch_id=self.launch_id)


def _stopped_at_display(directory, binding, settings):
    path = directory / 'batch-checkpoint.json'
    state = json.loads(path.read_bytes())
    uid = state['run_id']
    counts = {str(g['guild_id']):0 for g in settings['goals']}
    if (type(uid) is not str or not re.fullmatch('[0-9a-f]{32}', uid)
            or state['version'] != 1 or state['stage'] != 'finished'
            or state['binding'] != binding or state['settings'] != settings
            or state['completed'] != counts or state['failed'] != counts):
        return False
    with (directory / 'runs' / uid / 'events.jsonl').open(encoding='utf-8') as stream:
        first, error, final = (json.loads(line) for line in stream)
    return (all(x['version'] == 1 and x['binding'] == binding and x['run_id'] == uid
                for x in (first, error, final))
            and first['stage'] == 'started' and first['settings'] == settings
            and error['stage'] == 'adapter_error' and error['error_type'] == 'BatchStopped'
            and any(f['file'] == 'owned_runtime.py' and f['function'] == '_bind_launched_client'
                    for f in error['frames'])
            and final['stage'] == 'finished' and final['batch_complete'] is False
            and final['completed'] == counts
            and final['outcome'] in ('screen_display_focus_unknown', 'screen_display_activity_unknown'))


def _settled(intent, event, operation, binding):
    proof = event['result']
    oid = intent['operation_id']
    return (type(oid) is str and re.fullmatch('[0-9a-f]{32}', oid)
            and intent['state'] == 'in_flight' and event['state'] == 'settled'
            and intent['operation'] == operation and proof['operation_id'] == oid
            and all(event[k] == v for k, v in intent.items() if k != 'state')
            and intent['binding'] == proof['binding'] == binding and proof['verified'] is True
            and type(proof['frame']) is int and proof['frame'] > 0)


def interrupted_launch(journal, binding, top, settings):
    """Called under the journal lock only for an explicitly preserved active run."""
    from .game_port import require_restart_ack

    last = journal.last_event()
    if not last or last.get('operation') != 'client_start_after_protocol':
        return None
    try:
        target = binding.payload()
        if not _stopped_at_display(journal.directory, target, settings):
            return None
        rows = journal.recent_events(6)
        ops = ('enter', 'client_stop_after_protocol', 'client_start_after_protocol')
        if (len(rows) != 6 or len({r['operation_id'] for r in rows[::2]}) != 3
                or not all(_settled(*rows[i:i+2], op, target) for i, op in zip((0, 2, 4), ops))):
            return None
        created, stopped, started = (r['result'] for r in rows[1::2])
        launch = InterruptedLaunch(top['enter_id'], settings['goals'][0]['guild_id'],
                                   settings['difficulty'], created['operation_id'], started['operation_id'])
        if (not launch.matches(top) or not launch.matches(created) or created['source'] != 'protocol'
                or rows[0]['guild_id'] != launch.guild_id or rows[0]['difficulty'] != launch.difficulty
                or not created['frame'] < stopped['frame'] < started['frame']):
            return None
        package = get_server('cn-bilibili').package
        component = launch_component(started['component'], package)
        if not component or component != started['component']:
            return None
        fields = dict(source='maa', enter_id=launch.enter_id, protocol_enter_id=launch.enter_id,
                      creation_operation_id=launch.creation_id, package=package, component=component)
        for op, row, proof in (('stop', rows[2], stopped), ('start', rows[4], started)):
            if (any(row[k] != v or proof[k] != v for k, v in fields.items())
                    or proof[op+'_app_action_verified'] is not True or proof['client_ready_verified'] is not False
                    or proof['native'] != proof['input_native']):
                return None
        require_restart_ack(stopped['native'], package=package)
        require_restart_ack(started['native'], command=launch_command(component))
        return launch
    except (KeyError, IndexError, OSError, TypeError, ValueError, BatchStopped):
        # Missing, malformed, stale, or unrelated history grants no authority.
        return None

