"""Single-battle comparison for the verified LimingjieNN R3 bundle.

Tensor contract and file fingerprints:
https://github.com/Flysky701/LimingjieNN/tree/2fd05e149e3619721eaf29cc2920f5f55e08cb13/models/r3_v3_a128_b128_dist4_s45

No player, game connection or decision dispatch is involved. The training catalog
has its own account assumptions. Estimates do not carry damage across Boss teams.
"""
from collections import Counter
from contextvars import ContextVar
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import threading

import numpy as np

from .battle_difficulty import boss_matches, valid_area


RELEASE = 'r3_v3_a128_b128_dist4_s45'
_JSON_DIGESTS = {
    'manifest.json': '903851c7e99c86c22613bc1b2145665f09adefb3683710de5ed0ad4285257a93',
    'feature_pack.json': 'b8c6d76ae0278cd37daa24fd69bbf2ee7b987625af269642f6dda8b362c4b7de',
    'golden_io.json': '89f9a04e25dc772d22018e726aa0c068cae12c74c747a82248446f9522d2fb48',
}
SAMPLE_FIELDS = frozenset((
    'db_version', 'quest_id', 'area', 'difficulty', 'team_unit_ids', 'owned_unit_ids',
    'relic_ids', 'mark_stacks', 'alpha_rupee', 'revive_available',
))
_BRIDGE = ('roster_ctx', 'context_summary', 'env_tokens', 'env_mask')
_ORT_LOAD = threading.Lock()
_ACTIVE = ContextVar('labyrinth_onnx_attempt', default=None)


class EstimationError(ValueError):
    """A bounded diagnostic, safe to show without echoing the user's input."""


class InferenceAttempt:
    """Share cancellation across this worker's ORT calls, never across attempts or sessions."""

    def __init__(self):
        self._cancelled = threading.Event()
        self._options = None

    def run(self, function):
        token = _ACTIVE.set(self)
        try:
            return function()
        finally:
            _ACTIVE.reset(token)

    def cancel(self):
        self._cancelled.set()
        if self._options is not None:
            try:
                self._options.terminate = True
            except Exception:
                # The remaining calls still stop at the event check. Never return a late score.
                pass

    def check(self):
        if self._cancelled.is_set():
            raise EstimationError('model_timeout')

    def options(self):
        if self._options is None:
            import onnxruntime as ort
            self._options = ort.RunOptions()
        self.check()
        return self._options


def _read_verified(directory, name, expected):
    path = Path(directory) / name
    try:
        # is_file() can hide an access error as False. Never follow links or
        # other Windows reparse points when opening external model inputs.
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise EstimationError(f'missing_regular_file:{name}')
        limit = 8 * 1024 * 1024
        with path.open('rb') as stream:
            data = stream.read(limit + 1)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise EstimationError(f'missing_regular_file:{name}') from exc
    except OSError as exc:
        raise EstimationError(f'unreadable_file:{name}') from exc
    if len(data) > limit or hashlib.sha256(data).hexdigest() != expected:
        raise EstimationError(f'wrong_digest:{name}')
    return data


def _numbers(row, field, lower, upper, minimum, maximum):
    values = row[field]
    if (type(values) is not list or not minimum <= len(values) <= maximum
            or any(type(v) is not int or not lower <= v <= upper for v in values)):
        raise EstimationError(f'invalid:{field}')
    return values


def _counts(records, field, width):
    totals = Counter(row[field] for row in records)
    return [totals[i] for i in range(1, width + 1)]


def _relic_effects(relics, gold, owned):
    """Sum one inventory per batch. Apply each team's own front-unit defenses later."""
    effects = Counter()
    for relic in relics:
        for key in ('front_pdef_to_atk_mult', 'front_mdef_to_atk_mult', 'gold_scaling',
                    'owned_unit_scaling', 'element_bonus_amp'):
            effects[key] += relic[key]
    effects['gold_scaling'] *= gold
    effects['owned_unit_scaling'] *= owned
    return effects


