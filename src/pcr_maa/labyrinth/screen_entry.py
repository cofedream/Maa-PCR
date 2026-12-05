"""Observe the logged-in client's navigation and departure card on a single frame."""
import hashlib
import json
import re

from maa.custom_recognition import CustomRecognition

from .. import native
from ..frame_recognition import same_frame_context
from . import screen_guild_entry
from .autoplay import _detail
from .batch import BatchStopped
from .game_session import _root
from .scene import _primitive, runtime_resource


SCENES = screen_guild_entry.SCENES | {'unknown', 'home'}
_OBSERVER = 'LabyrinthScreenEntry'
_READ = 'LabyScreenEntryObserved'
_ACT = 'LabyScreenEntryClickOnce'
_ACTIONS = {
    'open_adventure': 'client_home',
    'open_labyrinth': 'adventure',
    'open_departure': 'labyrinth_home',
    'continue_labyrinth': 'labyrinth_home',
}
_TICKETS = re.compile(r'(\d{1,3})\s*[/／]\s*(\d{1,3})')


def _ticket_amount(word):
    match = _TICKETS.fullmatch(word.strip()) if isinstance(word, str) else None
    if match is None:
        return None
    count, capacity = map(int, match.groups())
    return count if 0 <= count <= capacity and capacity > 0 else None


def _home_card(context, image):
    def hit(name):
        detail = context.run_recognition(name, image)
        return detail is not None and detail.hit is True

    counter = _primitive(context.run_recognition('LabyScreenEntryTicketCount', image), 'ticket_count')
    tickets = _ticket_amount(counter['text']) if counter else None
    active = hit('LabyClientActiveRunBadge')
    idle = hit('LabyScreenEntryIdleCard')
    return dict(scene='labyrinth_home', tickets=tickets, ticket_count=tickets,
                run_active=(active if active != idle else None))


def _lit_home_panels(image):
    # Native NCC and readable text can survive a dimmed modal background.
    # Require the lit title and Tasks panels on opposite sides of the card.
    for patch, coverage in ((image[:80, 70:320], .06), (image[290:385, 1000:1230], .30)):
        if float((patch.min(axis=2) >= 200).mean()) < coverage:
            return False
    return True


def settlement_home(context, image, read):
    if not _lit_home_panels(image):
        return None
    for key in ('DAWN_START_STANDARD', 'DAWN_TICKET_LABEL_STANDARD'):
        anchor = read(key)
        if anchor is None or anchor['score'] < .90:
            return None
    page = context.run_recognition('LabyHomeObserved', image)
    if page is None or page.hit is not True:
        return None
    card = _home_card(context, image)
    if card['run_active'] is False and card['ticket_count'] is not None:
        return card
    return None


def _pipeline():
    from .game_session import logged_navigation_pipeline
    nodes = logged_navigation_pipeline()
    nodes.update({
        'LabyScreenEntryTicketCount': dict(recognition='OCR', expected=_TICKETS.pattern,
            roi=[842, 440, 66, 20], threshold=.85, only_rec=True,
            action='DoNothing', next=[], pre_delay=0, post_delay=0),
        'LabyScreenEntryIdleCard': dict(recognition='TemplateMatch',
            template='labyrinth/screen_entry/idle_departure_art.png', roi=[741, 350, 87, 30],
            threshold=.90, method=5, action='DoNothing', next=[]),
        _READ: dict(recognition='Custom', custom_recognition=_OBSERVER,
            action='DoNothing', next=[], timeout=0, pre_delay=0, post_delay=0),
    })
    return nodes


class _EntryRecognition(CustomRecognition):
    def analyze(self, context, argv):
        if context.tasker.stopping or argv.image is None or argv.image.shape != (720, 1280, 3):
            return None
        context = same_frame_context(context, argv.image)
        params = argv.custom_recognition_param
        if isinstance(params, str):
            params = json.loads(params or '{}')
        params = params or {}

        def hit(name):
            result = context.run_recognition(name, argv.image)
            return result is not None and result.hit is True

        def word(name):
            return _primitive(context.run_recognition(name, argv.image), name)

        if hit('LabyHomeObserved'):
            depart = word('LabyHomeDepart')
            reading = _home_card(context, argv.image)
            target = depart['box'] if depart else None
        elif hit('LabyClientAdventureObserved'):
            entry = word('LabyDawnEntryLabel')
            reading = dict(scene='adventure')
            target = entry['box'] if entry else None
        elif hit('LabyClientGameHomeObserved'):
            reading = dict(scene='client_home')
            target = [693, 685, 53, 33]  # Same sampled bottom tab as LabyClientHomeToAdventure.
        else:
            reading, target = dict(scene='unknown'), None

        reading['frame'] = hashlib.sha256(argv.image.tobytes()).hexdigest()
        if 'expected' in params:
            expected = params['expected']
            if not target or any(reading.get(k) != v for k, v in expected.items()):
                return None
            return self.AnalyzeResult(box=target, detail=reading)
        return self.AnalyzeResult(box=[0, 0, 1, 1], detail=reading)


