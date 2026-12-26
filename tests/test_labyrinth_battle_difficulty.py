"""Catalog examples are synthetic copies of the verified CN quest/wave identities."""
import pytest

from pcr_maa.labyrinth.battle_difficulty import boss_matches, valid_area, valid_difficulty


@pytest.mark.parametrize('difficulty', range(1, 6))
def test_difficulty_one_ends_after_the_third_area(difficulty):
    assert valid_difficulty(difficulty)
    assert [n for n in range(7) if valid_area(difficulty, n)] == list(range(1, 4 if difficulty == 1 else 6))


@pytest.mark.parametrize('value', (True, False, None, 1.0, '1', 0, -1, 6))
def test_only_supported_integer_difficulties_and_areas(value):
    assert not valid_difficulty(value)
    assert not valid_area(value, 1) and not valid_area(5, value)


# Frost wolf on floor 3, chimera on floor 5. The D2 quest reuses a D1 wave.
_EXAMPLES = {
    (1, 3): (770330301, 770330301, 133),
    (2, 3): (770330302, 770330301, 233),
    (3, 3): (770330801, 770330801, 333),
    (4, 3): (770331301, 770331301, 333),
    (5, 3): (770331801, 770331801, 333),
    (2, 5): (770530101, 770530101, 253),
    (3, 5): (770530601, 770530601, 353),
    (4, 5): (770531101, 770531101, 353),
    (5, 5): (770531601, 770531601, 553),
}


def boss_example(difficulty, area):
    qid, wave, reward = _EXAMPLES[difficulty, area]
    return dict(quest_type=3, quest_id=qid, area=area, wave_group_id=wave, reward_id=reward,
                enemy_ids=[wave + 4, wave + 5, wave, wave + 6] if area == 3 else [wave],
                bucket=f'boss_{area}f_d5' if difficulty == 5 else 'boss_other',
                is_difficulty5_boss=difficulty == 5)


@pytest.mark.parametrize('difficulty,area', _EXAMPLES)
def test_boss_quest_is_eligible_on_exactly_one_difficulty(difficulty, area):
    quest = boss_example(difficulty, area)
    assert [d for d in range(1, 6) if boss_matches(quest, d)] == [difficulty]
    for key in tuple(quest):
        assert not boss_matches({k: v for k, v in quest.items() if k != key}, difficulty)


@pytest.mark.parametrize('change', [
    dict(quest_id=770330301), dict(quest_id=770330303), dict(quest_id=770330802),
    dict(area=5), dict(quest_type=2), dict(quest_type=3.0), dict(bucket='boss_3f_d5'),
    dict(is_difficulty5_boss=0), dict(wave_group_id=770330302), dict(reward_id=133),
    dict(enemy_ids=[770330301]), dict(enemy_ids=[770330305, 770330306, 770330302, 770330307]),
    dict(enemy_ids=[770330306, 770330305, 770330301, 770330307]),
    dict(enemy_ids=[770330305, 770330306, 770330301.0, 770330307]),
])
def test_a_false_d5_flag_alone_never_identifies_another_boss(change):
    assert not boss_matches({**boss_example(2, 3), **change}, 2)


def test_d2_quest_id_can_be_an_escort_instead_of_the_boss_leader():
    quest = dict(boss_example(2, 3), quest_id=770330102, wave_group_id=770330101,
                 enemy_ids=[770330102, 770330103, 770330101])
    assert boss_matches(quest, 2)
    quest['wave_group_id'] = quest['quest_id']
    assert not boss_matches(quest, 2)