def _team_features(team, roster_positions, effects):
    """Five slots are ordered by distance from the front, then unit ID."""
    count = len(team)
    positions = np.array([u['search_area_width'] for u in team])
    delta = positions[None, :] - positions[:, None]
    geometry = np.zeros((1, 5, 5, 3), np.float32)
    geometry[0, :count, :count] = np.stack(
        (delta / 1000, abs(delta) <= 300, abs(delta) <= 400), axis=2)
    talents = _counts(team, 'talent_id', 5)
    largest = max(talents)
    synergy = [
        count / 5, *(n / 5 for n in talents), largest / 5,
        (0, 0, .08, .16, .25, .75)[largest], largest == 5,
        *(sum(u['atk_type'] == kind or u['static_feats'][kind] > .5 for u in team) / count
          for kind in (1, 2)),
        delta[0, 1] / 1000 if count > 1 else 0,
        team[0]['panel_def'] * effects['front_pdef_to_atk_mult'] / 1000,
        team[0]['panel_magic_def'] * effects['front_mdef_to_atk_mult'] / 1000,
        effects['gold_scaling'], effects['owned_unit_scaling'], effects['element_bonus_amp'],
    ]
    return {
        'team_roster_pos': np.array([roster_positions + [0] * (5 - count)], np.int64),
        'team_slot_mask': np.arange(5)[None, :] < count,
        'team_pos_matrix': geometry,
        'team_synergy': np.array([synergy], np.float32),
    }


class _Catalog:
    def __init__(self, data):
        self.version = data['db_version']
        self.rows = {}
        self.indices = {}
        for kind in ('units', 'relics', 'quests', 'enemies'):
            rows = {int(key): value for key, value in data[kind].items()}
            self.rows[kind] = rows
            self.indices[kind] = {uid: index for index, uid in enumerate(sorted(rows), 1)}

    def order_units(self, chosen, members=()):
        """Use one position convention for Tower A, single predictions and all batched slots."""
        def order(uid):
            return self.rows['units'][uid]['search_area_width'], uid

        team = sorted(chosen, key=order)
        return team + sorted(set(members) - set(team), key=order) if members else team

    def _add_group(self, tensors, kind, prefix, ids, length, width, mask):
        table = np.zeros((1, length, width), np.float32)
        tokens = np.zeros((1, length), np.int64)
        for pos, ident in enumerate(ids):
            table[0, pos] = self.rows[kind][ident]['static_feats']
            tokens[0, pos] = self.indices[kind][ident]
        tensors[prefix + '_feats'] = table
        tensors[prefix + '_ids'] = tokens
        tensors[mask] = tokens != 0

    def encode(self, row, *, golden=False, for_selection=False):
        first, second, _, _ = self.encode_seed(row, golden=golden, for_selection=for_selection)
        return first, second

    def encode_seed(self, row, *, golden=False, for_selection=False):
        """The first team sets Tower A's roster order and the batch's shared relic effects."""
        if type(row) is not dict or row.keys() != SAMPLE_FIELDS:
            raise EstimationError('unexpected_or_missing_sample_fields')
        if row['db_version'] != self.version:
            raise EstimationError('database_version_mismatch')
        area, difficulty, qid = row['area'], row['difficulty'], row['quest_id']
        if not valid_area(difficulty, area):
            raise EstimationError('invalid_area_or_difficulty')
        # The R3 sampler trains on difficulty 5. Lower levels in golden_io
        # exercise tensor layout only and do not establish prediction quality.
        # The internal selector can rank teams outside that training scope
        # using the actual difficulty token. Public estimation stays D5-only.
        if not golden and for_selection is not True and difficulty != 5:
            raise EstimationError('unsupported_training_difficulty')
        quest = self.rows['quests'].get(qid) if type(qid) is int else None
        # Only the upstream's pinned negative fixtures can use unknown inputs.
        if quest is None:
            if not golden or qid != 0:
                raise EstimationError('unknown_quest')
        elif (quest['area'] != area or
              quest['quest_type'] == 3 and quest['is_difficulty5_boss'] != (difficulty == 5)):
            raise EstimationError('quest_context_mismatch')
        elif for_selection is True and quest['quest_type'] == 3 and (
                quest.get('quest_id') != qid or not boss_matches(quest, difficulty)):
            raise EstimationError('quest_context_mismatch')
        coins = row['alpha_rupee']
        if not (golden and coins is None) and (type(coins) is not int or not 0 <= coins < 2**31):
            raise EstimationError('invalid:alpha_rupee')
        if type(row['revive_available']) is not bool:
            raise EstimationError('invalid:revive_available')
        marks = _numbers(row, 'mark_stacks', 0, 30, 5, 5)
        members = _numbers(row, 'owned_unit_ids', 1, 999999, 1, 64)
        chosen = _numbers(row, 'team_unit_ids', 1, 999999, 1, 5)
        items = _numbers(row, 'relic_ids', 1, 999999, 0, 32)
        units = self.rows['units']
        if (len(set(members)) != len(members) or len(set(chosen)) != len(chosen)
                or not set(chosen) <= set(members) <= units.keys()):
            raise EstimationError('invalid_roster_or_team')
        if not set(items) <= self.rows['relics'].keys():
            raise EstimationError('unknown_relic')

        roster = self.order_units(chosen, members)
        records = [units[uid] for uid in roster]
        gold = min(coins, 10000) / 10000 if coins is not None else 0
        owned = min(len(records), 25) / 25
        global_values = [
            *(n / 15 for n in marks),
            *(n >= bound for bound in (4, 9, 15) for n in marks),
            owned, len(records) / 60,
            *(n / 20 for n in _counts(records, 'role_id', 8)),
            *(n / 20 for n in _counts(records, 'talent_id', 5)),
            gold, coins is not None, difficulty / 5, area / 5, not items, row['revive_available'],
        ]
        first = {
            'quest_idx': np.array([self.indices['quests'].get(qid, 0)], np.int64),
            'area_idx': np.array([area], np.int64),
            'difficulty_idx': np.array([difficulty], np.int64),
            'global_feats': np.array([global_values], np.float32),
        }
        self._add_group(first, 'enemies', 'enemy', quest['enemy_ids'] if quest else [], 5, 14, 'enemy_mask')
        self._add_group(first, 'units', 'roster_unit', roster, 64, 49, 'roster_mask')
        self._add_group(first, 'relics', 'relic', items, 32, 24, 'relic_mask')
        effects = _relic_effects((self.rows['relics'][i] for i in items), gold, owned)
        second = _team_features(records[:len(chosen)], list(range(len(chosen))), effects)
        return first, second, roster, effects