def prepare(port):
    resource = runtime_resource(port.tasker)
    if not hasattr(resource, '_screen_entry_observer'):
        observer = _EntryRecognition()
        if not resource.override_pipeline(_pipeline()) or not resource.register_custom_recognition(_OBSERVER, observer):
            raise BatchStopped('screen_entry_install_failed')
        resource._screen_entry_observer = observer


def read_account_id(port):
    from . import screen_account
    return screen_account.read_account_id(port)


def restore_after_identity(port, progress, pending, *, stopped_move=False):
    from . import screen_account
    return screen_account.restore_after_identity(port, progress, pending, stopped_move=stopped_move)


def observe(port, scene):
    payload = getattr(scene, 'payload', {})
    if scene.kind == 'home' and payload.get('recognition_scope') == 'settlement_idle_home':
        if payload.get('frame_pixel_sha256') != port._digest():
            raise BatchStopped('screen_detail_readback_unknown')
        return dict(payload['settlement_home'])
    if scene.kind in ('home', 'unknown'):
        reading = _detail(_root(native.run(port.tasker, _READ), _READ)['recognition'])
        if reading and reading.get('scene') in _ACTIONS.values():
            if (payload.get('check_home_foreground') and reading.get('run_active') is False
                    and not _lit_home_panels(port.tasker.controller.cached_image)):
                reading = dict(reading, run_active=None)
            return reading
    return screen_guild_entry.observe(port, scene)


def choose(port, before, progress, decision):
    scene = before['scene']
    if scene == 'client_home':
        return {'type': 'open_adventure'}
    if scene == 'adventure':
        return {'type': 'open_labyrinth'}
    if scene == 'labyrinth_home':
        if progress.get('final_boss_victory') and progress.get('clear_seen'):
            return None
        if before.get('run_active') is True:
            return {'type': 'continue_labyrinth'}
        if progress.get('actual_guild_id') is not None:
            # The previous ticket is bound to this guild until its result settles.
            return None
        if before.get('run_active') is False and type(before.get('tickets')) is int and before['tickets'] > 0:
            return {'type': 'open_departure'}
        return None
    return screen_guild_entry.choose(port, before, progress, decision)


def dispatch(port, action, before):
    kind = action['type']
    if kind not in _ACTIONS:
        return screen_guild_entry.dispatch(port, action, before)
    expected = dict(scene=_ACTIONS[kind])
    if expected['scene'] != before.get('scene'):
        raise BatchStopped('screen_entry_wrong_page')
    if expected['scene'] == 'labyrinth_home':
        expected['run_active'] = kind == 'continue_labyrinth'
        expected['tickets'] = before.get('tickets')
        if before.get('run_active') is not expected['run_active'] or (kind == 'open_departure'
                and (type(expected['tickets']) is not int or expected['tickets'] < 1)):
            raise BatchStopped('screen_entry_unverified_departure')
    node = dict(recognition='Custom', custom_recognition=_OBSERVER,
                custom_recognition_param=dict(expected=expected), action='Click',
                target=True, next=[], max_hit=1, timeout=0, pre_delay=0, post_delay=0)
    if not runtime_resource(port.tasker).override_pipeline({_ACT: node}):
        raise BatchStopped('screen_entry_action_install_failed')
    receipt = native.run(port.tasker, _ACT, reset_hits=(_ACT,))
    row = _root(receipt, _ACT)
    if row.get('action', {}).get('success') is not True:
        raise BatchStopped('screen_entry_input_unknown')
    return receipt


def reconcile(action, before, after):
    kind = action['type']
    if kind == 'continue_labyrinth':
        if before.get('scene') != 'labyrinth_home' or before.get('run_active') is not True:
            return False
        if after.get('scene') in ('map', 'opening'):
            return True
        # The client may restore an encounter or a pending reward over the map.
        # Require an actual in-run observer before clearing the resume intent.
        return (after.get('handler') in {'map', 'encounters', 'shop', 'battle', 'settlement'}
                and after.get('scene') not in (None, 'unknown', 'connecting', 'disconnected', 'date_changed'))
    expected = {
        'open_adventure': {'adventure'},
        'open_labyrinth': {'labyrinth_home'},
        'open_departure': {'guild', 'difficulty'},
    }
    if kind not in expected:
        return screen_guild_entry.reconcile(action, before, after)
    return before.get('scene') == _ACTIONS[kind] and after.get('scene') in expected[kind]
