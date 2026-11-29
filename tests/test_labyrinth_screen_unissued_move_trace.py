"""An interrupted move is known to be unissued only for this exact SDK trace."""
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
from types import SimpleNamespace

import pytest


SITE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
APP = SITE / 'integration/lab/app'
GUI = Path('.runtime/player-logs/labyrinth/940f414074584a0eb9b87f900d77abfe')
OWNER = Path('.runtime/labyrinth-work/runs/cf601539e67b48dba76a175f53c865ca')
SDK = OWNER / 'native/maa/maafw.log'
CHECKPOINT = SITE / 'lab-onsite/audit/guild5-move-r200-private.json'
SOURCE = 'a0e98e80c0e4b9421753565c8cd02128cf04c72e40a1d4dfc45e23d6364de2a2'
MOVE = b'"task_id":200000363'


class CapturedRun(SimpleNamespace):
    def __repr__(self):
        return f'CapturedRun(revision={self.revision})'


@pytest.fixture
def original(tmp_path):
    if not (CHECKPOINT.is_file() and (APP / SDK).is_file() and (APP / GUI).is_dir()):
        pytest.skip('Private November 28 R200 checkpoint and matching original GUI/SDK logs unavailable')
    # Each case edits only its local copy of the evidence.
    shutil.copytree(APP / GUI, tmp_path / GUI)
    shutil.copytree(APP / OWNER, tmp_path / OWNER)
    row = json.loads(CHECKPOINT.read_text(encoding='utf-8'))
    store = CapturedRun(**row, saved_settings=deepcopy(row['settings']))
    return tmp_path, store


def _read(app, store):
    from pcr_maa.labyrinth.screen_unissued_move_trace import read_unissued_move

    return read_unissued_move(app, store, store.binding, checkpoint=lambda: None)


@pytest.mark.private_replay
def test_r200_failure_before_action_matches_the_exact_map_and_only_pending_move(original):
    app, store = original
    pending = deepcopy(store.pending)
    receipt = _read(app, store)
    assert receipt['source_frame'] == SOURCE == pending['before']['frame']
    assert receipt['target'] == 1 and receipt['map_read_id'] == 200000354
    assert receipt['task_id'] == 200000363 and receipt['reason'] == 'native_input_not_sent'
    assert receipt['operation_id'] == pending['id']
    assert store.pending == pending and store.revision == 200


@pytest.mark.private_replay
@pytest.mark.parametrize('mutation', ['wrong_target', 'different_frame', 'missing_failed',
                                      'own_action_started', 'intervening_click', 'other_binding'])
def test_unlinked_or_incomplete_failed_move_cannot_be_cleared(original, mutation):
    from pcr_maa.labyrinth.screen_unissued_move_trace import read_unissued_move

    app, store = original
    path = app / SDK
    binding = dict(store.binding)
    if mutation == 'wrong_target':
        # A different reachable, identical-looking fork. Both are real normal nodes.
        store.pending['action']['target'] = 2
    elif mutation == 'different_frame':
        store.pending['before']['frame'] = 'a' * 64
        store.pending['before']['map']['frame_sha256'] = 'a' * 64
    elif mutation == 'other_binding':
        binding['account_id'] += 1
    else:
        rows = path.read_bytes().splitlines(keepends=True)
        end = next(i for i, line in enumerate(rows) if MOVE in line and b'[msg=Tasker.Task.Failed]' in line)
        if mutation == 'missing_failed':
            rows.pop(end)
        else:
            dispatch = next(line for line in rows if b'[msg=Node.Action.Starting]' in line)
            timestamp = rows[end].split(b']', 1)[0]
            if mutation == 'own_action_started':
                prefix = dispatch.split(b'[details=', 1)[0].split(b']', 1)[1]
                rows.insert(end, timestamp + b']' + prefix + b'[details={"action_id":500000201,'
                            b'"focus":null,"name":"LabyScreenMapMoveOnce","task_id":200000363}]\n')
            else:
                # Positive click from a distinct SDK task inside the supposed read-only interval.
                click = next(line for line in rows if b'[msg=Node.PipelineNode.Succeeded]' in line
                             and b'"action":"Click"' in line)
                click = re.sub(rb'"task_id":\d+', b'"task_id":200000365', click)
                rows.insert(end, timestamp + b']' + click.split(b']', 1)[1])
        path.write_bytes(b''.join(rows))
    result = read_unissued_move(app, store, binding, checkpoint=lambda: None)
    assert result is None