def _compare(values, reference, tolerance):
    if values.keys() != reference.keys():
        raise EstimationError('golden_tensor_set_mismatch')
    for name, actual in values.items():
        expected = np.asarray(reference[name])
        if (actual.shape != expected.shape or actual.dtype.kind != expected.dtype.kind
                or not np.allclose(actual, expected, atol=tolerance, rtol=0)):
            raise EstimationError(f'golden_mismatch:{name}')


def _load_sessions(directory, manifest):
    blobs = [_read_verified(directory, name, manifest['files'][name])
             for name in ('tower_a.onnx', 'tower_b.onnx')]
    # The official 1DS builds read the environment before the public Python
    # API is available. Disable both sources during initialization, including
    # the legacy Windows provider, without changing persistent user settings.
    with _ORT_LOAD:
        previous = os.environ.get('ORT_DISABLE_TELEMETRY')
        os.environ['ORT_DISABLE_TELEMETRY'] = '1'
        try:
            return _cpu_sessions(blobs)
        finally:
            if previous is None:
                os.environ.pop('ORT_DISABLE_TELEMETRY', None)
            else:
                os.environ['ORT_DISABLE_TELEMETRY'] = previous


def _cpu_sessions(blobs):
    attempt = _ACTIVE.get()
    if attempt is not None:
        attempt.check()
    try:
        import onnxruntime as ort
    except (ImportError, OSError) as exc:
        raise EstimationError('onnxruntime_unavailable') from exc
    try:
        if ort.disable_telemetry_events() is False:
            raise RuntimeError
    except Exception as exc:
        raise EstimationError('onnx_telemetry_disable_failed') from exc
    try:
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        sessions = []
        for data in blobs:
            # An individual native constructor cannot take RunOptions. If it
            # outlives this attempt, do not start the other tower afterwards.
            if attempt is not None:
                attempt.check()
            sessions.append(ort.InferenceSession(data, options, providers=['CPUExecutionProvider']))
        return tuple(sessions)
    except EstimationError:
        raise
    except Exception as exc:
        raise EstimationError('onnx_session_load_failed') from exc


