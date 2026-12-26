"""Difficulty and wave ownership for the verified CN R3 catalog.

EX waves are shared across difficulties in an area. Boss waves are not.
On floor 3, D1 and D2 even share a wave ID but use different quest IDs.
The mappings below are the checked labyrinth_quest_data and
labyrinth_wave_group_data layouts, not a level inferred from enemy HP.
"""

# First quest, first wave, reward ID. Each row has five variants at stride 100.
_BOSSES = {
    (1, 3): (770330101, 770330101, 133),
    (2, 3): (770330102, 770330101, 233),
    (3, 3): (770330601, 770330601, 333),
    (4, 3): (770331101, 770331101, 333),
    (5, 3): (770331601, 770331601, 333),
    (2, 5): (770530101, 770530101, 253),
    (3, 5): (770530601, 770530601, 353),
    (4, 5): (770531101, 770531101, 353),
    (5, 5): (770531601, 770531601, 553),
}

# Enemy order is part of the model input. Offsets refer to the wave leader.
_WAVES = {
    3: ((1, 2, 0), (1, 3, 2, 0), (4, 5, 0, 6), (1, 4, 3, 0, 2), (2, 1, 4, 3, 0)),
    5: ((0,), (1, 2, 3, 4, 0), (0,), (0,), (0,)),
}


def valid_difficulty(difficulty):
    return type(difficulty) is int and 1 <= difficulty <= 5


def valid_area(difficulty, area):
    return (valid_difficulty(difficulty) and type(area) is int
            and 1 <= area <= (3 if difficulty == 1 else 5))


def boss_matches(quest, difficulty):
    """Check the full identity, including waves reused by adjacent levels."""
    if type(quest) is not dict or not valid_area(difficulty, quest.get('area')):
        return False
    area = quest['area']
    spec = _BOSSES.get((difficulty, area))
    if not spec or any(type(quest.get(k)) is not int for k in
                       ('quest_type', 'quest_id', 'wave_group_id', 'reward_id')):
        return False
    first, wave, reward = spec
    index, suffix = divmod(quest['quest_id'] - first, 100)
    if suffix or not 0 <= index < len(_WAVES[area]):
        return False
    leader = wave + index * 100
    enemies = quest.get('enemy_ids')
    return (quest['quest_type'] == 3 and quest['reward_id'] == reward
            and quest['wave_group_id'] == leader
            and quest.get('is_difficulty5_boss') is (difficulty == 5)
            and quest.get('bucket') == (f'boss_{area}f_d5' if difficulty == 5 else 'boss_other')
            and type(enemies) is list and all(type(v) is int for v in enemies)
            and enemies == [leader + i for i in _WAVES[area][index]])
