"""The model may use a verified enemy without changing any protocol identity."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import battle_enemy as enemy
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.encounters import EncounterRecognition, MaaEncounter
from pcr_maa.labyrinth.routes import Node, Route
from test_labyrinth_battle_difficulty import boss_example


def _models(difficulty=5):
    def quest(qid, area):
        return dict(quest_id=qid, area=area, enemy_ids=[qid], quest_type=2,
                    is_difficulty5_boss=False, quest_name='战斗格子（极难）')

    boss = boss_example(difficulty, 5)
    third = boss_example(difficulty, 3)
    quests = {101: quest(101, 5), 102: quest(102, 4), 103: quest(103, 5),
              boss['quest_id']: dict(boss, quest_name='首领战格子'),
              third['quest_id']: dict(third, quest_name='首领战格子')}
    enemies = {101: dict(name='反物质兽', level=400, hp=36_000_000),
               102: dict(name='反物质兽', level=390, hp=36_000_000),
               103: dict(name='幽灵领主', level=400, hp=36_000_000),
               boss['quest_id']: dict(name='奇美拉', level=550, hp=200_000_000)}
    return NS(problem='', catalog=NS(rows=dict(quests=quests, enemies=enemies)))


def _case(monkeypatch, *, boss=False, difficulty=5):
    qid = boss_example(difficulty, 5)['quest_id'] if boss else None
    node = Node(50801 if boss else 50401, 5, 8 if boss else 4, 1, 8 if boss else 3, (), qid)
    route = Route(91, (node,), (node,), 'protocol')
    models = _models(difficulty)
    quest = models.catalog.rows['enemies'][qid if boss else 101]
    profile = dict(quest, hp_current=quest['hp'], title='首领战格子' if boss else '战斗格子(极难)')
    reads = [(dict(profile, source_sha256=str(i) * 64), dict(task_id=i)) for i in (1, 2)]
    saved = []
    batch = NS(settings=NS(difficulty=difficulty), observation=lambda value, **kw: saved.append(value))
    scene = NS(kind='boss_challenge' if boss else 'ex_challenge')
    monkeypatch.setattr(enemy, 'MaaEncounter', lambda *a, **kw: NS(enemy_panel=lambda _: reads.pop(0)))

    def invoke(**kwargs):
        args = dict(route=route, node=node, models=models, scene=scene)
        return enemy.capture_enemy(None, lambda **fields: fields, batch, **{**args, **kwargs})

    return NS(invoke=invoke, reads=reads, saved=saved, node=node, route=route, batch=batch, models=models)


@pytest.mark.parametrize('boss', (False, True))
def test_two_panel_reads_resolve_only_a_model_input(monkeypatch, boss):
    case = _case(monkeypatch, boss=boss)
    result = case.invoke()
    assert result['quest_id'] == (770531601 if boss else 101)
    assert case.node.quest_id == (770531601 if boss else None)
    assert result['observed_enemy'] == dict(enter_id=91, block_id=case.node.block_id,
        server_quest_id=case.node.quest_id, source_sha256='1' * 64,
        name='奇美拉' if boss else '反物质兽', level=550 if boss else 400,
        hp=200_000_000 if boss else 36_000_000, hp_current=200_000_000 if boss else 36_000_000)
    assert not case.reads and len(case.saved) == 1
    assert case.saved[0]['native'] == dict(first=dict(task_id=1), second=dict(task_id=2))


@pytest.mark.parametrize('changes,reason', [
    (dict(title='首领战格子'), 'enemy_invalid_panel'), (dict(level=True), 'enemy_invalid_panel'),
    (dict(hp_current=33_000_000), 'enemy_invalid_panel'),
    (dict(source_sha256='1' * 64), 'enemy_duplicate_frame'),
    (dict(source_sha256='not-a-hash'), 'enemy_invalid_panel'),
    (dict(name='幽灵领主'), 'enemy_panel_conflict'), (dict(level=390), 'enemy_panel_conflict'),
    (dict(reason='enemy_panel_unreadable'), 'enemy_panel_unreadable'),
])
def test_second_observation_must_match(monkeypatch, changes, reason):
    case = _case(monkeypatch)
    case.reads[1][0].update(changes)
    assert case.invoke() == dict(quest_id=None, observed_enemy=None, reason=reason)
    assert not case.saved


def test_two_image_digests_do_not_compensate_for_one_task(monkeypatch):
    case = _case(monkeypatch)
    case.reads[1][1]['task_id'] = 1
    assert case.invoke()['reason'] == 'enemy_duplicate_frame'


def test_same_name_and_full_hp_in_a_different_area_rejects_instead_of_substitution(monkeypatch):
    case = _case(monkeypatch)
    for panel, _ in case.reads:
        panel['level'] = 390
    assert case.invoke()['reason'] == 'enemy_stats_mismatch'
    assert not case.saved


def test_catalog_spelling_variants_are_exact_and_do_not_erase_forms(monkeypatch):
    case = _case(monkeypatch)
    case.models.catalog.rows['enemies'][101]['name'] = '巨大吞拿鱼'
    for panel, _ in case.reads:
        panel['name'] = '巨型吞拿魚'
    assert case.invoke()['quest_id'] == 101
    assert enemy.canonical_name('巨型吞拿魚的暗影') != enemy.canonical_name('巨大吞拿鱼')
    assert enemy.canonical_name('爆炸・遗物') == enemy.canonical_name('爆炸·遗物')


def test_ambiguous_single_target_and_mismatching_server_id(monkeypatch):
    case = _case(monkeypatch)
    rows = case.models.catalog.rows
    rows['enemies'][103] = rows['enemies'][101]
    assert case.invoke()['reason'] == 'enemy_ambiguous'
    case = _case(monkeypatch)
    node = replace(case.node, quest_id=103)
    route = replace(case.route, nodes=(node,), full_map=(node,))
    assert case.invoke(node=node, route=route)['reason'] == 'enemy_protocol_conflict'
    assert not case.saved


def test_a_misindexed_ex_cannot_hide_a_same_name_collision(monkeypatch):
    case = _case(monkeypatch)
    quests = case.models.catalog.rows['quests']
    quests[999] = dict(quests[101])
    assert case.invoke()['reason'] == 'enemy_ambiguous'
    assert not case.saved


def test_a_single_misindexed_ex_never_authorizes_a_substitute(monkeypatch):
    case = _case(monkeypatch)
    case.models.catalog.rows['quests'][101]['quest_id'] = 999
    assert case.invoke()['reason'] == 'enemy_protocol_conflict'
    assert not case.saved


def test_out_of_scope_cases_never_open_reader(monkeypatch):
    case = _case(monkeypatch, boss=True)
    assert case.invoke(route=replace(case.route, source='visual'))['reason'] == 'enemy_wrong_context'
    assert case.invoke(node=replace(case.node))['reason'] == 'enemy_wrong_context'
    assert case.invoke(scene=NS(kind='ex_challenge'))['reason'] == 'enemy_challenge_mismatch'
    assert case.invoke(models=None)['reason'] == 'model_unavailable'
    case.batch.settings.difficulty = 4
    assert case.invoke()['reason'] == 'enemy_protocol_conflict'
    missing = replace(case.node, quest_id=None)
    assert enemy.unsupported_reason(missing, case.models) == 'enemy_missing_boss_id'
    assert enemy.unsupported_reason(replace(missing, quest_id=101), case.models) == 'enemy_protocol_conflict'
    third_floor = Node(30701, 3, 7, 1, 8, (), 770331801)
    assert enemy.unsupported_reason(third_floor, case.models) == 'enemy_multiple_targets'
    assert len(case.reads) == 2


@pytest.mark.parametrize('difficulty', (2, 3, 4, 5))
def test_boss_only_opens_reader_for_the_exact_difficulty(monkeypatch, difficulty):
    case = _case(monkeypatch, boss=True, difficulty=difficulty)
    other = 3 if difficulty == 2 else 2
    assert enemy.unsupported_reason(case.node, case.models, other) == 'enemy_protocol_conflict'
    assert len(case.reads) == 2
    assert case.invoke()['quest_id'] == case.node.quest_id
    assert not case.reads


@pytest.mark.parametrize('difficulty', range(1, 6))
def test_shared_ex_wave_is_resolved_only_in_an_available_area(monkeypatch, difficulty):
    case = _case(monkeypatch)
    case.batch.settings.difficulty = difficulty
    if difficulty == 1:
        assert case.invoke()['reason'] == 'enemy_wrong_context' and len(case.reads) == 2
    case.models.catalog.rows['quests'][101]['area'] = 3
    node = replace(case.node, area=3, block_id=30401)
    route = replace(case.route, nodes=(node,), full_map=(node,))
    assert case.invoke(route=route, node=node)['quest_id'] == 101
    assert not case.reads


def test_difficulty_change_during_observation_is_rejected(monkeypatch):
    case = _case(monkeypatch)

    def read(batch):
        batch.settings.difficulty = 4
        return case.reads.pop(0)

    monkeypatch.setattr(enemy, 'MaaEncounter', lambda *a, **kw: NS(enemy_panel=read))
    assert case.invoke()['reason'] == 'enemy_wrong_context'
    assert not case.saved


class _Pixels:
    def __init__(self, **overrides):
        self.values = dict(Title='战斗格子（极难）', Details='详情', Name='反物质兽',
                           Level='等级.400', Digits='400', HP='36000000/36000000', Bar='36000000/36000000')
        self.values.update(overrides)
        self.tasker = NS(stopping=False)

    def run_recognition(self, key, image):
        if key == 'LabySceneTemplate_BATTLE_CHALLENGE_BUTTON_0':
            return NS(hit=True)
        name = key.removeprefix('TestPanel')
        word = dict(text=self.values[name], score=.99, box=enemy._FIELDS[name][0])
        return NS(hit=True, raw_detail=dict(filtered=[word]), reco_id=54)


@pytest.mark.parametrize('overrides,reason', [
    (dict(Level='等级.390'), 'enemy_panel_conflict'),
    (dict(Digits='4000'), 'enemy_panel_unreadable'),
    (dict(HP='3600000/36000000'), 'enemy_panel_conflict'),
    (dict(HP='33000000/36000000', Bar='33000000/36000000'), 'enemy_not_full'),
    (dict(Title='战斗格子（普通难度）'), 'enemy_panel_unreadable'),
    (dict(Details='难度详情'), 'enemy_panel_unreadable'),
    (dict(), None),
])
def test_custom_recognition_only_reads_the_inert_node(overrides, reason):
    callback = EncounterRecognition('Test')
    ctx = _Pixels(**overrides)
    argv = NS(node_name='TestRead', image=np.zeros((720, 1280, 3), np.uint8),
              custom_recognition_param='{"mode":"model_panel"}')
    panel = callback.analyze(ctx, argv).detail
    assert panel.get('reason') == reason
    if not reason:
        assert panel['level'] == 400 and panel['hp'] == 36_000_000
    for name in ('TestOpenOnce', 'TestCloseOnce'):
        argv.node_name = name
        assert callback.analyze(ctx, argv) is None


def test_install_only_once_on_same_owner_and_cancel_between_frames():
    installed = []
    resource = NS(override_pipeline=lambda nodes: installed.append(nodes) or True)
    receiver = object.__new__(MaaEncounter)
    receiver.tasker, receiver.namespace = NS(_resource_holder=resource), 'Prefix'
    receiver._run = lambda suffix, params: (suffix, params)
    batch = NS(checkpoint=lambda: None)
    assert receiver.enemy_panel(batch) == receiver.enemy_panel(batch) == ('Read', dict(mode='model_panel'))
    assert len(installed) == 1 and all(n['action'] == 'DoNothing' for n in installed[0].values())
    receiver.namespace = 'Failure'
    resource.override_pipeline = lambda _: False
    assert receiver.enemy_panel(NS(checkpoint=lambda: None))[0]['reason'] == 'enemy_reader_unavailable'
    assert resource._labyrinth_panel_namespace == 'Prefix'

    def stop():
        raise BatchStopped('stopped')

    with pytest.raises(BatchStopped, match='stopped'):
        receiver.enemy_panel(NS(checkpoint=stop))


def test_optional_read_miss_can_fallback_but_cancellation_and_restore_failure_propagate():
    reader = object.__new__(MaaEncounter)
    reader._panel_ready = lambda: True
    batch = NS(checkpoint=lambda: None)

    def fail(*args):
        raise BatchStopped(reason)

    reader._run = fail
    for reason in ('encounter_readback_unknown', 'game_session_readback_unknown'):
        assert reader.enemy_panel(batch) == (dict(reason='enemy_panel_unreadable'), None)
    for reason in ('stopped', 'encounter_guard_restore_failed', 'game_session_unknown'):
        with pytest.raises(BatchStopped, match=reason):
            reader.enemy_panel(batch)


def test_optional_modal_stats_are_same_frame_and_cannot_change_the_owned_close():
    frame = np.full((720, 1280, 3), 255, np.uint8)
    frame[30:90, 333:933] = (210, 110, 40)
    values = dict(Title='魔物详情', Name='黄蜂女王', Label='等级', Level='600', Digits='600',
                  HpLabel='当前生命值', HP='52000000/52000000', Bar='52000000/52000000')
    close = [535, 630, 100, 30]
    callback = EncounterRecognition('Test')
    calls = []

    def recognize(key, image):
        assert image is frame
        if key == 'TestDetailClose':
            text, box = '关闭', close
        elif key == 'TestDetailName':
            text, box = '黄蜂女王', [392, 100, 90, 27]
        else:
            calls.append(key)
            name = key.removeprefix('TestMonster')
            text, box = values[name], enemy._DETAIL_FIELDS[name][0]
        return NS(hit=True, reco_id=1, raw_detail=dict(filtered=[dict(text=text, score=.99, box=box)]))

    ctx = NS(tasker=NS(stopping=False), run_recognition=recognize)

    def invoke(**changes):
        params = dict(mode='close', model_detail=True, detail_owned=True, encounter_id='queen_bee')
        return callback.analyze(ctx, NS(node_name='TestCloseOnce', image=frame,
            custom_recognition_param=json.dumps({**params, **changes})))

    assert invoke(detail_owned=False) is None and invoke(encounter_id='misora') is None
    assert 'profile' not in invoke(model_detail=False).detail and not calls
    result = invoke()
    assert result.box == close and result.detail['profile']['hp'] == 52_000_000
    assert result.detail['profile']['source_sha256'] == enemy.frame_pixel_sha256(frame)
    values['Digits'] = '590'
    result = invoke()
    assert result.box == close and result.detail['profile']['reason'] == 'enemy_panel_conflict'
    del values['Title']  # optional OCR exception cannot invalidate the original close
    assert invoke().detail['profile']['reason'] == 'enemy_panel_unreadable'
    ctx.tasker.stopping = True
    assert invoke() is None


def _multi(count=2, *, area=5, model=True, available=True):
    """Synthetic native receipts for the existing open/read/close sequence."""
    guide = enemy.BY_ID['queen_bee' if count == 2 else 'multi_explosion_relic']
    qid = 770521301 if count == 2 else 770520701
    ids = [qid + 4, qid] if count == 2 else list(range(qid, qid + 5))
    models = _models()
    rows = models.catalog.rows
    rows['quests'][qid] = dict(rows['quests'][101], quest_id=qid, enemy_ids=ids)
    rows['enemies'].update({uid: dict(name='其他怪物', level=400, hp=1234) for uid in ids})
    target = dict(name='黄蜂女王', level=600, hp=52_000_000) if count == 2 else dict(
        name='爆炸·遗物', level=400, hp=17_531_221)
    rows['enemies'][ids[count // 2]] = target
    rows['quests'][770421301] = dict(rows['quests'][102], quest_id=770421301, enemy_ids=[770421305, 770421301])
    rows['enemies'][770421305] = dict(name='护盾·遗物', level=590, hp=289_934)
    rows['enemies'][770421301] = dict(name='黄蜂女王', level=590, hp=48_000_000)
    node = Node(area*10000 + 603, area, 6, 3, 3, (), None)
    route = Route(73, (node,), (node,), 'protocol')
    batch = NS(settings=NS(difficulty=5), checkpoint=lambda: None, last_frame=0)
    saved, tasks, pages = [], [], []

    def observe(value, **kw):
        batch.last_frame += 1
        saved.append(value)

    batch.observation = observe
    batch.transaction = lambda name, fields, send: send(name)
    reader = object.__new__(MaaEncounter)
    reader.stamp, reader.tasker, reader.namespace = lambda **kw: kw, object(), 'Test'
    reader._panel_ready = lambda: available

    def run(suffix, params, *, input=False):
        i = len(tasks)
        assert suffix == ('Read', 'OpenOnce', 'Read', 'CloseOnce', 'Read')[i]
        assert input == (i in (1, 3))
        if i in (2, 3):
            data = dict(page='detail', encounter_id=guide.id, raw_name=guide.name)
            if params.get('model_detail'):
                data['profile'] = dict(target, hp_current=target['hp'], title='魔物详情', source_sha256=str(i)*64)
        else:
            data = dict(page='challenge', layout='dual' if count == 2 else 'multi', encounter_id=None,
                        target=list(enemy._DUAL[0][1] if count == 2 else enemy._MULTI[2]))
        tasks.append((suffix, params))
        pages.append(data)
        name = reader.namespace + suffix
        root = dict(name=name, completed=True, action=dict(name=name, success=True),
                    recognition=dict(best=dict(detail=data)))
        return data, dict(native_ok=True, tasker_inited=True, task_id=i+1, nodes=[root])

    reader._run = run
    observed = reader.observe_ex(batch, 73, node.block_id, model=model)
    assert observed['strategy'] == guide and observed['target_count'] == count
    assert len(tasks) == 5 and len(saved) == 3

    def invoke(**overrides):
        args = dict(tasker=reader.tasker, stamp=reader.stamp, batch=batch, route=route, node=node,
                    scene=NS(kind='ex_challenge'), models=models, detail=observed['model_detail'])
        return enemy.capture_enemy(**{**args, **overrides})

    return NS(invoke=invoke, observed=observed, tasks=tasks, batch=batch, pages=pages, models=models,
              target=target, saved=saved, qid=qid)


@pytest.mark.parametrize('count', (2, 5))
def test_multiple_targets_use_exact_central_profile_on_the_existing_two_detail_frames(count):
    case = _multi(count)
    assert [i for i, (_, p) in enumerate(case.tasks) if p.get('model_detail')] == [2, 3]
    result = case.invoke()
    assert result['quest_id'] == case.qid and result['observed_enemy']['hp'] == case.target['hp']
    assert result['observed_enemy']['server_quest_id'] is None and len(case.saved) == 4
    assert [n['task_id'] for n in case.saved[-1]['native'].values()] == [3, 4]
    assert case.invoke()['reason'] == 'enemy_detail_unverified'  # cannot reuse across frames
    assert len(case.tasks) == 5


def test_multiple_targets_are_optional_and_failed_install_leaves_existing_detail_actions_intact():
    case = _multi(model=False)
    assert 'model_detail' not in case.observed and not any('model_detail' in p for _, p in case.tasks)
    case = _multi(available=False)
    assert case.invoke()['reason'] == 'enemy_detail_unverified'
    assert len(case.tasks) == 5 and not any('model_detail' in p for _, p in case.tasks)


def test_same_named_queen_on_another_floor_never_authorizes_cross_area_substitution():
    case = _multi(area=4)
    assert case.invoke()['reason'] == 'enemy_stats_mismatch'


def test_matching_stats_do_not_override_an_ambiguous_same_area_name():
    case = _multi()
    case.models.catalog.rows['enemies'][101].update(name='黄蜂女王')
    assert case.invoke()['reason'] == 'enemy_ambiguous'


def test_multi_rejects_a_matching_enemy_at_the_wrong_position():
    case = _multi()
    rows = case.models.catalog.rows
    rows['quests'][case.qid]['enemy_ids'].reverse()
    rows['enemies'][case.qid + 4] = dict(name='护盾·遗物', level=600, hp=900_889)
    assert case.invoke()['reason'] == 'enemy_stats_mismatch'


@pytest.mark.parametrize('index,changes', [
    (0, dict(target=[10, 10, 1, 1])), (1, dict(layout='multi')), (4, dict(page='detail')),
    (2, dict(profile={})), (3, dict(raw_name='黄蜂女玉')), (3, dict(encounter_id='misora')),
])
def test_multi_rejects_unlinked_challenge_or_detail(index, changes):
    case = _multi()
    case.pages[index].update(changes)
    assert case.invoke()['reason'] == 'enemy_detail_unverified' and len(case.saved) == 3


def test_multi_rejects_a_different_owner_or_invalid_task():
    case = _multi()
    assert case.invoke(tasker=object())['reason'] == 'enemy_detail_unverified'
    detail = case.observed['model_detail']
    assert case.invoke(detail=replace(detail, enter_id=74))['reason'] == 'enemy_detail_unverified'
    detail.receipts[3]['task_id'] = detail.receipts[2]['task_id']
    assert case.invoke()['reason'] == 'enemy_detail_unverified'
    detail.receipts[3]['task_id'] = 4
    detail.receipts[3]['nodes'][0]['action']['success'] = False
    assert case.invoke()['reason'] == 'enemy_detail_unverified'


@pytest.mark.parametrize('changes, reason', [
    (dict(name='美空'), 'enemy_detail_unverified'), (dict(hp_current=1), 'enemy_invalid_panel'),
    (dict(level=590), 'enemy_panel_conflict'), (dict(source_sha256='2'*64), 'enemy_duplicate_frame'),
])
def test_multi_model_needs_two_complete_distinct_matching_profiles(changes, reason):
    case = _multi()
    case.pages[3]['profile'].update(changes)
    assert case.invoke()['reason'] == reason and len(case.saved) == 3


def _ruka_variant():
    case = _multi(5, area=4)
    rows = case.models.catalog.rows
    real = 'multi_ruka_shadow'
    ids = [251600, 250600, 605601, 602901, 264000]
    for i, level, hp in [(4, 390, 6505993), (5, 400, 13726809)]:
        qid = 770021201 + i * 100000
        enemies = list(range(qid, qid+5))
        rows['quests'][qid] = dict(rows['quests'][101], area=i, quest_id=qid, enemy_ids=enemies)
        for key, uid in zip(enemies, ids):
            rows['enemies'][key] = dict(unit_id=uid, name='流夏的暗影' if uid == 605601 else '其他',
                                        level=level, hp=hp)
    for p in case.pages[2:4]:
        p.update(encounter_id=real, raw_name='流夏的暗影')
        p['profile'].update(name='流夏的暗影', level=400, hp=13726809, hp_current=13726809)
    return case


def test_full_hp_ruka_gives_only_an_r3_sample_not_another_maps_quest():
    case = _ruka_variant()
    result = case.invoke()
    assert result['quest_id'] is result['observed_enemy'] is None
    assert result['reason'] == 'enemy_stats_mismatch' and len(case.saved) == 3
    assert result['ex_sample'] == (770421201, 770521201)


@pytest.mark.parametrize('fault', ('other_team', 'unknown_hp', 'wounded', 'conflict', 'ambiguous'))
def test_inconsistent_ex_data_cannot_supply_an_r3_sample(fault):
    case = _ruka_variant()
    rows = case.models.catalog.rows
    if fault == 'other_team':
        rows['enemies'][770521201]['unit_id'] += 1
    elif fault == 'unknown_hp':
        for p in case.pages[2:4]:
            p['profile'].update(hp=13726800, hp_current=13726800)
    elif fault == 'wounded':
        for p in case.pages[2:4]:
            p['profile']['hp_current'] -= 1
    elif fault == 'conflict':
        case.pages[2]['profile']['level'] = 390
    else:
        rows['quests'][770321201] = dict(rows['quests'][770521201], area=3, quest_id=770321201)
    result = case.invoke()
    assert not result.get('ex_sample') and not result['quest_id']


@pytest.mark.parametrize('server', [None, 101, 103])
def test_only_a_hidden_ex_can_use_an_exact_other_tier_as_a_ranking_sample(monkeypatch, server):
    case = _case(monkeypatch)
    for item in case.reads:
        item[0]['level'] = 390
    for uid in [101, 102]:
        case.models.catalog.rows['enemies'][uid]['unit_id'] = 123456
    node = replace(case.node, quest_id=server)
    route = replace(case.route, nodes=(node,), full_map=(node,))
    report = case.invoke(node=node, route=route)
    assert report.get('ex_sample') == ((101, 102) if server is None else None)
    assert report['quest_id'] is None and not case.saved
