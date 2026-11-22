"""Axis runner native port for the training-ground startup and axis execution.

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

from . import native, player_log
from .axis_contract import BOSS_UNIT_ID, slots_of, units_of
from .frame_recognition import same_frame_context
from .labyrinth.character_recognition import load_character_pack, scrollbar

HUD = (720, 1280, 3)
CLOCK = re.compile(r'^(?:1[:：][0-5][0-9]|0[:：][0-5][0-9])$')
BADGE_SIZES = range(34, 49)
# Pausing later than this leaves the training-ground opening state unproven.
OPENING_MIN_SECONDS = 84
OPENING_MAX_SECONDS = 90
# The opening pause happens at 84 < remaining <= 90 and the menu/resume reads
# consume about a second, so a saved step above 85 can never be reached.
MAX_EXECUTABLE_SECONDS = 85
SPEED_CYCLE = {1: 2, 2: 4, 4: 1}
# Battle-time polling cannot keep up with 4x (about 250 ms per game second).
EXECUTION_SPEEDS = (1, 2)
# Result/summary field OCR markers: the profile only carries their ROIs.
# The WIN! title art is stylised and scores lower than the plain page labels.
RESULT_FIELDS = {
    'title_result': dict(node='AXResultTitleResult', source='title', expected=r'^RESULT$',
        threshold=.9, floor=.9),
    'title_win': dict(node='AXResultTitleWin', source='title',
        expected=r'^(?:[Ww][Ii][Nn][!！]?|[Ll][Oo][Ss][Ee][!！]?)$', threshold=.8, floor=.8),
    'damage': dict(node='AXResultDamage', source='damage', expected=r'^\d{1,12}$',
        threshold=.9, floor=.9),
    'score': dict(node='AXResultScore', source='score', expected=r'^\d{1,12}$',
        threshold=.9, floor=.9),
    'ratio': dict(node='AXResultRatio', source='ratio', expected=r'^\d{1,3}(?:\.\d{1,2})?%$',
        threshold=.9, floor=.9),
}
# The gold "就绪" badge hides while a skill cut-in plays, the TP gauge stays
# readable; poll it instead of a template that disappears several times a battle.
TICK_SLEEP = .04
TICK_NODE_TIMEOUT = 600
ACTION_NODE_TIMEOUT = 800
# MaaFramework sleeps to keep at least rate_limit between recognition rounds
# (default 1000 ms). The guarded tap nodes must retry inside one battle second,
# and the clock wait keeps re-capturing inside one node instead of one Python
# round trip per poll.
ACTION_RATE_LIMIT = 30
WAIT_RATE_LIMIT = 30
WAIT_NODE_TIMEOUT = 3000
# A cut-in can flash the clock HUD for a moment; a few unreadable reads are not
# a page loss, but a sustained run of failures stops the run.
MAX_READ_FAILURES = 6
# A cut-in freezes the clock and ignores taps. While the clock still shows the
# target second the same tap may be repeated; past that second it is a miss.
UB_READBACK_SECONDS = 4.0
UB_MAX_TAPS = 3
MAX_REFUSED_TAPS = 4
AUTO_READBACK_SECONDS = 3.0
AUTO_MAX_ATTEMPTS = 3
PAUSE_SECONDS = 4
PAUSE_MAX_ATTEMPTS = 3
BATTLE_END_SECONDS = 20
RESULT_SECONDS = 210
RETURN_SECONDS = 30
# 90 game seconds of battle plus real-time cut-in pauses that freeze the clock.
BATTLE_BUDGET_SECONDS = 300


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


def _custom(mode, *, click=False, next_nodes=(), timeout=15000, rate_limit=None, **params):
    node = dict(recognition='Custom', custom_recognition='AxisCharacters',
                custom_recognition_param=dict(mode=mode, **params), action='Click' if click else 'DoNothing',
                target=True, next=list(next_nodes), timeout=timeout, pre_delay=0, post_delay=300 if click else 0,
                on_error=[])
    if rate_limit is not None:
        node['rate_limit'] = rate_limit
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
    result = pages['result']
    for index, label in enumerate(result['labels']):
        nodes[f'AXLabel_result_{index}'] = _node(label)
    nodes['AXPage_result'] = _group(
        f'AXLabel_result_{index}' for index in range(len(result['labels'])))
    for key, marker in RESULT_FIELDS.items():
        nodes[marker['node']] = dict(recognition='OCR', roi=_roi(list(result['fields'][key])),
            expected=marker['expected'], threshold=marker['threshold'], action='DoNothing', next=[],
            timeout=1000, pre_delay=0, post_delay=0)
    nodes['AXResultRead'] = _custom('result_read')
    # Anchored by the two OCR labels; the button itself does not OCR, so the
    # calibrated point is only ever clicked from the calibrated result page.
    nodes['AXResultNext'] = _group(['AXPage_result'], action='Click',
        target=_roi(list(result['next_step'])), max_hit=1, timeout=5000, post_delay=600)
    # These nodes re-capture while they recognize. MaaFramework's default
    # rate_limit (1000 ms) is longer than the action timeout, which would turn
    # every guarded click into a single attempt; a short limit makes the node
    # retry a few times inside the same target second.
    nodes['AXBattleTick'] = _custom('tick', timeout=TICK_NODE_TIMEOUT)
    # Wait node: keeps re-capturing inside one Maa task (short rate limit) until
    # the countdown reaches or passes the target second, then returns that frame
    # as a tick so the executor can tell "hit" from "missed by a slow read".
    nodes['AXBattleWait'] = _custom('wait_tick', timeout=WAIT_NODE_TIMEOUT,
        rate_limit=WAIT_RATE_LIMIT)
    nodes['AXUbFire'] = _custom('ub_fire', click=True, timeout=ACTION_NODE_TIMEOUT,
        rate_limit=ACTION_RATE_LIMIT)
    nodes['AXBattleAuto'] = _custom('battle_auto', click=True, timeout=ACTION_NODE_TIMEOUT,
        rate_limit=ACTION_RATE_LIMIT)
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
        self.result = calibration['pages']['result']
        self.formation = calibration['formation']
        self.tp_bars = self.battle['ub']['tp_bars']
        self.ub_targets = self.battle['ub']['targets']
        self.tp_ready = self.battle['ub']['ready_fraction']
        self.tp_idle = self.battle['ub']['idle_fraction']
        self.battle_auto_target = self.battle['controls']['auto']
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

    def _word(self, context, image, name, *, floor=.9):
        seen = context.run_recognition(name, image)
        raw = getattr(seen, 'raw_detail', None) if seen is not None and getattr(seen, 'hit', False) is True else None
        words = raw.get('filtered') if type(raw) is dict else None
        if (type(words) is not list or len(words) != 1 or type(words[0]) is not dict
                or type(words[0].get('text')) is not str or raw.get('best') != words[0]
                or type(words[0].get('score')) not in (int, float)
                or not math.isfinite(words[0]['score']) or not floor <= words[0]['score'] <= 1):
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

    # ---- battle tick ---------------------------------------------------
    def _tp_fraction(self, image, slot):
        x, y, width, height = self.tp_bars[slot]
        crop = image[y:y + height, x:x + width]
        if crop.shape[0] != height or crop.shape[1] != width:
            raise RuntimeError('axis_runner_tick_frame_invalid')
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        filled = ((hsv[:, :, 0] >= 85) & (hsv[:, :, 0] <= 100)
                  & (hsv[:, :, 1] >= 150) & (hsv[:, :, 2] >= 200))
        return float((filled.mean(axis=0) > .5).mean())

    def read_tick(self, context, image):
        """One battle read: clock, per-slot tappable UB, AUTO, or battle end.

        A momentarily unreadable clock, gauge or AUTO switch is returned as an
        unconfirmed field instead of failing the node: in the owner-bound path a
        failed nested node blocks the borrowed context for the whole run.
        """
        if self._hit(context, image, 'AXLabel_battle_0'):
            try:
                remaining = parse_clock(self._word(context, image, 'AXBattleClock'))
            except RuntimeError:
                remaining = None
            ready, evidence = [], []
            for slot in range(5):
                fraction = self._tp_fraction(image, slot)
                if fraction >= self.tp_ready:
                    ready.append(True)
                elif fraction <= self.tp_idle:
                    ready.append(False)
                else:
                    ready.append(None)
                evidence.append(round(fraction, 3))
            auto = [value for value, template in self.battle_auto.items()
                    if (score := self._score(image, template, self.battle['auto_on']['roi']))
                    is not None and score >= .9]
            return dict(page='battle', paused=False, result=False, remaining_seconds=remaining,
                ub_ready=ready, ub_fractions=evidence, auto=auto[0] if len(auto) == 1 else None,
                same_frame=True, source='maa',
                frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())
        if self._hit(context, image, 'AXPage_result'):
            return dict(page='result', paused=False, result=True, same_frame=True, source='maa',
                frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())
        return dict(page='unknown', paused=False, result=False, same_frame=True, source='maa',
            frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())

    def read_result(self, context, image):
        """Read the result page. Unreadable fields degrade to unconfirmed."""
        self._require_page(context, image, 'result')
        detail = dict(page='result', title=None, victory=None, damage=None, score=None,
            ratio=None, unconfirmed=[], same_frame=True, source='maa',
            frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest())
        words = {}
        for key, marker in RESULT_FIELDS.items():
            try:
                words[key] = self._word(context, image, marker['node'], floor=marker['floor'])
            except RuntimeError:
                words[key] = None
        win = words['title_win']
        if win is not None:
            text = win.replace('！', '!')
            detail['title'] = text
            upper = text.upper()
            detail['victory'] = (True if upper.startswith('WIN')
                                 else False if upper.startswith('LOSE') else None)
        elif words['title_result'] is not None:
            # "RESULT" is the ending without a victory banner; it is not a defeat call.
            detail['title'] = words['title_result']
        else:
            detail['unconfirmed'].append('title')
        for key, cast in (('damage', int), ('score', int)):
            if words[key] is None:
                detail['unconfirmed'].append(key)
            else:
                detail[key] = cast(words[key])
        if words['ratio'] is None:
            detail['unconfirmed'].append('ratio')
        else:
            detail['ratio'] = words['ratio']
        return detail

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
            if mode in ('tick', 'ub_fire', 'battle_auto'):
                state = self.read_tick(context, image)
                target = [0, 0, 1, 1]
                if mode == 'ub_fire':
                    slot, remaining = params.get('slot'), params.get('remaining_seconds')
                    if (type(slot) is not int or not 0 <= slot < 5 or type(remaining) is not int
                            or state.get('result') is True or state['remaining_seconds'] != remaining
                            or state['ub_ready'][slot] is not True):
                        return None
                    target = _roi(list(self.ub_targets[slot]))
                elif mode == 'battle_auto':
                    previous, desired = params.get('previous'), params.get('desired')
                    remaining = params.get('remaining_seconds')
                    if (type(previous) is not bool or type(desired) is not bool
                            or previous is desired or type(remaining) is not int
                            or state.get('result') is True or state['remaining_seconds'] != remaining
                            or state['auto'] is not previous):
                        return None
                    target = _roi(list(self.battle_auto_target))
                return None if context.tasker.stopping else self.AnalyzeResult(box=target, detail=state)
            if mode == 'wait_tick':
                target = params.get('target')
                if type(target) is not int or not 0 <= target <= 90:
                    return None
                state = self.read_tick(context, image)
                if state.get('result') is True:
                    return None if context.tasker.stopping else self.AnalyzeResult(
                        box=[0, 0, 1, 1], detail=state)
                remaining = state.get('remaining_seconds')
                if remaining is None or remaining > target:
                    # Too early or unreadable: keep re-capturing inside this node.
                    return None
                return None if context.tasker.stopping else self.AnalyzeResult(
                    box=[0, 0, 1, 1], detail=state)
            if mode == 'result_read':
                detail = self.read_result(context, image)
                return None if context.tasker.stopping else self.AnalyzeResult(box=[0, 0, 1, 1], detail=detail)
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


class AxisBattleFinished(RuntimeError):
    """The battle reached its result page before the axis was finished."""

    def __init__(self, tick, *, step=None):
        super().__init__('axis_runner_battle_finished_early')
        self.tick = tick
        self.step = step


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
        # Stage 2: executing the saved axis inside the battle.
        self.current_auto = None
        self.current_sets = {}
        self.current_remaining = None
        self.current_pending = None
        self.axis_rows = []
        self.axis_evidence = None
        self.set_actions = []
        self.tick_count = 0
        self.tick_times = []
        self.tick_clocks = []
        self.read_failures = 0
        self.axis_deadline = float('inf')

    def checkpoint(self):
        native._check_receipt(self.tasker)

    def configure(self):
        nodes = build_pipeline(self.calibration)
        if self.tasker.resource.override_pipeline(nodes) is False:
            rejected = [name for name in nodes
                        if self.tasker.resource.override_pipeline({name: nodes[name]}) is False]
            raise RuntimeError('axis_runner_switch_pipeline_rejected:' + ','.join(rejected[:6]))
        self.characters = AxisCharacters(self.request, self.calibration)
        resource = getattr(self.tasker, '_resource_holder', None) or self.tasker.resource
        if not resource.register_custom_recognition('AxisCharacters', self.characters):
            raise RuntimeError('axis_runner_character_callback_registration_failed')

    def run(self, node, *, click=False, record=True, tolerate_failure=False):
        self.checkpoint()
        starting = click and node == 'AXStartBattle'
        if starting:
            self.battle_start = 'unknown'
        try:
            result = native.run(self.tasker, node, reset_hits=((node,) if click else ()),
                tolerate_failure=tolerate_failure)
        except native.NativeInputNotSent:
            if starting:
                self.battle_start = 'not_sent'
            raise
        if record or click:
            self.save_receipt(node, result)
        if result['native_ok'] is not True and tolerate_failure:
            # A single guarded Click node with no next/on_error can only fail
            # before its action: the recognition did not hit, so no input was
            # sent and the executor may retry inside the same target second.
            raise native.NativeInputNotSent(result, 'axis_runner_node_not_sent')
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

    def save_receipt(self, node, result):
        self.sequence += 1
        stem = self.directory / f'{self.sequence:03d}-{node}'
        stem.with_suffix('.json').write_text(json.dumps(result, ensure_ascii=False, indent=2),
            encoding='utf-8')
        frame = self.tasker.controller.cached_image
        if frame is not None:
            native.write_png(stem.with_suffix('.png'), frame)
        return stem

    def save_frame(self, label, detail=None):
        """One frame plus optional detail without a native task receipt."""
        self.sequence += 1
        stem = self.directory / f'{self.sequence:03d}-{label}'
        if detail is not None:
            stem.with_suffix('.json').write_text(
                json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
        frame = self.tasker.controller.cached_image
        if frame is not None:
            native.write_png(stem.with_suffix('.png'), frame)
        return stem

    def choose(self, names, *, timeout=10000):
        nodes = {'AXChoose': dict(recognition='DirectHit', action='DoNothing', next=names + ['AXUnknown'],
            timeout=timeout, pre_delay=0, post_delay=0),
            'AXUnknown': dict(recognition='DirectHit', action='DoNothing', next=[], pre_delay=0, post_delay=0)}
        self.tasker.resource.override_pipeline(nodes)
        result = self.run('AXChoose')
        return result['nodes'][-1]['name']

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

    def _apply_state(self, state, *, target_auto, target_sets, target_speed, actions=None):
        """Set the paused controls to an absolute state; every change is read back.

        AUTO is disabled before SET changes and re-enabled afterwards, matching
        the verified stage-1 opening order. `target_speed` is only passed at the
        opening; battle-time SET steps never change the running speed.
        """
        actions = actions if actions is not None else []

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
        if target_speed is not None:
            for _ in range(3):
                if state['battle_speed'] == target_speed:
                    break
                state = speed()
            if state['battle_speed'] != target_speed:
                raise RuntimeError('axis_runner_speed_readback_unknown')
        final = self._read_opening()
        display = slots_of(self.request)
        expected = dict(unit_ids=display, sets=[target_sets[uid] for uid in display],
            auto=target_auto, battle_speed=self.request['battle_speed'])
        if any(final[key] != value for key, value in expected.items()):
            raise RuntimeError('axis_runner_opening_readback_mismatch')
        return final, actions

    def _apply_opening(self, state):
        target_auto = self.request['auto']
        target_sets = {int(unit): value for unit, value in self.request['set_by_unit'].items()}
        return self._apply_state(state, target_auto=target_auto, target_sets=target_sets,
            target_speed=self.request['battle_speed'])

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

    # ---- battle-time axis execution ------------------------------------
    def _tick(self):
        started = time.monotonic()
        self.tick_count += 1
        try:
            detail = _detail(self.run('AXBattleTick', record=False))
        except BaseException:
            self.tick_times.append((time.monotonic() - started) * 1000)
            self.tick_clocks.append(None)
            raise
        self.tick_times.append((time.monotonic() - started) * 1000)
        self.current_remaining = detail.get('remaining_seconds')
        self.tick_clocks.append(self.current_remaining)
        return detail

    def _poll_tick(self):
        """One usable battle read; unreadable frames stay transient for a while."""
        tick = self._tick()
        if (tick.get('page') == 'battle' and tick.get('result') is not True
                and tick.get('remaining_seconds') is not None
                and tick.get('auto') is not None):
            self.read_failures = 0
            return tick
        if tick.get('result') is True:
            raise AxisBattleFinished(tick)
        self.read_failures += 1
        if self.read_failures <= MAX_READ_FAILURES:
            return None
        self.save_frame('tick-unreadable', dict(tick=tick, failures=self.read_failures))
        raise RuntimeError('axis_runner_tick_page_unknown')

    def _param(self, node, params):
        if self.tasker.resource.override_pipeline(
                {node: dict(custom_recognition_param=params)}) is False:
            raise RuntimeError('axis_runner_switch_pipeline_rejected')

    def _wait_second(self, target):
        """Wait for the exact target second; a passed second is a miss, not a retry.

        The wait node re-captures inside one Maa task (short rate limit) and ends
        as soon as a readable frame is at or past the target second, so a slow
        read or a long cut-in can never silently skip the target.
        """
        while True:
            self.checkpoint()
            if time.monotonic() > self.axis_deadline:
                raise RuntimeError('axis_runner_axis_timeout')
            self._param('AXBattleWait', dict(mode='wait_tick', target=target))
            try:
                tick = _detail(self.run('AXBattleWait', record=False, tolerate_failure=True))
            except native.NativeInputNotSent:
                tick = self._poll_tick()
                if tick is None:
                    continue
            if tick.get('result') is True:
                raise AxisBattleFinished(tick)
            remaining = tick['remaining_seconds']
            if remaining == target:
                return tick
            if remaining < target:
                self.save_frame('missed-second', dict(target=target, tick=tick))
                raise RuntimeError(f'axis_runner_miss:passed_second:{target}:{remaining}')

    def _steps(self):
        display = slots_of(self.request)
        order = units_of(self.request)
        auto = self.request['auto']
        sets = {int(unit): bool(value) for unit, value in self.request['set_by_unit'].items()}
        rows = []
        for index, row in enumerate(self.request['axis']):
            auto = auto if row['auto'] is None else row['auto']
            for unit, value in row['set_by_unit'].items():
                sets[int(unit)] = bool(value)
            unit_id = row['unit_id']
            rows.append(dict(index=index, remaining_seconds=row['remaining_seconds'],
                unit_id=unit_id,
                slot=None if unit_id == BOSS_UNIT_ID else display.index(unit_id),
                auto=auto, sets={uid: sets[uid] for uid in order}))
        return rows

    @staticmethod
    def _groups(rows):
        groups = []
        for row in rows:
            if groups and groups[-1][0]['remaining_seconds'] == row['remaining_seconds']:
                groups[-1].append(row)
            else:
                groups.append([row])
        return groups

    def _axis_evidence(self, executed, total, *, early=False):
        times = self.tick_times
        slowest = sorted(range(len(times)), key=lambda index: times[index], reverse=True)[:5]
        return dict(executed=list(executed), total=total, early_end=early, ticks=len(times),
            max_tick_ms=round(max(times), 1) if times else None,
            mean_tick_ms=round(sum(times) / len(times), 1) if times else None,
            slowest_ticks=[dict(tick_ms=round(times[index], 1),
                remaining_seconds=self.tick_clocks[index]) for index in slowest],
            remaining_seconds=self.current_remaining, set_actions=list(self.set_actions))

    def run_axis(self, resumed):
        """Execute the saved axis second by second; same-second rows keep row order."""
        display = slots_of(self.request)
        self.current_auto = resumed['auto']
        self.current_sets = {uid: flag for uid, flag in zip(display, resumed['sets'])}
        rows = self._steps()
        self.axis_deadline = time.monotonic() + BATTLE_BUDGET_SECONDS
        executed = []
        try:
            for group in self._groups(rows):
                target = group[0]['remaining_seconds']
                for row in group:
                    self.current_pending = dict(index=row['index'], target=target)
                    self._execute_row(row, target)
                    executed.append(dict(index=row['index'], remaining_seconds=target,
                        unit_id=row['unit_id'], auto=row['auto'],
                        set_by_unit={str(uid): value for uid, value in row['sets'].items()}))
                    self.axis_rows = executed
                    self.current_pending = None
        except AxisBattleFinished as exc:
            if exc.step is None:
                exc.step = dict(getattr(self, 'current_pending', None) or {})
            self.axis_evidence = self._axis_evidence(executed, len(rows), early=True)
            raise
        except BaseException:
            # Keep partial tick/step evidence for the stop report.
            self.axis_evidence = self._axis_evidence(executed, len(rows))
            raise
        self.axis_evidence = self._axis_evidence(executed, len(rows))
        return self.axis_evidence

    def _execute_row(self, row, target):
        unit_id = row['unit_id']
        wants_ub = unit_id != BOSS_UNIT_ID
        auto_change = row['auto'] is not self.current_auto
        set_changes = {uid: value for uid, value in row['sets'].items()
                       if self.current_sets.get(uid) is not value}
        if not wants_ub and not auto_change and not set_changes:
            return  # a BOSS marker only advances the axis and sends no input
        if wants_ub:
            self._fire_ub(target, row['slot'], unit_id)
        if set_changes:
            # One pause applies the row's AUTO and SET targets, freezing the clock
            # while the menu is open.
            self._apply_set_step(target, row['auto'], row['sets'])
        elif auto_change:
            self._toggle_auto(target, self.current_auto, row['auto'])
        self.current_auto = row['auto']
        self.current_sets = dict(row['sets'])

    def _fire_ub(self, target, slot, unit_id):
        """Tap the slot card and prove the gauge reset, retapping within the same second.

        A skill or union-burst cut-in freezes the clock and swallows taps, so a
        sent click can still be ignored. Re-tapping is only allowed while the
        clock still shows the target second; a passed second stops the run. The
        tap node re-checks both the target second and the gauge on its own frame
        and retries a few frames inside its timeout.
        """
        taps = 0
        refused = 0
        while taps < UB_MAX_TAPS and refused < MAX_REFUSED_TAPS:
            self._wait_second(target)
            self._param('AXUbFire', dict(mode='ub_fire', remaining_seconds=target, slot=slot))
            try:
                _detail(self.run('AXUbFire', click=True, tolerate_failure=True))
            except native.NativeInputNotSent:
                # Proven no input was sent; classify with one full battle tick.
                refused += 1
                tick = self._poll_tick()
                if tick is None:
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                remaining = tick['remaining_seconds']
                if remaining < target:
                    self.save_frame('missed-second', dict(target=target, tick=tick))
                    raise RuntimeError(f'axis_runner_miss:passed_second:{target}:{remaining}')
                if tick['ub_ready'][slot] is False:
                    if taps:
                        return tick  # an earlier tap fired after its animation
                    self.save_frame('ub-unavailable', dict(target=target, slot=slot, tick=tick))
                    raise RuntimeError('axis_runner_miss:ub_unavailable:' + str(unit_id))
                continue
            taps += 1
            deadline = time.monotonic() + UB_READBACK_SECONDS
            while True:
                tick = self._poll_tick()
                if tick is None:
                    time.sleep(TICK_SLEEP)
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                if tick['ub_ready'][slot] is not True:
                    return tick
                remaining = tick['remaining_seconds']
                if remaining < target:
                    self.save_frame('ub-readback-unknown',
                        dict(target=target, slot=slot, tapped=taps, tick=tick))
                    raise RuntimeError('axis_runner_miss:ub_readback:' + str(unit_id))
                if time.monotonic() >= deadline:
                    # The clock is frozen at the target second: repeat the same tap.
                    self.save_frame('ub-retap', dict(target=target, slot=slot, tapped=taps,
                        tick=tick))
                    break
                time.sleep(TICK_SLEEP)
        self.save_frame('ub-readback-unknown', dict(target=target, slot=slot, tapped=taps))
        if not taps:
            raise RuntimeError('axis_runner_miss:ub_not_sent:' + str(unit_id))
        raise RuntimeError('axis_runner_miss:ub_readback:' + str(unit_id))

    def _toggle_auto(self, target, previous, desired):
        attempts = 0
        refused = 0
        while attempts < AUTO_MAX_ATTEMPTS and refused < MAX_REFUSED_TAPS:
            self._wait_second(target)
            self._param('AXBattleAuto', dict(mode='battle_auto', remaining_seconds=target,
                previous=previous, desired=desired))
            try:
                _detail(self.run('AXBattleAuto', click=True, tolerate_failure=True))
            except native.NativeInputNotSent:
                refused += 1
                tick = self._poll_tick()
                if tick is None:
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                remaining = tick['remaining_seconds']
                if remaining < target:
                    self.save_frame('missed-second', dict(target=target, tick=tick))
                    raise RuntimeError(f'axis_runner_miss:passed_second:{target}:{remaining}')
                if tick['auto'] is desired:
                    return tick
                if tick['auto'] not in (previous, None):
                    self.save_frame('auto-readback-unknown', dict(target=target, tick=tick))
                    raise RuntimeError('axis_runner_auto_readback_unknown')
                continue
            attempts += 1
            deadline = time.monotonic() + AUTO_READBACK_SECONDS
            while True:
                tick = self._poll_tick()
                if tick is None:
                    time.sleep(TICK_SLEEP)
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                if tick['auto'] is desired:
                    return tick
                if tick['auto'] not in (previous, None):
                    self.save_frame('auto-readback-unknown', dict(target=target, tick=tick))
                    raise RuntimeError('axis_runner_auto_readback_unknown')
                if time.monotonic() >= deadline:
                    if tick['remaining_seconds'] != target:
                        self.save_frame('auto-readback-unknown', dict(target=target, tick=tick))
                        raise RuntimeError('axis_runner_miss:auto_readback')
                    # Frozen clock (cut-in) swallowed the click: press again.
                    self.save_frame('auto-retap', dict(target=target, tick=tick))
                    break
                time.sleep(TICK_SLEEP)
        self.save_frame('auto-readback-unknown', dict(target=target, previous=previous,
            desired=desired))
        if not attempts:
            raise RuntimeError('axis_runner_miss:auto_not_sent')
        raise RuntimeError('axis_runner_miss:auto_readback')

    def _apply_set_step(self, target, target_auto, target_sets):
        """Pause, apply AUTO/SET targets, read the whole page back, resume."""
        opened = False
        for attempt in range(PAUSE_MAX_ATTEMPTS):
            self._wait_second(target)
            try:
                self.run('AXOpenMenu', click=True, tolerate_failure=True)
            except native.NativeInputNotSent:
                tick = self._poll_tick()
                if tick is None:
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                if tick['remaining_seconds'] < target:
                    raise RuntimeError('axis_runner_pause_unverified') from None
                continue
            try:
                self.wait(['AXPage_paused'], seconds=PAUSE_SECONDS)
                opened = True
                break
            except RuntimeError:
                # A cut-in can swallow the menu click; retry only while the
                # step's second is still on screen.
                tick = self._poll_tick()
                if tick is None:
                    continue
                if tick.get('result') is True:
                    raise AxisBattleFinished(tick)
                if tick['remaining_seconds'] != target:
                    raise RuntimeError('axis_runner_pause_unverified') from None
        if not opened:
            raise RuntimeError('axis_runner_pause_unverified')
        paused = self._read_opening()
        if paused['battle_speed'] != self.request['battle_speed']:
            raise RuntimeError('axis_runner_speed_readback_unknown')
        state, actions = self._apply_state(paused, target_auto=target_auto,
            target_sets=target_sets, target_speed=None)
        self.set_actions.extend(actions)
        return self._resume_from_pause(state)

    def _resume_from_pause(self, state, *, timeout=15):
        expected = {key: (list(state[key]) if key == 'sets' else state[key])
                    for key in ('unit_ids', 'sets', 'auto', 'battle_speed')}
        self._param('AXOpeningResume', dict(mode='opening_resume', **expected))
        self.run('AXOpeningResume', click=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.checkpoint()
            try:
                tick = self._poll_tick()
            except RuntimeError:
                time.sleep(.2)
                continue
            if tick is None:
                time.sleep(.05)
                continue
            if tick.get('result') is True:
                raise AxisBattleFinished(tick)
            if tick['auto'] is state['auto']:
                return tick
            time.sleep(.1)
        self.save_frame('resume-unverified')
        raise RuntimeError('axis_runner_resume_unverified')

    def wait_result(self, *, seconds=RESULT_SECONDS):
        """Poll the battle tick until the calibrated result page is up."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.checkpoint()
            try:
                tick = self._tick()
            except RuntimeError:
                tick = None
            if tick is not None and tick.get('result') is True:
                return _detail(self.run('AXResultRead'))
            time.sleep(.2)
        self.save_frame('result-unverified', dict(ticks=self.tick_count))
        raise RuntimeError('axis_runner_result_unverified')

    def return_to_list(self, *, seconds=RETURN_SECONDS):
        """Press 下一步 on the result page and confirm the training-ground list."""
        try:
            self.run('AXResultNext', click=True)
        except native.NativeInputNotSent:
            raise RuntimeError('axis_runner_return_unverified') from None
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.checkpoint()
            hit = self.choose(['AXPage_training_list', 'AXPage_boss_detail', 'AXPage_result'],
                timeout=4000)
            if hit == 'AXPage_training_list':
                return True
            if hit == 'AXPage_boss_detail':
                return False
            time.sleep(.2)
        raise RuntimeError('axis_runner_return_unverified')

    def cleanup(self):
        """Best-effort return to the training-ground list; never retries a failed input."""
        evidence = dict(attempted=True, page=None)
        try:
            for _ in range(4):
                hit = self.choose(['AXPage_boss_detail', 'AXPage_training_list', 'AXPage_formation',
                    'AXPage_battle', 'AXPage_paused', 'AXPage_abandon', 'AXPage_character_detail',
                    'AXPage_result'], timeout=4000)
                evidence['page'] = hit
                if hit in ('AXPage_boss_detail', 'AXPage_training_list'):
                    return evidence
                if hit == 'AXPage_character_detail':
                    self.run('AXDetailConfirm', click=True)
                    continue
                if hit == 'AXPage_result':
                    # The battle already ended; 下一步 leaves the result page.
                    try:
                        self.run('AXResultNext', click=True)
                    except native.NativeInputNotSent:
                        break
                    self.wait(['AXPage_training_list', 'AXPage_boss_detail'], seconds=RETURN_SECONDS)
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
                    # Abandoning can route through the result page before the list.
                    self.run('AXAbandonConfirm', click=True)
                    self.wait(['AXPage_training_list', 'AXPage_result'], seconds=RETURN_SECONDS)
                    continue
                break
        except Exception as exc:
            evidence['error'] = str(exc) or type(exc).__name__
        return evidence

    def run_startup(self):
        """Run the opening flow and then the saved axis; never raises after cleanup."""
        result = dict(outcome='stopped', supported_chain_complete=False, battle_start='not_sent',
            inputs=[], axis_steps=len(self.request['axis']), team=None, opening=None, actions=[],
            resumed=None, pause_seconds=None, cleanup=None, stars_verified=False,
            axis=None, result_page=None, returned_to_list=False)
        try:
            speed = self.request['battle_speed']
            if speed not in EXECUTION_SPEEDS:
                raise RuntimeError('axis_runner_speed_unsupported:' + str(speed))
            for step in self.request['axis']:
                if step['remaining_seconds'] > MAX_EXECUTABLE_SECONDS:
                    raise RuntimeError('axis_runner_step_seconds_unsupported:'
                        + str(step['remaining_seconds']))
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
            player_log.text('打轴器：开局设置已生效，开始按轴执行。')
            result['axis'] = self.run_axis(result['resumed'])
            player_log.text('打轴器：轴已执行完，等待战斗结束。')
            result['result_page'] = self.wait_result()
            player_log.text('打轴器：已读取战斗结果页，正在返回训练场列表。')
            result['returned_to_list'] = self.return_to_list()
            result['outcome'] = 'complete'
            result['supported_chain_complete'] = True
        except AxisBattleFinished as exc:
            pending = exc.step or {}
            result['axis'] = self.axis_evidence
            result['error'] = ('axis_runner_battle_finished_early:step=' + str(pending.get('index'))
                + ':remaining=' + str(self.current_remaining))
            try:
                result['result_page'] = self.wait_result(seconds=BATTLE_END_SECONDS)
                result['returned_to_list'] = self.return_to_list()
            except Exception as inner:
                result['exit_error'] = str(inner) or type(inner).__name__
                if self.battle_start == 'sent' or self.inputs:
                    result['cleanup'] = self.cleanup()
                if result['cleanup'] is None:
                    result['result_page'] = None
            else:
                result['cleanup'] = dict(attempted=True,
                    page='AXPage_training_list' if result['returned_to_list'] else None,
                    battle_ended=True)
        except Exception as exc:
            result['error'] = str(exc) or type(exc).__name__
            result['axis'] = self.axis_evidence
            self.save_frame('stopped', dict(error=result['error'], ticks=self.tick_count,
                character_error=getattr(self.characters, 'last_error', None)))
            if self.battle_start == 'sent' or self.inputs:
                result['cleanup'] = self.cleanup()
        result['inputs'] = list(self.inputs)
        result['battle_start'] = self.battle_start
        if self.characters is not None and result['outcome'] != 'complete':
            result['character_error'] = self.characters.last_error
        return result