def _infer(session, names, inputs):
    attempt = _ACTIVE.get()
    try:
        args = (attempt.options(),) if attempt is not None else ()
        outputs = dict(zip(names, session.run(names, inputs, *args), strict=True))
    except EstimationError:
        raise
    except Exception as exc:
        raise EstimationError('onnx_run_failed') from exc
    if not all(np.isfinite(output).all() for output in outputs.values()):
        raise EstimationError('nonfinite_model_output')
    return outputs


def _calibrate(probabilities, parameters):
    win, timeout, wipe = map(float, probabilities)
    if min(win, timeout, wipe) < 0 or not math.isclose(win + timeout + wipe, 1, abs_tol=1e-5):
        raise EstimationError('invalid_outcome_probabilities')
    loss = timeout + wipe
    if loss == 0:
        return 1., 0., 0.
    calibrated = 0.
    if win > 0:
        odds = math.log(win / loss) / parameters['temperature'] + parameters['bias']
        calibrated = 1 / (1 + math.exp(-odds))
    return calibrated, (1 - calibrated) * timeout / loss, (1 - calibrated) * wipe / loss


class BattleEstimator:
    """Validate every golden case before yielding any user-sample prediction."""

    def __init__(self, directory, *, features_only=False, pin=None):
        digests = _JSON_DIGESTS if pin is None else pin.digests

        def read_json(name):
            return json.loads(_read_verified(directory, name, digests[name]))

        manifest = read_json('manifest.json')
        self.catalog = _Catalog(read_json('feature_pack.json'))
        golden = read_json('golden_io.json')
        if pin and len(golden['cases']) != 7:
            raise EstimationError('model_unverified')
        self._sessions = None if features_only else _load_sessions(directory, manifest)
        self._calibration = manifest['tower_b']['bucket_calibration']
        self._names = [manifest[t]['output_names'] for t in ('tower_a', 'tower_b')]
        for case in golden['cases']:
            row = {key: case['sample'][key] for key in SAMPLE_FIELDS}
            first, second = self.catalog.encode(row, golden=True)
            target = case['tower_a']['outputs']
            _compare(first, case['tower_a']['inputs'], 1e-6)
            second.update({name: np.asarray(target[name]) for name in _BRIDGE})
            _compare(second, case['tower_b']['inputs'], 1e-6)
            if self._sessions:
                a, b = self._predict(first, second)
                _compare(a, target, 1e-4)
                _compare(b, case['tower_b']['outputs'], 1e-4)
        self.checks = dict(model=pin.release if pin else RELEASE, db_version=self.catalog.version,
                           golden_cases=len(golden['cases']), inference_verified=bool(self._sessions))

    def _predict(self, first, second):
        a = _infer(self._sessions[0], self._names[0], first)
        second.update({key: a[key] for key in _BRIDGE})
        return a, _infer(self._sessions[1], self._names[1], second)

    def evaluate(self, row):
        first, second = self.catalog.encode(row)
        if not self._sessions:
            return {'features_verified': True}
        _, result = self._predict(first, second)
        quest = self.catalog.rows['quests'][row['quest_id']]
        fit = self._calibration['buckets'].get(quest['bucket'], self._calibration['global'])
        win, timeout, wipe = _calibrate(result['outcome_probs'][0], fit)
        for key in ('damage_mean', 'win_rem_time', 'p_win_epistemic_std'):
            if not 0 <= result[key].item() <= 1:
                raise EstimationError('invalid_model_value')
        return dict(p_win=win, p_timeout=timeout, p_wipe=wipe, bucket=quest['bucket'],
                    damage_ratio=float(result['damage_mean'].item()),
                    win_remaining_seconds=float(result['win_rem_time'].item()) * quest['limit_time'],
                    p_win_epistemic_std=float(result['p_win_epistemic_std'].item()))
