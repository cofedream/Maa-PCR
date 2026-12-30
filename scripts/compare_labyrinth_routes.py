"""Compare plans on anonymous, local Labyrinth run summaries, one JSON result per file.

Pass the per-run statistics JSON, never an account file or action ledger. All
plans assume a clear. Only the original run can have an observed settlement.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pcr_maa.labyrinth.route_planning import compare_routes, summarize_route
from pcr_maa.labyrinth.routes import Node, Policy, Route, RETIRED_SCORE_LIMITS, SMART_MODE
from pcr_maa.labyrinth.run_statistics import _MAX_FILE, _MAX_REPLAY, _encode, _replay, _route_node


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate_fields')
    return result


def _read(path):
    with path.open('rb') as stream:
        raw = stream.read(_MAX_FILE + 1)
    if len(raw) > _MAX_FILE:
        raise ValueError('summary_too_large')
    record = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique)
    if (type(record) is not dict or type(record['version']) is not int or record['version'] != 1
            or type(record.get('map_list')) is not list or not 1 <= len(record['map_list']) <= 256
            or type(record.get('route')) is not list or not 1 <= len(record['route']) <= len(record['map_list'])
            or type(record.get('route_policy')) is not dict):
        raise ValueError('invalid_run')
    nodes = tuple(Node.parse(row) for row in record['map_list'])
    lookup = {node.block_id: node for node in nodes}
    path_nodes = tuple(lookup[row['block_id']] for row in record['route'])
    if (len({n.block_id for n in path_nodes}) != len(path_nodes)
            or any(type(row.get('block_id')) is not int for row in record['route'])
            or [_route_node(node) for node in path_nodes] != record['route']):
        raise ValueError('invalid_route')
    params = record['route_policy'].copy()
    for field in ('area3_bosses', 'area5_bosses'):
        params[field] = tuple(params[field])
    policy = Policy(**params)
    route = Route(1, path_nodes, nodes, 'protocol')
    replay = _replay(route, policy)
    if replay is None or policy.mode != record['mode']:
        raise ValueError('invalid_replay')
    if policy.mode == SMART_MODE and RETIRED_SCORE_LIMITS.keys() <= params.keys():
        # Pre-simplification summaries included both caps and both old filter
        # settings. Policy validated the values. Accept only that full schema.
        replay['route_policy'].update(score_estimate_filter=policy.score_estimate_filter,
                                      score_min_probability=policy.score_min_probability,
                                      **{key: params[key] for key in RETIRED_SCORE_LIMITS})
    if (len(_encode(replay)) > _MAX_REPLAY
            or replay != dict(map_list=record['map_list'], route_policy=record['route_policy'])):
        raise ValueError('invalid_replay')
    difficulty = record['difficulty']
    choices = compare_routes(nodes, difficulty, policy)
    last_area = 3 if difficulty == 1 else 5
    explicit = {n.area for n in nodes if any(lookup[uid].area != n.area for uid in n.next_ids)}
    ends = {area: max(n.column for n in nodes if n.area == area) for area in range(1, last_area + 1)}
    for previous, current in zip(path_nodes, path_nodes[1:]):
        if current.block_id in previous.next_ids:
            continue
        if not (previous.column == ends[previous.area] and previous.area not in explicit
                and current.area == previous.area + 1 and current.column == 1):
            raise ValueError('invalid_transition')
    if ((path_nodes[0].area, path_nodes[0].column) != (1, 1)
            or (path_nodes[-1].area, path_nodes[-1].block_type) != (last_area, 8)
            or path_nodes[-1].column != ends[last_area]):
        raise ValueError('incomplete_route')
    original = dict(mode=policy.mode, block_ids=[n.block_id for n in path_nodes],
                    **summarize_route(route, difficulty))
    return dict(difficulty=difficulty, original=original, plans=choices)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summaries', nargs='+', type=Path, help='Local run statistics JSON')
    args = parser.parse_args(argv)
    failed = False
    for index, path in enumerate(args.summaries, 1):
        try:
            result = _read(path)
        except (KeyError, TypeError, ValueError, OSError, RecursionError, AttributeError):
            # Never echo a user-supplied path, field or exception.
            print(json.dumps(dict(index=index, error='invalid_or_missing_replay')), file=sys.stderr)
            failed = True
        else:
            print(json.dumps(dict(index=index, **result), allow_nan=False))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
