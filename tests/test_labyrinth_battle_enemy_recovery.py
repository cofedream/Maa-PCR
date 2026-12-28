"""Synthetic EX detail transitions. Every input and shared deadline is observable."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import battle_enemy, encounters
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.routes import Node, Route


def challenge(layout='multi', *, pair=1):
    box = encounters._MULTI[2] if layout == 'multi' else encounters._DUAL[pair][1]
    return dict(page='challenge', layout=layout, target=list(box), encounter_id=None)


def scenario(monkeypatch, returns, *, model=True, available=True, dual=False, floor5=None, details=None, destruction=False):
    """Each item after CloseOnce specifies a read duration and a page or exception."""
    state = NS(now=0., tasks=[], actions=[], saved=[], deadlines=[], detail_deadlines=[], stopped=False)
    monkeypatch.setattr(native, 'active_now', lambda: state.now)
    before = challenge('dual' if dual else 'multi')
    if floor5:
        name, hp, qid = {50401: ('multi_ny_karyl_shadow', 8118225, 770521001),
                         50602: ('multi_kurumi_shadow', 13314615, 770520901)}[floor5]
        level, block = 400, floor5
    elif destruction:
        name, level, hp, qid, block = 'multi_destruction_relic', 370, 1714280, 770220801, 20503
    elif dual:
        name, level, hp, qid, block = 'queen_bee', 590, 48000000, 770421301, 40502
    else:
        name, level, hp, qid, block = 'multi_kurumi_shadow', 370, 1285256, 770220901, 20502
    guide = encounters.BY_ID[name]
    enemy = dict(name=guide.name, level=level, hp=hp)
    reader = object.__new__(encounters.MaaEncounter)
    reader.tasker, reader.namespace, reader.stamp = object(), 'Test', lambda **kw: kw
    reader._panel_ready = lambda: available
    batch = NS(settings=NS(difficulty=5 if destruction else 2), last_frame=0)
    node = Node(block, block // 10000, block // 100 % 100, block % 100, 3, (), None)
    route = Route(7, (node,), (node,), 'protocol')
    ids = [qid + 4, qid] if dual else list(range(qid, qid + 5))
    quests = {qid: dict(quest_id=qid, area=node.area, quest_type=2, quest_name='战斗格子（极难）', enemy_ids=ids)}
    enemies = {uid: dict(name='其他怪物') for uid in ids}
    enemies[ids[len(ids) // 2]] = enemy
    models = NS(problem='', catalog=NS(rows=dict(quests=quests, enemies=enemies)))

    def checkpoint():
        if state.stopped:
            raise BatchStopped('stopped')

    def observed(value, **kwargs):
        batch.last_frame += 1
        state.saved.append(value)

    def run(suffix, params, *, input=False):
        i = len(state.tasks)
        state.tasks.append(suffix)
        assert input == (suffix in ('OpenOnce', 'CloseOnce'))
        if input:
            state.actions.append(suffix)
        if i < 2:
            data = before.copy()
        elif suffix == 'CloseOnce' or 'CloseOnce' not in state.actions:
            if suffix == 'CloseOnce':
                assert params['detail_owned'] is True and params['encounter_id'] == guide.id
            data = dict(page='detail', encounter_id=guide.id, raw_name=guide.name)
            if params.get('model_detail'):
                data['profile'] = dict(enemy, title='魔物详情', hp_current=enemy['hp'], source_sha256=str(i)*64)
            if suffix == 'Read':
                assert params == (dict(mode='read', model_detail=True) if model and available else dict(mode='read'))
                state.detail_deadlines.append(native.RUN_DEADLINE.get())
                if details:
                    delay, change = details[len(state.detail_deadlines) - 1]
                    state.now += delay
                    if callable(change):
                        change = change(state)
                    if isinstance(change, BaseException):
                        raise change
                    data.update(change)
        else:
            assert suffix == 'Read' and params == dict(mode='read')
            state.deadlines.append(native.RUN_DEADLINE.get())
            delay, data = returns[len(state.deadlines) - 1]
            state.now += delay
            if callable(data):
                data = data(state)
            if isinstance(data, BaseException):
                raise data
        name = reader.namespace + suffix
        root = dict(name=name, completed=True, action=dict(name=name, success=True),
                    recognition=dict(best=dict(detail=data)))
        return data, dict(task_id=i + 1, native_ok=True, tasker_inited=True, nodes=[root])

    batch.checkpoint, batch.observation = checkpoint, observed
    batch.transaction = lambda name, fields, send: send(name)
    reader._run = run
    state.observe = lambda: reader.observe_ex(batch, route.enter_id, node.block_id, model=model)
    state.capture = lambda detail: battle_enemy.capture_enemy(
        reader.tasker, reader.stamp, batch, route, node, NS(kind='ex_challenge'), models, detail=detail)
    state.qid = qid
    return state


@pytest.mark.parametrize('dual', [False, True])
def test_only_fresh_original_layout_and_box_complete_the_five_receipts(monkeypatch, dual):
    # The returning challenge can transiently look dual. The two dual layouts
    # also have different target boxes, even when the enemy count agrees.
    restored = challenge('dual' if dual else 'multi')
    wrong = challenge('dual', pair=0 if dual else 1)
    case = scenario(monkeypatch, [(.2, dict(page='detail')), (.4, wrong), (.3, restored)], dual=dual)
    result = case.observe()
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.tasks.count('Read') == 5
    assert case.deadlines == [5.] * 3 and len(case.saved) == 3
    detail = result['model_detail']
    assert [r['task_id'] for r in detail.receipts] == [1, 2, 3, 4, 7]
    assert result['native'] is case.saved[-1]['native'] is case.saved[-2]['native'] is detail.receipts[-1]
    assert case.capture(detail)['quest_id'] == case.qid


@pytest.mark.parametrize('model,available,layout', [
    (True, True, 'multi'), (False, True, 'dual'), (True, False, 'dual'),
])
def test_no_extra_read_when_stable_or_not_collecting_stats(monkeypatch, model, available, layout):
    case = scenario(monkeypatch, [(.2, challenge(layout))], model=model, available=available)
    result = case.observe()
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.tasks.count('Read') == 3
    if model and available:
        assert case.capture(result['model_detail'])['quest_id'] == case.qid
    elif not model:
        assert 'model_detail' not in result


def test_persistent_mismatch_is_bounded_and_never_changes_the_guide(monkeypatch):
    case = scenario(monkeypatch, [(.1, challenge('dual'))] * 3)
    result = case.observe()
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.tasks.count('Read') == 5
    assert result['strategy'].id == 'multi_kurumi_shadow' and result['target_count'] == 5
    assert result['native']['task_id'] == 7
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


def test_second_extra_read_can_recover_without_reusing_a_native_task(monkeypatch):
    case = scenario(monkeypatch, [(.2, challenge('dual')), (.3, challenge('dual')), (.4, challenge())])
    detail = case.observe()['model_detail']
    assert [r['task_id'] for r in detail.receipts] == [1, 2, 3, 4, 7]
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.deadlines == [5.] * 3
    detail.receipts[-1]['task_id'] = detail.receipts[0]['task_id']
    assert case.capture(detail)['reason'] == 'enemy_detail_unverified'


def test_later_read_never_renews_the_outer_deadline(monkeypatch):
    case = scenario(monkeypatch, [(.2, challenge('dual')), (.6, challenge('dual'))])
    with native.bounded(4.):
        result = case.observe()
    assert case.deadlines == [4., 4.] and result['native']['task_id'] == 6
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


@pytest.mark.parametrize('outer,delay', [(20., 4.7), (3., .2)])
def test_no_dispatch_when_the_remaining_budget_cannot_fit_a_read(monkeypatch, outer, delay):
    case = scenario(monkeypatch, [(delay, challenge('dual'))])
    with native.bounded(outer):
        result = case.observe()
        assert native.RUN_DEADLINE.get() == outer
    assert case.deadlines == [min(5., outer)]
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


@pytest.mark.parametrize('last', [BatchStopped('encounter_readback_unknown'),
                                  BatchStopped('game_session_readback_unknown'), challenge()])
def test_optional_miss_or_late_result_cannot_authorize_the_model(monkeypatch, last):
    case = scenario(monkeypatch, [(.2, challenge('dual')), (4.8, last)])
    result = case.observe()
    assert case.deadlines == [5., 5.] and case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


@pytest.mark.parametrize('last,reason', [
    (dict(page='detail'), 'encounter_readback_unknown'),
    (BatchStopped('encounter_guard_restore_failed'), 'encounter_guard_restore_failed'),
    (BatchStopped('game_session_unknown'), 'game_session_unknown'),
    (BatchStopped('stopped'), 'stopped'),
])
def test_changed_page_or_lost_owner_never_reuses_the_first_frame(monkeypatch, last, reason):
    case = scenario(monkeypatch, [(.2, challenge('dual')), (.2, last)])
    with native.bounded(10):
        with pytest.raises(BatchStopped, match=reason):
            case.observe()
        assert native.RUN_DEADLINE.get() == 10
    assert case.actions == ['OpenOnce', 'CloseOnce'] and len(case.saved) == 1


def test_stop_during_optional_timeout_takes_precedence(monkeypatch):
    def stop(state):
        state.stopped = True
        return BatchStopped('encounter_readback_unknown')
    case = scenario(monkeypatch, [(.2, challenge('dual')), (.2, stop)])
    with pytest.raises(BatchStopped, match='stopped'):
        case.observe()
    assert len(case.saved) == 1 and case.actions == ['OpenOnce', 'CloseOnce']


@pytest.mark.parametrize('idle', [True, False, None])
def test_native_timeout_must_leave_the_owner_provably_idle(monkeypatch, idle):
    timeout = RuntimeError('Native task exceeded 90 seconds or inspection deadline')
    if idle is not None:
        timeout.native_stop = dict(idle=idle)
    case = scenario(monkeypatch, [(.2, challenge('dual')), (4.8, timeout)])
    if idle:
        result = case.observe()
        assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'
    else:
        with pytest.raises(RuntimeError, match='inspection deadline') as error:
            case.observe()
        assert error.value is timeout and len(case.saved) == 1
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.deadlines == [5., 5.]


@pytest.mark.parametrize('delay,page', [(5., challenge()), (5., dict(page='detail'))])
def test_first_challenge_must_still_be_confirmed_within_budget(monkeypatch, delay, page):
    case = scenario(monkeypatch, [(delay, page)])
    with pytest.raises(BatchStopped, match='encounter_readback_unknown'):
        case.observe()
    assert len(case.saved) == 1 and case.actions == ['OpenOnce', 'CloseOnce']


def test_even_a_late_different_page_invalidates_previous_challenge(monkeypatch):
    case = scenario(monkeypatch, [(.2, challenge('dual')), (4.8, dict(page='detail'))])
    with pytest.raises(BatchStopped, match='encounter_readback_unknown'):
        case.observe()
    assert len(case.saved) == 1 and case.actions == ['OpenOnce', 'CloseOnce']


_MISS = dict(profile=dict(reason='enemy_panel_unreadable'))


@pytest.mark.parametrize('block,name,hp,bar,confidence', [
    (50401, '凯露（新年）的暗影', '8118225/8118225', '811822578118225', .918098),
    (50602, '胡桃的暗影', '13314615/13314615', '13314615/13314615', .903166),
])
def test_floor_five_rechecks_one_whole_profile_without_guessing_hp(monkeypatch, block, name, hp, bar, confidence):
    values = dict(Title='魔物详情', Name=name, Label='等级', Level='400', Digits='400',
                  HpLabel='当前生命值', HP=hp, Bar=bar)

    def recognize(key, image):
        score = confidence if key == 'Bar' else .99
        word = dict(text=values[key], box=battle_enemy._DETAIL_FIELDS[key][0], score=score)
        return NS(hit=True, reco_id=1, raw_detail=dict(filtered=[word]))

    profile = battle_enemy._read_fields(NS(run_recognition=recognize), None, '', battle_enemy._DETAIL_FIELDS)
    assert profile == _MISS['profile']
    returned = [(.2, challenge('dual')), (.3, challenge())] if block == 50401 else [(.2, challenge())]
    case = scenario(monkeypatch, returned, floor5=block, details=[(.5, dict(profile=profile)), (.5, {})])
    result = case.observe()
    detail = result['model_detail']
    assert case.actions == ['OpenOnce', 'CloseOnce'] and case.detail_deadlines == [10., 10.]
    assert case.deadlines == [6.] * len(returned)
    assert [r['task_id'] for r in detail.receipts] == [1, 2, 4, 5, 5 + len(returned)]
    assert case.saved[0]['native'] is detail.receipts[2]
    assert case.capture(detail)['quest_id'] == case.qid


@pytest.mark.parametrize('second_name', ['破坏·遗物', '破坏・遗物'])
def test_d5_detail_rereads_a_missed_bar_with_the_client_middle_dot(monkeypatch, second_name):
    # D5 20503. The first bar read had an extra letter. Keep both verified
    # readings and accept only the same exact guide name after normalization.
    changes = [(.4, dict(_MISS, raw_name='破坏·遗物')), (.4, dict(raw_name=second_name))]
    case = scenario(monkeypatch, [(.2, challenge())], destruction=True, details=changes)
    result = case.observe()
    assert case.detail_deadlines == [10., 10.]
    assert case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['quest_id'] == 770220801


@pytest.mark.parametrize('profile', [
    dict(reason='enemy_panel_conflict'), dict(reason='enemy_not_full'), dict(reason='enemy_panel_layout'),
    dict(reason='enemy_panel_unreadable', level=999), dict(), None,
])
def test_clear_conflicts_and_missing_profiles_are_never_resampled(monkeypatch, profile):
    case = scenario(monkeypatch, [(.2, challenge())], details=[(.2, dict(profile=profile))])
    result = case.observe()
    assert case.detail_deadlines == [10.] and case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


def test_unreadable_then_conflicting_profile_is_final(monkeypatch):
    conflict = dict(profile=dict(reason='enemy_panel_conflict'))
    case = scenario(monkeypatch, [(.2, challenge())], details=[(.2, _MISS), (.2, conflict)])
    result = case.observe()
    assert case.detail_deadlines == [10., 10.] and case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'


@pytest.mark.parametrize('retry', [False, True])
def test_complete_value_that_disagrees_with_close_is_never_replaced(monkeypatch, retry):
    wrong = dict(name='胡桃的暗影', title='魔物详情', level=370, hp=1285257,
                 hp_current=1285257, source_sha256='9' * 64)
    reads = [(.2, _MISS)] if retry else []
    reads.append((.2, dict(profile=wrong)))
    case = scenario(monkeypatch, [(.2, challenge())], details=reads)
    result = case.observe()
    assert case.detail_deadlines == [10.] * len(reads) and case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['reason'] == 'enemy_panel_conflict'


@pytest.mark.parametrize('changes', [
    dict(page='challenge'), dict(encounter_id='multi_ny_karyl_shadow'), dict(raw_name='凯露（新年）的暗影'),
    BatchStopped('stopped'), BatchStopped('encounter_guard_restore_failed'),
])
def test_changed_detail_or_stop_never_closes_the_old_page(monkeypatch, changes):
    case = scenario(monkeypatch, [(.2, challenge())], details=[(.2, _MISS), (.2, changes)])
    with pytest.raises(BatchStopped):
        case.observe()
    assert case.actions == ['OpenOnce'] and not case.saved


@pytest.mark.parametrize('details,reads', [
    ([(.1, _MISS)] * 3, 3), ([(7., _MISS)], 1), ([(.2, _MISS), (9.8, {})], 2),
    ([(.2, _MISS), (.3, BatchStopped('encounter_readback_unknown'))], 2),
    ([(.2, dict(_MISS, raw_name='胡桃'))], 1),
])
def test_optional_detail_miss_keeps_the_original_budget_and_close_guard(monkeypatch, details, reads):
    case = scenario(monkeypatch, [(.2, challenge())], details=details)
    result = case.observe()
    assert case.detail_deadlines == [10.] * reads and case.actions == ['OpenOnce', 'CloseOnce']
    assert case.capture(result['model_detail'])['reason'] == 'enemy_detail_unverified'
