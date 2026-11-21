"""Axis runner native port for the training-ground startup flow.

Only the reviewed bundled calibration may produce input. Every click is a
single guarded node that re-reads the full state afterwards, and any unknown
page, team, control, speed or clock stops the run without a retry.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import time

import cv2
import numpy as np
from maa.custom_recognition import CustomRecognition

from . import native
from .axis_contract import slots_of, units_of
from .frame_recognition import same_frame_context
from .labyrinth.character_recognition import load_character_pack, scrollbar

HUD = (720, 1280, 3)
CLOCK = re.compile(r'^(?:1[:：](?:0[1-9]|[1-5][0-9])|0[:：][0-5][0-9])$')
BADGE_SIZES = range(34, 49)
# Pausing later than this leaves the training-ground opening state unproven.
OPENING_MIN_SECONDS = 84
OPENING_MAX_SECONDS = 90
SPEED_CYCLE = {1: 2, 2: 4, 4: 1}


def _roi(value):
    if (type(value) is not list or len(value) != 4 or any(type(n) is not int for n in value)
            or value[0] < 0 or value[1] < 0 or value[2] <= 0 or value[3] <= 0
            or value[0] + value[2] > 1280 or value[1] + value[3] > 720):
        raise ValueError('axis_calibration_roi_invalid')
    return value


def _node(spec):
    """Convert one calibration marker into a read-only pipeline node."""
    algorithm = spec.get('recognition')
    value = dict(recognition=algorithm, roi=_roi(list(spec['roi'])), action='DoNothing', next=[],
                 timeout=1000, pre_delay=0, post_delay=0)
    if algorithm == 'OCR':
        value['expected'] = spec['expected']
        value['threshold'] = .9
    elif algorithm == 'TemplateMatch':
        value['template'] = spec['template']
        value['threshold'] = .9
    else:
        raise ValueError('axis_calibration_algorithm_invalid')
    return value


def _group(all_of, **values):
    node = dict(recognition='And', all_of=list(all_of), action='DoNothing', next=[], timeout=1000,
                pre_delay=0, post_delay=0)
    node.update(values)
    return node


def _custom(mode, *, click=False, next_nodes=(), timeout=15000, **params):
    node = dict(recognition='Custom', custom_recognition='AxisCharacters',
                custom_recognition_param=dict(mode=mode, **params), action='Click' if click else 'DoNothing',
                target=True, next=list(next_nodes), timeout=timeout, pre_delay=0, post_delay=300 if click else 0,
                on_error=['LabyDisconnect6002Observed'])
    if click:
        node['max_hit'] = 1
    return node


def _names(value):
    names = value['template']
    return names if type(names) is list else [names]


def _digests(value):
    digests = value['sha256']
    return digests if type(digests) is list else [digests]


def build_pipeline(calibration):
    """Build every guarded node used by the startup flow."""
    nodes = {}
    pages = calibration['pages']
    for page in ('boss_detail', 'formation', 'abandon', 'training_list', 'character_detail'):
        for index, label in enumerate(pages[page]['labels']):
            nodes[f'AXLabel_{page}_{index}'] = _node(label)
        nodes['AXPage_' + page] = _group(f'AXLabel_{page}_{index}'
            for index in range(len(pages[page]['labels'])))
    battle = pages['battle']
    for index, label in enumerate(battle['labels']):
        nodes[f'AXLabel_battle_{index}'] = _node(label)
    nodes['AXBattleClock'] = dict(recognition='OCR', roi=_roi(list(battle['fields']['remaining_seconds'])),
        expected=CLOCK.pattern, threshold=.9, action='DoNothing', next=[], timeout=1000, pre_delay=0, post_delay=0)
    nodes['AXPage_battle'] = _group(['AXLabel_battle_0', 'AXLabel_battle_1'])
    paused = pages['paused']
    for index, label in enumerate(paused['labels']):
        nodes[f'AXLabel_paused_{index}'] = _node(label)
    nodes['AXPage_paused'] = _group(f'AXLabel_paused_{index}' for index in range(len(paused['labels'])))
    for speed, marker in paused['speed'].items():
        nodes['AXPausedSpeed' + speed] = _node(marker)
    actions = calibration['actions']
    for name in ('challenge', 'start', 'cancel', 'abandon', 'abandon_confirm', 'character_detail_confirm'):
        nodes['AXActionLabel_' + name] = _node(actions[name]['label'])
    nodes['AXChallenge'] = _custom('action', click=True, timeout=5000, action_name='challenge')
    nodes['AXStartBattle'] = _custom('start', click=True, timeout=5000)
    nodes['AXCancel'] = _custom('action', click=True, timeout=5000, action_name='cancel')
    nodes['AXAbandon'] = _custom('action', click=True, timeout=5000, action_name='abandon')
    nodes['AXAbandonConfirm'] = _custom('action', click=True, timeout=5000, action_name='abandon_confirm')
    nodes['AXDetailConfirm'] = _custom('action', click=True, timeout=5000, action_name='character_detail_confirm')
    nodes['AXReadTeam'] = _custom('read')
    nodes['AXEditTeam'] = _custom('edit', click=True, timeout=3000)
    nodes['AXOpenMenu'] = _group(['AXPage_battle'], action='Click', target=[1204, 31, 6, 6],
        max_hit=1, timeout=5000, post_delay=300)
    nodes['AXOpeningRead'] = _custom('opening_read')
    nodes['AXOpeningConfirmed'] = _custom('opening_read')
    nodes['AXOpeningAuto'] = _custom('opening_auto', click=True, next_nodes=['AXOpeningConfirmed'])
    nodes['AXOpeningSet'] = _custom('opening_set', click=True, next_nodes=['AXOpeningConfirmed'])
    nodes['AXOpeningSpeed'] = _custom('opening_speed', click=True, next_nodes=['AXOpeningConfirmed'])
    nodes['AXOpeningResume'] = _custom('opening_resume', click=True)
    nodes['AXResumeConfirmed'] = _custom('battle_read', timeout=5000)
    formation = calibration['formation']
    nodes['AXList_formation_top'] = _node(formation['top'])
    nodes['AXList_formation_bottom'] = _node(formation['bottom'])
    for name, spec in (('AXScrollTop', 'characters_top'), ('AXScrollNext', 'characters_next')):
        action = dict(action='Swipe', begin=_roi(list(actions[spec]['begin'])),
            end=_roi(list(actions[spec]['end'])), duration=actions[spec].get('duration', 400))
        nodes[name] = dict(recognition='Custom', custom_recognition='AxisCharacters',
            custom_recognition_param=dict(mode='scroll', page='formation'), next=[], timeout=1000,
            pre_delay=0, post_delay=actions[spec].get('post_delay', 200), **action)
    return nodes


def _load_image(path):
    image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError('axis_runner_template_unreadable')
    return image


def box_inside(box, roi):
    return (type(box) is list and len(box) == 4 and type(roi) in (list, tuple) and len(roi) == 4
        and all(type(value) is int for value in (*box, *roi))
        and box[2] > 0 and box[3] > 0 and roi[2] > 0 and roi[3] > 0
        and box[0] >= roi[0] and box[1] >= roi[1]
        and box[0] + box[2] <= roi[0] + roi[2] and box[1] + box[3] <= roi[1] + roi[3])


def parse_clock(text):
    if type(text) is not str or re.fullmatch(r'[0-9][:：][0-9]{2}', text) is None:
        raise RuntimeError('axis_runner_clock_unknown')
    minute, second = text.replace('：', ':').split(':')
    value = int(minute) * 60 + int(second)
    if not 0 <= value <= 90:
        raise RuntimeError('axis_runner_clock_unknown')
    return value


def _detail(receipt):
    try:
        detail = receipt['nodes'][-1]['recognition']['best']['detail']
        detail = json.loads(detail) if type(detail) is str else detail
        if type(detail) is not dict:
            raise ValueError()
        return detail
    except (KeyError, IndexError, TypeError, ValueError):
        raise RuntimeError('axis_runner_native_detail_unknown') from None


def _raw_word(receipt):
    try:
        raw = receipt['nodes'][-1]['recognition']
        words = raw.get('filtered')
        if (type(words) is not list or len(words) != 1 or type(words[0]) is not dict
                or type(words[0].get('text')) is not str or raw.get('best') != words[0]):
            raise ValueError()
        return words[0]['text']
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise RuntimeError('axis_runner_word_unknown') from None


class AxisCharacters(CustomRecognition):
    """Calibrated formation/paused/battle reader; every mode fails closed."""

    def __init__(self, request, calibration):
        super().__init__()
        self.request = request
        self.calibration = calibration
        self.team = units_of(request)
        self.slots = slots_of(request)
        self.target_sets = {int(unit): value for unit, value in request['set_by_unit'].items()}
        self.last_error = None
        entries, images, _ = load_character_pack()
        self.templates = {uid: [] for uid in self.team}
        for entry, rgb in zip(entries, images):
            uid = int(entry['character_id']) * 100 + 1
            if uid not in self.templates:
                continue
            for size in (124, 126, 128):
                icon = cv2.resize(rgb[:, :, ::-1], (size, size))
                x, y, right, bottom = int(size * .12), int(size * .22), int(size * .82), int(size * .68)
                self.templates[uid].append((icon[y:bottom, x:right].copy(), x, y, size))
        if any(not values for values in self.templates.values()):
            raise RuntimeError('axis_runner_character_resources_missing')
        self.battle = calibration['pages']['battle']
        self.paused = calibration['pages']['paused']
        self.formation = calibration['formation']
        self.empty_template = self._template(self.formation['empty'])
        self.paused_badge = self._template(self.paused['set_badge'])
        self.paused_auto = {True: self._template(self.paused['auto_on']),
                            False: self._template(self.paused['auto_off'])}
        self.battle_badge = self._template(self.battle['set_badge'])
        self.battle_auto = {True: self._template(self.battle['auto_on']),
                            False: self._template(self.battle['auto_off'])}
        self.badges = [cv2.resize(self.battle_badge, (width, width + 1)) for width in BADGE_SIZES]

    def _template(self, marker):
        names, digests = _names(marker), _digests(marker)
        for name, digest in zip(names, digests):
            path = native.RESOURCE / 'image' / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise RuntimeError('axis_runner_template_changed:' + name)
        return _load_image(native.RESOURCE / 'image' / names[0])

    def _hit(self, context, image, name):
        seen = context.run_recognition(name, image)
        return seen is not None and getattr(seen, 'hit', False) is True

    def _box(self, context, image, name):
        seen = context.run_recognition(name, image)
        if seen is None or getattr(seen, 'hit', False) is not True or getattr(seen, 'box', None) is None:
            raise RuntimeError('axis_runner_page_unknown:' + name)
        return [int(value) for value in seen.box]

    def _word(self, context, image, name):
        seen = context.run_recognition(name, image)
        raw = getattr(seen, 'raw_detail', None) if seen is not None and getattr(seen, 'hit', False) is True else None
        words = raw.get('filtered') if type(raw) is dict else None
        if (type(words) is not list or len(words) != 1 or type(words[0]) is not dict
                or type(words[0].get('text')) is not str or raw.get('best') != words[0]
                or type(words[0].get('score')) not in (int, float)
                or not math.isfinite(words[0]['score']) or not .9 <= words[0]['score'] <= 1):
            raise RuntimeError('axis_runner_word_unknown:' + name)
        return words[0]['text']

    def _require_page(self, context, image, page):
        if not self._hit(context, image, 'AXPage_' + page):
            raise RuntimeError('axis_runner_page_unknown:' + page)

    def match(self, frame, uid, roi, *, threshold=.88):
        x, y, width, height = roi
        best = None
        for template, tx, ty, size in self.templates[uid]:
            scores = cv2.matchTemplate(frame[y:y + height, x:x + width], template, cv2.TM_CCOEFF_NORMED)
            _, score, _, point = cv2.minMaxLoc(scores)
            box = [x + point[0] - tx, y + point[1] - ty, size, size]
            if score >= threshold and (best is None or score > best['score']):
                best = dict(unit_id=uid, score=float(score), box=box)
        return best

    @staticmethod
    def _score(frame, template, roi):
        x, y, width, height = roi
        if frame.shape[0] < y + height or frame.shape[1] < x + width:
            return None
        crop = frame[y:y + height, x:x + width]
        if crop.shape[0] < template.shape[0] or crop.shape[1] < template.shape[1]:
            return None
        return float(cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))[1])

    # ---- formation -----------------------------------------------------
    def read_formation(self, context, image):
        self._require_page(context, image, 'formation')
        members, boxes, occupied, unknown = [], [], 0, 0
        for index, roi in enumerate(self.formation['slots']):
            hits = [row for uid in self.team if (row := self.match(image, uid, roi))]
            empty_score = self._score(image, self.empty_template, roi)
            empty = empty_score is not None and empty_score >= .85
            if len(hits) > 1 or (hits and empty):
                raise RuntimeError('axis_runner_formation_ambiguous')
            if hits:
                occupied += 1
                members.append(hits[0]['unit_id'])
                boxes.append(hits[0]['box'])
            elif empty:
                members.append(None)
                boxes.append(None)
            else:
                # A member outside the planned team: clearing may remove it, but
                # its identity is unknown and it can never be reused.
                occupied += 1
                unknown += 1
                members.append(None)
                boxes.append(list(roi))
        chosen = [uid for uid in members if uid is not None]
        if len(set(chosen)) != len(chosen) or occupied != sum(1 for uid in members if uid is not None) + unknown:
            raise RuntimeError('axis_runner_formation_ambiguous')
        return dict(page='formation', unit_ids=members, boxes=boxes, member_count=occupied,
            unknown_count=unknown)

    def require_slots(self, detail, *, page):
        if detail.get('member_count') != 5 or detail.get('unit_ids') != self.slots:
            raise RuntimeError('axis_runner_team_mismatch:' + page)

    # ---- paused controls ----------------------------------------------
    def read_paused(self, context, image):
        self._require_page(context, image, 'paused')
        scale = self.paused['team_scale']
        frame = cv2.resize(image, None, fx=scale, fy=scale)
        members = []
        for index, roi in enumerate(self.paused['team_slots']):
            scaled = [int(round(value * scale)) for value in roi]
            matches = [row for uid in self.team if (row := self.match(frame, uid, scaled))]
            if len(matches) != 1:
                raise RuntimeError('axis_runner_paused_portrait_unknown:' + str(index))
            members.append(matches[0]['unit_id'])
        if len(set(members)) != 5 or members != self.slots:
            raise RuntimeError('axis_runner_paused_team_mismatch')
        badge_base = self.paused['set_badge']['roi']
        sets, slot_evidence = [], []
        for index in range(5):
            badge = self._score(image, self.paused_badge,
                [badge_base[0] + 116 * index, badge_base[1], badge_base[2], badge_base[3]])
            strip = image[286:346, 358 + 116 * index:363 + 116 * index]
            hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
            cyan = float(((hsv[:, :, 0] >= 75) & (hsv[:, :, 0] <= 105) & (hsv[:, :, 1] >= 70)
                          & (hsv[:, :, 2] >= 100)).mean())
            red = float(((((hsv[:, :, 0] <= 15) | (hsv[:, :, 0] >= 170)) & (hsv[:, :, 1] >= 70)
                          & (hsv[:, :, 2] >= 100))).mean())
            on = badge is not None and badge >= .88
            sets.append(True if on and cyan >= .6 else False if not on and cyan < .2 and red >= .6 else None)
            slot_evidence.append(dict(badge=badge, cyan_border=cyan, red_border=red))
        if any(value is None for value in sets):
            raise RuntimeError('axis_runner_paused_set_unknown')
        auto = [value for value, template in self.paused_auto.items()
                if (score := self._score(image, template, self.paused['auto_on']['roi'])) is not None and score >= .9]
        speeds = [speed for speed in (1, 2, 4)
                  if self._hit(context, image, 'AXPausedSpeed' + str(speed))]
        if len(auto) != 1 or len(speeds) != 1:
            raise RuntimeError('axis_runner_paused_controls_unknown')
        return dict(unit_ids=members, sets=sets, auto=auto[0], battle_speed=speeds[0], paused=True,
            same_frame=True, source='maa', slot_evidence=slot_evidence,
            frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())

    # ---- live battle ---------------------------------------------------
    def read_battle(self, context, image):
        self._require_page(context, image, 'battle')
        if self._hit(context, image, 'AXPage_paused'):
            raise RuntimeError('axis_runner_battle_paused')
        members = []
        for index, roi in enumerate(self.battle['team_slots']):
            matches = [row for uid in self.team if (row := self.match(image, uid, roi, threshold=.86))]
            if len(matches) != 1:
                raise RuntimeError('axis_runner_battle_portrait_unknown:' + str(index))
            members.append(matches[0]['unit_id'])
        if len(set(members)) != 5 or members != self.slots:
            raise RuntimeError('axis_runner_battle_team_mismatch')
        sets = []
        for index in range(5):
            roi = self.battle['badge_rois'][index]
            x, y, width, height = roi
            crop = image[y:y + height, x:x + width]
            score = max(float(cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))[1])
                        for template in self.badges)
            sets.append(True if score >= .88 else False if score < .65 else None)
        if any(value is None for value in sets):
            raise RuntimeError('axis_runner_battle_set_unknown')
        auto_hits = []
        for value, template in self.battle_auto.items():
            score = self._score(image, template, self.battle['auto_on']['roi'])
            if score is not None and score >= .9:
                auto_hits.append(value)
        if len(auto_hits) != 1:
            raise RuntimeError('axis_runner_battle_auto_unknown')
        remaining = parse_clock(self._word(context, image, 'AXBattleClock'))
        return dict(unit_ids=members, sets=sets, auto=auto_hits[0], remaining_seconds=remaining,
            paused=False, same_frame=True, source='maa',
            frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())

    # ---- recognition dispatch -----------------------------------------
    def analyze(self, context, argv):
        try:
            if context.tasker.stopping or argv.image is None or argv.image.shape != HUD:
                return None
            context = same_frame_context(context, argv.image)
            params = argv.custom_recognition_param
            params = json.loads(params) if isinstance(params, str) else dict(params or {})
            mode = params.get('mode')
            image = argv.image
            if mode in ('read', 'edit', 'start'):
                detail = self.read_formation(context, image)
                target = [0, 0, 1, 1]
                if mode == 'edit':
                    target = self._edit_target(context, image, detail, params)
                    if target is None:
                        return None
                elif mode == 'start':
                    self.require_slots(detail, page='formation')
                    target = self._box(context, image, 'AXActionLabel_start')
                return None if context.tasker.stopping else self.AnalyzeResult(box=target, detail=detail)
            if mode == 'scroll':
                if params.get('page') != 'formation':
                    return None
                self._require_page(context, image, params['page'])
                return None if context.tasker.stopping else self.AnalyzeResult(
                    box=[0, 0, 1, 1], detail=dict(page='formation'))
            if mode == 'action':
                name = params.get('action_name')
                pages = {'challenge': 'boss_detail', 'cancel': 'formation', 'abandon': 'paused',
                         'abandon_confirm': 'abandon', 'character_detail_confirm': 'character_detail'}
                if name not in pages:
                    return None
                self._require_page(context, image, pages[name])
                box = self._box(context, image, 'AXActionLabel_' + name)
                target = [box[0] + box[2] // 2, box[1] + box[3] // 2, 1, 1]
                return None if context.tasker.stopping else self.AnalyzeResult(
                    box=target, detail=dict(page=pages[name], action=name))
            if mode == 'opening_read':
                state = self.read_paused(context, image)
                expected = {key: params[key] for key in ('unit_ids', 'sets', 'auto', 'battle_speed') if key in params}
                if any(state[key] != value for key, value in expected.items()):
                    return None
                return None if context.tasker.stopping else self.AnalyzeResult(box=[0, 0, 1, 1], detail=state)
            if mode in ('opening_auto', 'opening_set', 'opening_speed', 'opening_resume'):
                state = self.read_paused(context, image)
                controls = self.paused['controls']
                if any(state[key] != params[key] for key in ('unit_ids', 'sets', 'auto', 'battle_speed')
                       if key in params):
                    return None
                target = [0, 0, 1, 1]
                if mode == 'opening_auto':
                    if (type(params.get('previous')) is not bool or type(params.get('desired')) is not bool
                            or params['previous'] is params['desired'] or state['auto'] is not params['previous']):
                        return None
                    target = controls['auto']
                elif mode == 'opening_set':
                    slot = params.get('slot')
                    if (type(slot) is not int or not 0 <= slot < 5 or type(params.get('previous')) is not bool
                            or type(params.get('desired')) is not bool or params['previous'] is params['desired']
                            or state['sets'][slot] is not params['previous']):
                        return None
                    target = [controls['set_slot_base'][0] + 116 * slot, controls['set_slot_base'][1], 6, 6]
                elif mode == 'opening_speed':
                    target = controls['speed']
                else:
                    target = controls['resume']
                return None if context.tasker.stopping else self.AnalyzeResult(box=list(target), detail=state)
            if mode == 'battle_read':
                state = self.read_battle(context, image)
                expected = {key: params[key] for key in ('unit_ids', 'sets', 'auto') if key in params}
                if any(state[key] != value for key, value in expected.items()):
                    return None
                return None if context.tasker.stopping else self.AnalyzeResult(box=[0, 0, 1, 1], detail=state)
            return None
        except Exception as exc:
            self.last_error = str(exc) or type(exc).__name__
            return None

    def _edit_target(self, context, image, detail, params):
        action = params.get('action')
        if action == 'clear':
            if detail['member_count'] != params.get('count') or not detail['member_count']:
                return None
            box = next(box for box in reversed(detail['boxes']) if box)
            return [box[0] + box[2] // 2, box[1] + box[3] // 2, 1, 1]
        if action == 'add':
            uid = params.get('unit_id')
            if uid not in self.team or uid in detail['unit_ids'] or detail['member_count'] >= 5:
                return None
            hits = [(row, roi) for roi in self.formation['candidates']
                    if (row := self.match(image, uid, roi))]
            if len(hits) != 1 or not box_inside(hits[0][0]['box'], hits[0][1]):
                return None
            box = hits[0][0]['box']
            return [box[0] + box[2] // 2, box[1] + box[3] // 2, 1, 1]
        return None


class NativeAxisRunner:
    def __init__(self, tasker, directory, request, calibration):
        self.tasker = tasker
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.request = request
        self.calibration = calibration
        self.characters = None
        self.sequence = 0
        self.inputs = []
        self.battle_start = 'not_sent'

    def checkpoint(self):
        native._check_receipt(self.tasker)

    def configure(self):
        if self.tasker.resource.override_pipeline(build_pipeline(self.calibration)) is False:
            raise RuntimeError('axis_runner_switch_pipeline_rejected')
        self.characters = AxisCharacters(self.request, self.calibration)
        resource = getattr(self.tasker, '_resource_holder', None) or self.tasker.resource
        if not resource.register_custom_recognition('AxisCharacters', self.characters):
            raise RuntimeError('axis_runner_character_callback_registration_failed')

    def run(self, node, *, click=False):
        self.checkpoint()
        starting = click and node == 'AXStartBattle'
        if starting:
            self.battle_start = 'unknown'
        try:
            result = native.run(self.tasker, node, reset_hits=((node,) if click else ()))
        except native.NativeInputNotSent:
            if starting:
                self.battle_start = 'not_sent'
            raise
        self.sequence += 1
        stem = self.directory / f'{self.sequence:03d}-{node}'
        stem.with_suffix('.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        frame = self.tasker.controller.cached_image
        if frame is not None:
            native.write_png(stem.with_suffix('.png'), frame)
        if click:
            try:
                native.require_native_input(result, (node,))
            except native.NativeInputNotSent:
                if starting:
                    self.battle_start = 'not_sent'
                raise
            self.inputs.append(node)
            if starting:
                self.battle_start = 'sent'
        if result['native_ok'] is not True:
            raise RuntimeError('axis_runner_page_unknown:' + node)
        return result

    def choose(self, names, *, timeout=10000):
        names = ['LabyDisconnect6002Observed', *(name for name in names if name != 'LabyDisconnect6002Observed')]
        nodes = {'AXChoose': dict(recognition='DirectHit', action='DoNothing', next=names + ['AXUnknown'],
            timeout=timeout, pre_delay=0, post_delay=0),
            'AXUnknown': dict(recognition='DirectHit', action='DoNothing', next=[], pre_delay=0, post_delay=0)}
        self.tasker.resource.override_pipeline(nodes)
        result = self.run('AXChoose')
        hit = result['nodes'][-1]['name']
        if hit == 'LabyDisconnect6002Observed':
            raise RuntimeError('axis_runner_disconnected_6002')
        return hit

    def wait(self, names, *, seconds=30):
        end = min(time.monotonic() + seconds, native.RUN_DEADLINE.get())
        token = native.RUN_DEADLINE.set(end)
        try:
            while time.monotonic() < end:
                hit = self.choose(names)
                if time.monotonic() >= end:
                    break
                if hit != 'AXUnknown':
                    return hit
                time.sleep(max(0, min(.3, end - time.monotonic())))
            raise RuntimeError('axis_runner_page_timeout:' + ','.join(names))
        finally:
            native.RUN_DEADLINE.reset(token)

    def _read_team(self):
        return _detail(self.run('AXReadTeam'))

    def _click_edit(self, **params):
        if self.tasker.resource.override_pipeline(
                {'AXEditTeam': dict(custom_recognition_param=dict(mode='edit', **params))}) is False:
            raise RuntimeError('axis_runner_switch_pipeline_rejected')
        self.run('AXEditTeam', click=True)

    def _read_team_after_edit(self, previous_count, *, adding_uid=None):
        expected = previous_count + (1 if adding_uid is not None else -1)
        deadline = time.monotonic() + 5
        while True:
            team = self._read_team()
            if team['member_count'] == expected:
                if adding_uid is None or adding_uid in team['unit_ids']:
                    return team
            if time.monotonic() >= deadline:
                raise RuntimeError('axis_runner_edit_readback_unknown')
            self.checkpoint()
            time.sleep(.05)

    def _list_position(self):
        frame = self.tasker.controller.cached_image
        if frame is None or frame.shape != HUD:
            raise RuntimeError('axis_runner_list_position_unknown')
        return scrollbar(frame, 'battle', include_geometry=True)

    def _guard_frame(self):
        """Page-guard one fresh formation frame; scanning never needs the team."""
        self.run('AXPage_formation')
        frame = self.tasker.controller.cached_image
        if frame is None or frame.shape != HUD:
            raise RuntimeError('axis_runner_frame_unknown')
        return frame

    def _reset_list(self, *, find=None):
        """Scroll to the absolute list top; True only when `find` was actually seen."""
        for _ in range(24):
            geometry = self._list_position()
            at_top = (geometry['position'] is not None and geometry['position'] <= .06) or (
                geometry['position'] is None and geometry['can_scroll'] is False)
            if find is not None:
                frame = self._guard_frame()
                if self._candidate(frame, find[0], hint_only=True):
                    return True
                if geometry['absolute_top'] is None or geometry['absolute_top'] <= find[1]:
                    find = None
            if at_top:
                return False
            before = geometry['absolute_top']
            if before is None:
                raise RuntimeError('axis_runner_list_position_unknown')
            self.run('AXScrollTop', click=True)
            self.run('AXPage_formation')
            after = self._list_position()['absolute_top']
            if after is None or after >= before:
                raise RuntimeError('axis_runner_list_unchanged_no_retry')
        raise RuntimeError('axis_runner_list_top_not_verified')

    def _next_list(self):
        geometry = self._list_position()
        if geometry['position'] is None and geometry['can_scroll'] is False:
            return False
        if geometry['position'] is not None and geometry['position'] >= .98:
            return False
        before = geometry['absolute_top']
        if before is None:
            raise RuntimeError('axis_runner_list_position_unknown')
        self.run('AXScrollNext', click=True)
        self.run('AXPage_formation')
        after = self._list_position()['absolute_top']
        if after is None or after <= before:
            raise RuntimeError('axis_runner_list_unchanged_no_retry')
        return True

    def _candidate(self, frame, uid, *, hint_only=False):
        matches = [(row, roi) for roi in self.calibration['formation']['candidates']
                   if (row := self.characters.match(frame, uid, roi))]
        if len(matches) > 1 and not hint_only:
            raise RuntimeError('axis_runner_candidate_ambiguous')
        if len(matches) != 1:
            return False
        candidate, roi = matches[0]
        box = candidate['box']
        if box_inside(box, roi) and box[1] + box[3] < roi[1] + roi[3]:
            return True
        visible = [box[0], box[1], box[2], roi[1] + roi[3] - box[1]]
        if hint_only or (box[1] + box[3] >= roi[1] + roi[3] and box_inside(visible, roi)):
            return False
        raise RuntimeError('axis_runner_candidate_clipped')

    def _find_unit(self, uid, later, hints):
        near = hints.pop(uid, None)
        if near is not None and self._reset_list(find=(uid, near)):
            return True
        self._reset_list()
        for page_index in range(48):
            frame = self._guard_frame()
            if self._candidate(frame, uid):
                return True
            if later:
                top = scrollbar(frame, 'battle', include_geometry=True)['absolute_top']
                if top is not None:
                    for other in later:
                        if other not in hints and self._candidate(frame, other, hint_only=True):
                            hints[other] = top
            if page_index == 47 or not self._next_list():
                return False
        return False

    def form_team(self):
        team = self._read_team()
        try:
            self.characters.require_slots(team, page='formation')
            return team
        except RuntimeError:
            pass
        for _ in range(5):
            if team['member_count'] == 0:
                break
            self._click_edit(action='clear', count=team['member_count'])
            team = self._read_team_after_edit(team['member_count'])
        if team['member_count'] != 0:
            raise RuntimeError('axis_runner_team_not_cleared')
        units = units_of(self.request)
        hints = {}
        for index, uid in enumerate(units):
            expected_slot = 4 - index
            if not self._find_unit(uid, [other for other in units[index + 1:]], hints):
                raise RuntimeError('axis_runner_character_not_found:' + str(uid))
            self._click_edit(action='add', unit_id=uid)
            team = self._read_team_after_edit(team['member_count'], adding_uid=uid)
            if team['unit_ids'][expected_slot] != uid:
                raise RuntimeError('axis_runner_add_readback_unknown')
        team = self._read_team()
        self.characters.require_slots(team, page='formation')
        return team

    def read_clock(self):
        return parse_clock(_raw_word(self.run('AXBattleClock')))

    def _read_opening(self):
        return _detail(self.run('AXOpeningRead'))

    def _toggle(self, node, *, params, confirmed):
        if self.tasker.resource.override_pipeline({
                node: dict(custom_recognition_param=params),
                'AXOpeningConfirmed': dict(custom_recognition_param=dict(mode='opening_read', **confirmed))}) is False:
            raise RuntimeError('axis_runner_switch_pipeline_rejected')
        reading = _detail(self.run(node, click=True))
        if any(reading.get(key) != value for key, value in confirmed.items()):
            raise RuntimeError('axis_runner_switch_readback_unknown')
        return reading

    def _apply_opening(self, state):
        target_auto = self.request['auto']
        target_sets = {int(unit): value for unit, value in self.request['set_by_unit'].items()}
        actions = []

        def controls(source):
            return {key: (list(source[key]) if key == 'sets' else source[key])
                    for key in ('unit_ids', 'sets', 'auto', 'battle_speed')}

        def auto(desired):
            previous = state['auto']
            if previous is desired:
                return state
            current = controls(state)
            reading = self._toggle('AXOpeningAuto',
                params=dict(mode='opening_auto', previous=previous, desired=desired, **current),
                confirmed=dict(current, auto=desired))
            actions.append(dict(control='auto', previous=previous, target=desired))
            return reading

        def sets(slot, desired):
            previous = state['sets'][slot]
            if previous is desired:
                return state
            current = controls(state)
            after = list(current['sets'])
            after[slot] = desired
            reading = self._toggle('AXOpeningSet',
                params=dict(mode='opening_set', slot=slot, previous=previous, desired=desired, **current),
                confirmed=dict(current, sets=after))
            actions.append(dict(control='set', unit_id=state['unit_ids'][slot], slot=slot,
                previous=previous, target=desired))
            return reading

        def speed():
            previous = state['battle_speed']
            desired = SPEED_CYCLE[previous]
            current = controls(state)
            reading = self._toggle('AXOpeningSpeed',
                params=dict(mode='opening_speed', **current),
                confirmed=dict(current, battle_speed=desired))
            actions.append(dict(control='speed', previous=previous, target=desired))
            return reading

        if not target_auto:
            state = auto(False)
        for slot in range(5):
            state = sets(slot, target_sets[state['unit_ids'][slot]])
        if target_auto:
            state = auto(True)
        for _ in range(3):
            if state['battle_speed'] == self.request['battle_speed']:
                break
            state = speed()
        if state['battle_speed'] != self.request['battle_speed']:
            raise RuntimeError('axis_runner_speed_readback_unknown')
        final = self._read_opening()
        display = slots_of(self.request)
        expected = dict(unit_ids=display, sets=[target_sets[uid] for uid in display],
            auto=target_auto, battle_speed=self.request['battle_speed'])
        if any(final[key] != value for key, value in expected.items()):
            raise RuntimeError('axis_runner_opening_readback_mismatch')
        return final, actions

    def resume_battle(self, opening, *, timeout=15):
        expected = {key: (list(opening[key]) if key == 'sets' else opening[key])
                    for key in ('unit_ids', 'sets', 'auto', 'battle_speed')}
        if self.tasker.resource.override_pipeline({
                'AXOpeningResume': dict(custom_recognition_param=dict(mode='opening_resume', **expected)),
                'AXResumeConfirmed': dict(custom_recognition_param=dict(mode='battle_read',
                    unit_ids=opening['unit_ids'], sets=list(opening['sets']), auto=opening['auto']))}) is False:
            raise RuntimeError('axis_runner_switch_pipeline_rejected')
        self.run('AXOpeningResume', click=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.checkpoint()
            try:
                return _detail(self.run('AXResumeConfirmed'))
            except RuntimeError:
                time.sleep(.25)
        raise RuntimeError('axis_runner_resume_unverified')

    def cleanup(self):
        """Best-effort return to the training-ground list; never retries a failed input."""
        evidence = dict(attempted=True, page=None)
        try:
            for _ in range(3):
                hit = self.choose(['AXPage_boss_detail', 'AXPage_training_list', 'AXPage_formation',
                    'AXPage_battle', 'AXPage_paused', 'AXPage_abandon', 'AXPage_character_detail'], timeout=4000)
                evidence['page'] = hit
                if hit in ('AXPage_boss_detail', 'AXPage_training_list'):
                    return evidence
                if hit == 'AXPage_character_detail':
                    self.run('AXDetailConfirm', click=True)
                    continue
                if hit == 'AXPage_formation':
                    self.run('AXCancel', click=True)
                    self.wait(['AXPage_boss_detail'], seconds=8)
                    continue
                if hit == 'AXPage_battle':
                    self.run('AXOpenMenu', click=True)
                    self.wait(['AXPage_paused'], seconds=8)
                    continue
                if hit == 'AXPage_paused':
                    self.run('AXAbandon', click=True)
                    self.wait(['AXPage_abandon'], seconds=8)
                    continue
                if hit == 'AXPage_abandon':
                    self.run('AXAbandonConfirm', click=True)
                    self.wait(['AXPage_training_list'], seconds=15)
                    continue
                break
        except Exception as exc:
            evidence['error'] = str(exc) or type(exc).__name__
        return evidence

    def run_startup(self):
        """Return a data-only result; never raises after cleanup."""
        result = dict(outcome='stopped', supported_chain_complete=False, battle_start='not_sent',
            inputs=[], axis_steps=len(self.request['axis']), team=None, opening=None, actions=[],
            resumed=None, pause_seconds=None, cleanup=None, stars_verified=False)
        try:
            self.configure()
            page = self.wait(['AXPage_boss_detail', 'AXPage_formation', 'AXPage_battle', 'AXPage_paused',
                'AXPage_abandon', 'AXPage_training_list'], seconds=5)
            result['start_page'] = page
            if page != 'AXPage_boss_detail':
                raise RuntimeError('axis_runner_start_page_invalid:' + page)
            self.run('AXChallenge', click=True)
            self.wait(['AXPage_formation'], seconds=40)
            result['team'] = self.form_team()
            self.run('AXStartBattle', click=True)
            self.wait(['AXPage_battle'], seconds=45)
            remaining = self.read_clock()
            result['pause_seconds'] = remaining
            if not OPENING_MIN_SECONDS < remaining <= OPENING_MAX_SECONDS:
                raise RuntimeError('axis_runner_opening_window_missed:' + str(remaining))
            result['battle_start'] = self.battle_start
            self.run('AXOpenMenu', click=True)
            self.wait(['AXPage_paused'], seconds=10)
            opening = self._read_opening()
            result['opening_before'] = opening
            final, actions = self._apply_opening(opening)
            result.update(opening=final, actions=actions)
            result['resumed'] = self.resume_battle(final)
            result['outcome'] = 'complete'
            result['supported_chain_complete'] = True
        except Exception as exc:
            result['error'] = str(exc) or type(exc).__name__
            if self.battle_start == 'sent' or self.inputs:
                result['cleanup'] = self.cleanup()
        result['inputs'] = list(self.inputs)
        result['battle_start'] = self.battle_start
        if self.characters is not None and result['outcome'] != 'complete':
            result['character_error'] = self.characters.last_error
        return result








