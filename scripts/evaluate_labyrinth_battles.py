"""Check a user-supplied LimingjieNN R3 bundle or compare anonymous teams offline.

Use --features-only to check manifest.json, feature_pack.json and golden_io.json
without ONNX. Full verification also needs tower_a.onnx, tower_b.onnx and the
optional Python onnxruntime package in a separate development environment.

For --samples, provide UTF-8 JSON Lines. Each line is a complete fresh battle:
db_version ("202611131613"), quest_id, area, difficulty (5), team_unit_ids (1–5), owned_unit_ids
(1–64), relic_ids (0–32), mark_stacks (five integers in mark ID order), alpha_rupee
(coins), revive_available (boolean). Use numeric catalog IDs. Compare alternative
teams on separate lines. Never provide player identifiers, logs or credentials.
Results are estimates for the pinned training catalog, not observed win rates.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pcr_maa.labyrinth.battle_estimator import BattleEstimator, EstimationError


def _unique_fields(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise EstimationError('duplicate_sample_field')
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--bundle', required=True, type=Path, help='local r3_v3_a128_b128_dist4_s45 directory')
    parser.add_argument('--features-only', action='store_true', help='validate inputs without loading either model')
    parser.add_argument('--samples', type=Path, help='anonymous JSONL file, one candidate per line')
    args = parser.parse_args(argv)
    line = 0
    try:
        estimator = BattleEstimator(args.bundle, features_only=args.features_only)
        print(json.dumps(estimator.checks))
        if args.samples is not None:
            with args.samples.open('rb') as stream:
                while raw := stream.readline(16385):
                    line += 1
                    if len(raw) > 16384:
                        raise EstimationError('sample_too_long')
                    row = json.loads(raw.decode('utf-8-sig' if line == 1 else 'utf-8'),
                                     object_pairs_hook=_unique_fields)
                    print(json.dumps(dict(line=line, **estimator.evaluate(row)), allow_nan=False))
                if not line:
                    raise EstimationError('empty_samples')
    except (ValueError, OSError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, EstimationError) else 'invalid_or_unreadable_samples'
        print(json.dumps(dict(line=line, error=reason)), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
