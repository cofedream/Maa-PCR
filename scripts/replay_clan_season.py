"""Replay v2 clan page layouts on labeled screenshots without opening a device.

The frame list specifies period, content_version and cases with page, file, expect
and optionally phase, boss, damage or action. An action checks its visible label.
Use daily_counters with remaining_count and carry_count for read-only checks,
or formal_lobby with slots as well to verify all five round labels.
Use formal_result and carryover_result for the two daily result groups.
The operator supplies the battle type. Both groups use the daily reader.
Paths in the list are relative to that list. See docs/CLAN_CALIBRATION.md.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))
from pcr_maa.clan_battle_calibration_data import _json, resolve_profile_files

DAILY_RESULTS = {'formal_result', 'carryover_result'}
DAILY_LOBBIES = {'formal_lobby', 'daily_counters'}
DAILY_PAGES = DAILY_RESULTS | DAILY_LOBBIES
RESULT_PAGES = DAILY_RESULTS | {'result'}
COUNTERS = ('remaining_count', 'carry_count')


def summarize(cases, pages):
    summary = {}
    for page in pages:
        rows = [r for r in cases if r['page'] == page and 'action' not in r]
        assessed = [r for r in rows if r['matched'] is not None]
        if not rows:
            status = 'missing'
        elif any(r['matched'] != r['expect'] for r in assessed):
            status = 'changed'
        elif len(assessed) != len(rows) or not any(r['expect'] for r in rows):
            status = 'unverified'
        else:
            status = 'positive_only' if all(r['expect'] for r in rows) else 'matched'
        summary[page] = status
    return summary


def load_cases(frames, *, raw=None):
    # A manifest saved with Windows PowerShell may include the UTF-8 signature.
    data = _json((frames.read_bytes() if raw is None else raw).removeprefix(b'\xef\xbb\xbf'))
    if (not isinstance(data, dict) or not isinstance(data.get('period'), str)
            or not re.fullmatch(r'20\d{2}-(?:0[1-9]|1[0-2])', data['period'])
            or not isinstance(data.get('content_version'), str)
            or not re.fullmatch(r'\d{12}', data['content_version'])
            or not isinstance(data.get('cases'), list) or not data['cases']):
        raise ValueError('Expected period, content_version and labeled cases')
    for case in data['cases']:
        if (not isinstance(case, dict) or set(case) - {'page','file','expect','phase','boss','damage','action','slots', *COUNTERS}
                or not isinstance(case.get('page'), str) or not isinstance(case.get('file'), str)
                or not case['file'] or type(case.get('expect')) is not bool
                or type(case.get('boss', 1)) is not int or not 1 <= case.get('boss', 1) <= 5
                or case.get('phase', 'C') not in ('B','C','D','E')
                or (case['page'] in DAILY_RESULTS and case['expect'] and 'damage' not in case)
                or (case['page'] == 'formal_lobby' and case['expect'] and 'slots' not in case)
                or (case['page'] in DAILY_LOBBIES and case['expect'] and not all(k in case for k in COUNTERS))
                or any(key in case and (case['page'] not in DAILY_LOBBIES or type(case[key]) is not int
                                       or not 0 <= case[key] <= 3) for key in COUNTERS)
                or ('damage' in case and (case['page'] not in RESULT_PAGES or type(case['damage']) is not int or case['damage'] < 0))
                or ('action' in case and (not isinstance(case['action'], str) or case['page'] in DAILY_PAGES))
                or ('slots' in case and (case['page'] not in ('lobby', 'formal_lobby') or type(case['slots']) is not list
                    or len(case['slots']) != 5 or any(n is not None and (type(n) is not int or n < 1) for n in case['slots'])))):
            raise ValueError('Invalid labeled frame: ' + repr(case))
    return data


def check_result_labels(cases):
    """One screenshot cannot serve as positive evidence of two different modes."""
    sources = {}
    for row in cases:
        if row['expect'] and row['page'] in RESULT_PAGES:
            if sources.setdefault(row['sha256'], row['page']) != row['page']:
                raise ValueError('Conflicting positive result labels for the same frame')


def check_observed_values(row):
    """A matching label must also agree with the recorded field values."""
    if row['matched'] is True:
        fields = row.get('fields', {})
        if type(fields) is not dict:
            raise ValueError('Invalid replay fields')
        for key in ('slots', 'damage', *COUNTERS):
            if key in row and json.dumps(fields.get(key)) != json.dumps(row[key]):
                raise ValueError(f'Replay field does not match labeled {key}')


def daily_nodes(profile, plan, page):
    from pcr_maa import clan_battle_daily_native as daily
    # Build the production readers for a candidate that has no operational
    # capability. Never install any of the execution nodes in the replay.
    if page == 'daily_counters':
        owner = daily.daily_pipeline(profile, plan)
        prefixes = ('CBDaily_lobby_',)
    else:
        mode = 'carryover' if page == 'carryover_result' else 'formal'
        owner = daily.require_daily_execution(profile, plan, require_scope=False, capability=mode)
        prefixes = (('CBDaily_lobby_', 'CBDailyBossRound', 'CBDailyBossDefeated')
                    if page == 'formal_lobby' else ('CBDaily_result_',))
    return {k: v for k, v in owner.items() if k.startswith(prefixes) and v.get('action') == 'DoNothing'}


def period_matches(text, period):
    # Archived date ranges have no printed year. Do not substitute today's clock.
    if '/' in text:
        return int(text.split('/', 1)[0]) == int(period[-2:])
    return text.replace('年', '-').replace('月', '') == period


def observe_daily(context, image, case, profile, period):
    from pcr_maa import clan_battle_daily_native as daily
    reader = daily.ClanBattleDailyPage(profile, {})
    fields, failed = {}, []
    try:
        if case['page'] in DAILY_RESULTS:
            fields['damage'] = reader.read(context, image, 'result')['damage']
            if 'damage' in case and case['damage'] != fields['damage']:
                failed.append('expected_damage')
        else:
            reader.read(context, image, 'lobby', labels_only=True)
            names = COUNTERS if case['page'] == 'daily_counters' else profile['daily']['pages']['lobby']['fields']
            for name in names:
                fields[name] = reader.word(context, image, 'CBDaily_lobby_' + name)
            for name in COUNTERS:
                fields[name] = int(fields[name])
                if name in case and fields[name] != case[name]:
                    failed.append('expected_' + name)
            if case['page'] == 'daily_counters':
                return dict(matched=not failed, failed=failed, fields=fields)
            if not period_matches(fields['period'], period):
                failed.append('period')
            phase = profile['phase_labels'].get(fields['phase'])
            if not phase or case.get('phase', phase) != phase:
                failed.append('phase')
            fields['slots'] = []
            for slot in '12345':
                dead = reader.hit(context, image, 'CBDailyBossDefeated' + slot)
                value = None if dead else int(re.sub(r'\D', '', reader.word(context, image, 'CBDailyBossRound' + slot)))
                fields['slots'].append(value)
            if 'slots' in case and fields['slots'] != case['slots']:
                failed.append('expected_lobby_slots')
    except RuntimeError as exc:
        failed.append(str(exc))
    return dict(matched=not failed, failed=failed, fields=fields)


def observe(context, image, case, profile, period):
    from pcr_maa import clan_battle_native as battle
    reader = battle.ClanPageFields()
    page = case['page']
    spec = profile['pages'][page]
    failed, fields = [], {}

    def hit(name):
        seen = context.run_recognition(name, image)
        return seen is not None and seen.hit is True

    def read(field):
        return reader.word(context, image, f'CBField_{page}_{field}')

    if hit('LabyDisconnect6002Observed'):
        failed.append('disconnect')
    for index in range(len(spec['labels'])):
        if not hit(f'CBLabel_{page}_{index}'):
            failed.append(f'label_{index}')
    if page in ('formation', 'support') and hit('CBFormal_' + page):
        failed.append('formal_mode')
    for field in spec.get('fields', {}):
        try:
            fields[field] = read(field)
        except RuntimeError as exc:
            failed.append(str(exc))
    if 'period' in fields and not period_matches(fields['period'], period):
        failed.append('period')
    phase = profile.get('phase_labels', {}).get(fields.get('phase'))
    if 'phase' in case and 'phase' in fields and case['phase'] != phase:
        failed.append('phase')
    if 'boss' in fields:
        pattern = battle._boss_name_pattern(profile, [case.get('boss', 1)], phase=phase)
        if re.fullmatch(pattern, fields['boss']) is None:
            failed.append('boss_name_or_level')
    if 'damage' in fields:
        try:
            verify = read('damage_verify')
            fields['damage'] = battle.result_damage_line(fields['damage'], verify)
            if 'damage' in case and fields['damage'] != case['damage']:
                failed.append('expected_damage')
        except RuntimeError as exc:
            failed.append(str(exc))
    if page == 'target' and sum(hit('CBLiveState_' + flag) for flag in ('on','off','absent')) != 1:
        failed.append('live_state')
    if 'slots' in case:
        try:
            fields['slots'] = [reader.visible_boss_slot(context, image, boss)['round']
                               for boss in range(1, 6)]
            if fields['slots'] != case['slots']:
                failed.append('expected_lobby_slots')
        except RuntimeError as exc:
            failed.append(str(exc))
    if 'action' in case and not hit('CBActionLabel_' + case['action']):
        failed.append('action_label')
    return {'matched': not failed, 'failed': failed, 'fields': fields}


def replay(profile_path, frames_path, output, overlay=None):
    from maa.custom_recognition import CustomRecognition
    from pcr_maa import clan_battle_native as battle, native
    from pcr_maa.frame_recognition import same_frame_context
    from pcr_maa.replay import SavedImages
    from ocr_benchmark import deny_external_io

    profile_bytes = profile_path.read_bytes()
    profile = _json(profile_bytes)
    if profile.get('version') != 2 or profile.get('frame_size') != [1280, 720]:
        raise ValueError('Expected a 1280x720 v2 layout')
    manifest_bytes = frames_path.read_bytes()
    manifest = load_cases(frames_path, raw=manifest_bytes)
    inputs = {profile_path.resolve(), frames_path.resolve()}
    inputs.update((frames_path.parent / case['file']).resolve() for case in manifest['cases'])
    if output.suffix.lower() != '.json' or output.resolve() in inputs:
        raise ValueError('Choose a separate JSON report, outside the inputs')
    period = manifest['period']
    cases = []
    daily_profile = None
    for case in manifest['cases']:
        if case['page'] in DAILY_PAGES and daily_profile is None:
            daily_profile = deepcopy(profile)
            resolve_profile_files(ROOT, daily_profile, [])
        if case['page'] not in battle.V2_PAGES and case['page'] not in DAILY_PAGES:
            raise ValueError('Unknown page: ' + case['page'])
    class Probe(CustomRecognition):
        def analyze(self, context, argv):
            try:
                frame = same_frame_context(context, argv.image)
                if self.case['page'] in DAILY_PAGES:
                    self.result = observe_daily(frame, argv.image, self.case, daily_profile, period)
                else:
                    self.result = observe(frame, argv.image, self.case, profile, period)
            except Exception as exc:
                self.error = exc
            return self.AnalyzeResult([0,0,1,1], {'observed': True})

    output.parent.mkdir(parents=True, exist_ok=True)
    deny_external_io()
    # Keep the registered resource, callback, controller and tasker alive until teardown.
    native.RUNTIME = output.parent / (output.stem + '-native')
    resource = native.load_resource(cpu_only=True)
    if overlay is not None:
        native.RESOURCE = overlay.resolve(strict=True)
        if not native.wait_job(resource.post_bundle(native.RESOURCE)).succeeded:
            raise RuntimeError('Could not load template bundle')
    probe = Probe()
    if not resource.register_custom_recognition('ClanSeasonLayoutReplay', probe):
        raise RuntimeError('Could not register replay recognizer')
    ctrl = SavedImages([[]])
    tasker = native.bind(resource, ctrl)
    try:
        for case in manifest['cases']:
            page = case['page']
            path = frames_path.parent / case['file']
            frame_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            image = native.read_image(path)
            row = {**case, 'file': path.name, 'sha256': frame_sha}
            cases.append(row)
            spec = profile['pages'].get(page)
            if spec is None and page not in DAILY_PAGES:
                row.update(matched=None, error='page_not_in_profile')
                continue
            plan = {'content_version': manifest['content_version'], 'boss': case.get('boss', 1)}
            try:
                if page in DAILY_PAGES:
                    nodes = daily_nodes(daily_profile, plan, page)
                else:
                    nodes = battle.page_recognition_nodes(profile, plan, page)
                if page == 'lobby' and 'slots' in case:
                    if 'boss_slots' not in spec:
                        raise ValueError('lobby_slot_guards_missing')
                    nodes.update(battle.simulation_navigation_pipeline(profile))
                if 'action' in case:
                    name = case['action']
                    action = profile['actions'].get(name, {})
                    if action.get('page') != page or not isinstance(action.get('label'), dict):
                        raise ValueError('no_simple_action_label:' + name)
                    nodes['CBActionLabel_' + name] = battle.action_label_node(name, action, plan)
            except (ValueError, KeyError, TypeError) as exc:
                row.update(matched=None, error=str(exc))
                continue
            nodes['ClanSeasonReplayFrame'] = dict(recognition='Custom', custom_recognition='ClanSeasonLayoutReplay',
                action='DoNothing', pre_delay=0, post_delay=0, next=[])
            if not resource.override_pipeline(nodes):
                raise RuntimeError('Could not load page recognizers')
            ctrl.stages = [[image]]
            probe.case, probe.result, probe.error = case, None, None
            before = ctrl.frame
            receipt = native.run(tasker, 'ClanSeasonReplayFrame')
            if probe.error is not None:
                raise probe.error
            if not receipt['native_ok'] or probe.result is None or ctrl.frame != before + 1:
                raise RuntimeError('Saved frame was not observed')
            row.update(probe.result)
    finally:
        if not native.stop_tasker(tasker)['idle'] or ctrl.clicks or ctrl.swipes:
            raise RuntimeError('Read-only replay did not close cleanly')
    check_result_labels(cases)
    action_cases = []
    for case in cases:
        if 'action' in case:
            action_cases.append(dict(page=f"{case['page']}/{case['action']}",
                                     expect=case['expect'], matched=case['matched']))
    report = dict(kind='clan_season_layout_replay', period=period, content_version=manifest['content_version'],
                  input_profile_sha256=hashlib.sha256(profile_bytes).hexdigest(),
                  manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
                  scope='v2 visible labels and fields only. Ordinary/carryover attribution is operator supplied.',
                  device_inputs=0, capabilities=[], cases=cases,
                  actions=summarize(action_cases, sorted({c['page'] for c in action_cases})),
                  pages=summarize(cases, sorted(set(profile['pages']) | {c['page'] for c in cases})))
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-profile', '--profile', required=True, type=Path)
    parser.add_argument('--frames', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--resource', type=Path, help='optional reviewed overlay with an image/ directory')
    parser.add_argument('--require-match', action='store_true',
                        help='write the report, then exit 2 for any mismatched or unobserved labeled case')
    args = parser.parse_args(argv)
    report = replay(args.previous_profile, args.frames, args.output, args.resource)
    print(json.dumps(report['pages'], ensure_ascii=False))
    changed = [row for row in report['cases'] if row['matched'] != row['expect']]
    if changed:
        for row in changed:
            print(row['page'], row['file'], row.get('error') or row.get('failed') or 'unexpected match', file=sys.stderr)
        if args.require_match:
            parser.exit(2, f"{len(changed)} of {len(report['cases'])} labeled cases did not match\n")


if __name__ == '__main__':
    main()
