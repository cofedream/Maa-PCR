"""Read an unrewarded retreat quote on the supplied saved game frame."""
from hashlib import sha256

from maa.custom_recognition import CustomRecognition

from .. import native
from ..frame_recognition import same_frame_context
from .autoplay import _detail
from .game_session import _root
from .scene import _primitive, runtime_resource


_READ = 'LabySavedWithdrawQuote'
_MAP = 'LabySavedWithdrawButton'
_FIELDS = {
    'Title': ([575, 177, 130, 35], '^结束确认$'),
    'Forfeit': ([489, 231, 295, 32], '^将结束挑战且无法获得报酬[。.]?$'),
    'Prompt': ([590, 277, 105, 30], '^确定吗[？?]?$'),
    'Ticket': ([384, 335, 107, 27], '^迷宫通行证$'),
    'Before': ([729, 333, 52, 27], '^[0-9]{1,2}$'),
    'After': ([884, 333, 57, 27], '^[0-9]{1,2}$'),
    'Refund': ([555, 413, 193, 36], '^将返还迷宫通行证[。.]?$'),
    'Cancel': ([459, 475, 69, 39], '^取消$'),
    'Confirm': ([748, 474, 75, 42], '^确认$'),
}
_MAP_FIELDS = {
    'MapTitle': ([80, 13, 177, 49], '^黎明界迷宫$'),
    'Retreat': ([875, 628, 53, 23], '^撤退$'),
    'NoReward': ([869, 650, 87, 24], '^[（(]?无报酬[)）]?$'),
    'Return': ([1105, 628, 60, 23], '^返回$'),
    'HasReward': ([1101, 650, 89, 24], '^[（(]?有报酬[)）]?$'),
}


class _WithdrawQuote(CustomRecognition):
    def __init__(self, read_map=False):
        super().__init__()
        self.read_map = read_map

    def analyze(self, context, argv):
        image = argv.image
        if image is None or image.shape != (720, 1280, 3) or context.tasker.stopping:
            return None
        context = same_frame_context(context, image)
        words = {}
        if self.read_map and image[631:667, 965:994].mean() < 205:
            # A modal dims both underlying map buttons. Their text can still be legible.
            return None
        for field in _MAP_FIELDS if self.read_map else _FIELDS:
            name = (_MAP if self.read_map else _READ) + field
            word = _primitive(context.run_recognition(name, image), name)
            if word is None:
                return None
            words[field] = word
        digest = sha256(image.tobytes()).hexdigest()
        if self.read_map:
            boxes = [words[key]['box'] for key in ('Retreat', 'NoReward')]
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            right, bottom = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
            return self.AnalyzeResult(box=[0, 0, 1, 1],
                                     detail=dict(frame=digest, withdraw_box=[x, y, right - x, bottom - y]))
        before = int(words['Before']['text'])
        after = int(words['After']['text'])
        if after != before + 1:
            return None
        evidence = dict(frame=digest,
                        tickets_before=before, tickets_after=after, confirm_box=words['Confirm']['box'])
        return self.AnalyzeResult(box=[0, 0, 1, 1], detail=evidence)


def _read(tasker, image, entry):
    if image is None or image.shape != (720, 1280, 3):
        return None
    resource = runtime_resource(tasker)
    if not hasattr(resource, '_withdraw_quote_reader'):
        reader = _WithdrawQuote()
        button = _WithdrawQuote(read_map=True)
        nodes = {}
        for node, fields in ((_READ, _FIELDS), (_MAP, _MAP_FIELDS)):
            nodes.update({node + name: dict(recognition='OCR', expected=pattern, roi=roi, only_rec=True,
                                            threshold=.85, action='DoNothing', next=[])
                          for name, (roi, pattern) in fields.items()})
            nodes[node] = dict(recognition='Custom', custom_recognition=node, action='DoNothing',
                               next=[], timeout=0, pre_delay=0, post_delay=0)
        if not resource.override_pipeline(nodes):
            raise RuntimeError('Cannot install retreat recognition nodes')
        for name, recognizer in ((_MAP, button), (_READ, reader)):
            if not resource.register_custom_recognition(name, recognizer):
                raise RuntimeError('Cannot install retreat recognition')
            setattr(resource, '_retained_' + name, recognizer)
        resource._withdraw_quote_reader = reader
    receipt = native.run(tasker, entry)
    if receipt.get('native_ok') is not True:
        return None
    result = _detail(_root(receipt, entry)['recognition'])
    if not result or result.get('frame') != sha256(image.tobytes()).hexdigest():
        return None
    return result


def read_withdraw_quote(tasker, image):
    """Return the verified ticket refund and confirm label. Sends no input."""
    return _read(tasker, image, _READ)


def read_withdraw_button(tasker, image):
    """Read the active map's two distinct exits and locate only the no-reward label."""
    return _read(tasker, image, _MAP)
