"""Compatibility and shared day-policy boundaries after recognition extraction."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from pcr_maa import native, onekey_page, schedule_onekey


def test_legacy_imports_share_the_same_recognizer_and_constants():
    for name in ('OneKeyPage', 'ITEMS', 'ONEKEY_SCOPE_BLOCKER', 'ROW_LABELS',
                 'HEADERS', 'SETTINGS', 'SETTINGS_PASSIVE'):
        assert getattr(schedule_onekey, name) is getattr(onekey_page, name)


@pytest.mark.parametrize('historical_day', [None, '2020-09-24'])
def test_recognizer_uses_existing_clock_and_history_context(monkeypatch, tmp_path, historical_day):
    now = datetime.fromisoformat('2027-09-24T14:00:00+08:00')
    monkeypatch.setattr(schedule_onekey, 'now_cn', lambda: now)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path)
    monkeypatch.setattr(native, 'write_png', lambda path, image: bool(path.write_bytes(b'synthetic-frame')))
    monkeypatch.setattr(onekey_page.OneKeyPage, 'read',
                        lambda self, context, image, detail: detail.update(state='home', reason=None))
    reader = onekey_page.OneKeyPage(historical_day or '2027-09-24')
    token = schedule_onekey._HISTORY_DAY.set(historical_day)
    try:
        result = reader.analyze(object(), SimpleNamespace(custom_recognition_param='"observe"', image=None))
        assert result is not None
        assert reader.last['state'] == 'home'
        assert reader.last['captured_at'] == now.isoformat()
        assert reader.last['capture_index'] == 1
    finally:
        schedule_onekey._HISTORY_DAY.reset(token)


def test_wrong_day_still_consumes_dispatch_before_any_frame(monkeypatch):
    now = datetime.fromisoformat('2027-09-24T14:00:00+08:00')
    monkeypatch.setattr(schedule_onekey, 'now_cn', lambda: now)
    monkeypatch.setattr(native, 'write_png', lambda *args: pytest.fail('wrong day must not capture'))
    reader = onekey_page.OneKeyPage('2027-09-23', attest_current_plan=True)
    reader.allowed_action = 'onekey'
    token = schedule_onekey._HISTORY_DAY.set(None)
    try:
        result = reader.analyze(object(), SimpleNamespace(custom_recognition_param='"onekey"', image=None))
        assert result is None
        assert reader.last['reason'] == 'current_game_day_required'
        assert reader.allowed_action is None and reader.onekey_guard_used
    finally:
        schedule_onekey._HISTORY_DAY.reset(token)


def _shop_settings(*, y=95, height=28, title='普通商店设定', score=1.0, selected=714, second=True):
    # The first row can sit on the upper edge of the 720p scroll viewport.
    words = [
        dict(text=title, box=[81, y, 149, height], score=score),
        dict(text='不显示', box=[753, 276, 69, 24], score=1.0),
        dict(text='普通商店详细设定', box=[80, 383, 201, 31], score=1.0),
    ]
    if second:
        words.append(dict(text='显示', box=[1056, 275, 48, 26], score=1.0))

    def radio(name, box):
        x = box[0] + box[2] // 2
        assert x in (714, 1018)
        assert name in ('OneKeyRadioBlue', 'OneKeyRadioWhite')
        return SimpleNamespace(hit=(name == 'OneKeyRadioBlue') == (x == selected))

    detail = {}
    onekey_page.OneKeyPage.read_settings(words, radio, lambda name: None, detail)
    return detail['settings']


@pytest.mark.parametrize('fields', [{'y': 40}, {'score': .89}, {'second': False}])
def test_settings_outside_viewport_or_incomplete_row_is_not_proof(fields):
    assert _shop_settings(**fields) == {}


@pytest.mark.parametrize('top,height', [(95, 28), (93, 27), (92, 26), (96, 28)])
def test_settings_judges_visible_title_at_first_scroll_row(top, height):
    assert _shop_settings(y=top, height=height) == {'普通商店设定': '不显示'}


@pytest.mark.parametrize('top,height', [(74, 23), (90, 25), (94, 19), (85, 35), (90, 26), (93, 23)])
def test_settings_incomplete_top_title_is_not_proof(top, height):
    assert _shop_settings(y=top, height=height) == {}


def test_settings_rejects_clipped_ocr_as_evidence_without_aliasing_it():
    assert _shop_settings(y=93, height=23, title='均那天卡设定', score=.935) == {}
    with pytest.raises(ValueError, match='unknown_settings_group:均那天卡设定'):
        _shop_settings(y=100, height=27, title='均那天卡设定', score=.935)


def test_settings_scroll_overlap_and_historical_receipt_are_independent():
    from pcr_maa.onekey_reconcile import navigation_detail

    key = 'OneKeyInput_settings_down'
    resource = native.RESOURCE / 'pipeline/schedule_onekey.json'
    swipe = json.loads(resource.read_bytes())[key]
    assert swipe['action'] == 'Swipe' and swipe['custom_recognition_param'] == 'settings_down'
    assert swipe['begin'] == [60, 530] and swipe['end'] == [60, 283]
    assert swipe['duration'] == 1000 and swipe['max_hit'] == 1
    # Historical pre-consumer receipts must still match the exact original motion.
    assert navigation_detail(key)['end'] == [[60, 244]]


def test_settings_edge_still_checks_selected_option_and_unknown_headers():
    with pytest.raises(ValueError, match='unsafe_setting:普通商店设定'):
        _shop_settings(y=93, selected=1018)
    with pytest.raises(ValueError, match='unknown_settings_group:黎明界迷宫设定'):
        _shop_settings(y=93, title='黎明界迷宫设定')


def _home_word(value='107/413', *, x=318, score=.996):
    return dict(text=value, box=[x, 11, 84, 19], score=score)


def _read_home_ap(full, crop=(), *, hit=True):
    from maa.define import AlgorithmEnum

    def reco(name, roi):
        assert name == 'OneKeyOCR' and roi == [320, 5, 90, 30]
        assert crop is not None, 'ordinary, missing and ambiguous values must not request another OCR'
        return SimpleNamespace(algorithm=AlgorithmEnum.OCR, hit=hit, raw_detail={'all': list(crop)})

    jewel = dict(text='575,164', box=[338, 74, 71, 18], score=.97)
    return onekey_page._home_resources([*full, jewel], reco)


def test_home_ap_reads_only_the_original_field_on_the_same_frame():
    valid = _home_word(x=323)
    expected = dict(ap=107, jewels=575164)
    assert _read_home_ap([valid], None) == expected
    assert _read_home_ap([_home_word()], [valid]) == expected
    assert _read_home_ap([_home_word('107／413', x=319)], [_home_word('107／413', x=323)]) == expected


@pytest.mark.parametrize('full', [
    [], [_home_word(x=317)], [_home_word(score=.899)], [_home_word(), _home_word()],
    [_home_word(x=323), _home_word(x=324)], [_home_word('107?413')],
])
def test_home_ap_unreadable_or_ambiguous_source_never_guesses(full):
    with pytest.raises(ValueError, match='unreadable_home_resource'):
        _read_home_ap(full, None)


@pytest.mark.parametrize('crop,hit', [
    ([], True), ([_home_word(x=323)], False), ([_home_word(x=323, score=.899)], True),
    ([_home_word('108/413', x=323)], True), ([_home_word('107/414', x=323)], True),
    ([_home_word()], True), ([_home_word(x=323), _home_word(x=324)], True),
])
def test_home_ap_crop_requires_an_exact_confident_unique_match(crop, hit):
    with pytest.raises(ValueError, match='unreadable_home_resource'):
        _read_home_ap([_home_word()], crop, hit=hit)


@pytest.mark.parametrize('obstruction', ['clear', 'dialog', 'layout', 'connection'])
def test_settings_navigation_does_not_require_an_account_balance(obstruction):
    from maa.define import AlgorithmEnum

    words = [dict(text=title, box=box, score=.99) for title, box in (
        ('日程表', [989, 598, 59, 24]), ('礼物', [1193, 602, 41, 18]))]

    class Context:
        def run_recognition(self, name, image, override=None):
            if name == 'OneKeyOCR':
                assert not override
                return SimpleNamespace(algorithm=AlgorithmEnum.OCR, hit=True, raw_detail={'all': words})
            hit = {'HomeDataConnection': obstruction == 'connection', 'ObserveHome': True,
                   'HomeDefaultTextLayout': obstruction != 'layout', 'OneKeyHomeDialogBlue': obstruction == 'dialog'}
            return SimpleNamespace(hit=hit.get(name, False), raw_detail={})

    reader = onekey_page.OneKeyPage('2027-09-24', settings_only=True)
    detail = {'evidence': {}}
    if obstruction == 'clear':
        reader.read(Context(), None, detail)
        assert detail['state'] == 'home' and detail['resources'] is None
        with pytest.raises(ValueError, match='unreadable_home_resource'):
            onekey_page.OneKeyPage('2027-09-24').read(Context(), None, {'evidence': {}})
    else:
        with pytest.raises(ValueError):
            reader.read(Context(), None, detail)
        assert detail.get('state') != 'home'


@pytest.mark.parametrize('kind,state', [('onekey', 'schedule'), ('mana_confirm', 'mana_confirm'),
                                        ('up', 'schedule'), ('down', 'schedule')])
def test_settings_only_reader_never_dispatches_other_actions(monkeypatch, tmp_path, kind, state):
    reader = onekey_page.OneKeyPage('2027-09-24', settings_only=True, gui_start_intent=True)
    now = datetime.fromisoformat('2027-09-24T14:00:00+08:00')
    monkeypatch.setattr(schedule_onekey, 'now_cn', lambda: now)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path)
    monkeypatch.setattr(native, 'write_png', lambda path, image: bool(path.write_bytes(b'test-only')))
    monkeypatch.setattr(onekey_page.OneKeyPage, 'read',
                        lambda self, context, image, detail: detail.update(state=state, bottom=True, rows={}))
    reader.expected = reader.signature(dict(state=state, bottom=True, rows={}))
    reader.allowed_action = kind
    assert reader.analyze(object(), SimpleNamespace(custom_recognition_param=json.dumps(kind), image=None)) is None
    assert reader.allowed_action is None
