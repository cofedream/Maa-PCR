"""Translate observed account-wide upgrades to PCRCalculator v2.11.0 inputs."""
from pcr_data import (
    DataError,
    read_experience_talent_levels,
    read_talent_skill_nodes,
    read_team_skill_nodes,
    read_unit_role_mastery_enhancements,
    read_unit_role_mastery_slots,
)

from .i18n import t


def _number(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError('账号强化数值无效')
    return value


def _numeric_key(key):
    if type(key) is not str or not key.isascii() or not key.isdigit() or str(int(key)) != key:
        raise ValueError('账号强化编号无效')
    return _number(int(key), 1)


def _levels(db_path, account, progress, notes):
    values = {}
    levels = None

    def load_levels():
        nonlocal levels
        if levels is None:
            try:
                levels = read_experience_talent_levels(db_path)
            except DataError as error:
                raise ValueError('国服主库缺少经验天赋等级表') from error
        return levels

    points = progress.get('attribute_points')
    if points is not None:
        table = load_levels()
        maximum = max((row.total_point for row in table), default=None)
        for key, total in points.items():
            talent = _numeric_key(key)
            if talent > 5:
                raise ValueError('五属性编号超出范围')
            if total is None:
                continue
            total = _number(total)
            if maximum is not None and total <= maximum:
                candidates = [row for row in table if row.total_point <= total]
                if candidates:
                    values[talent] = max(candidates, key=lambda row: row.total_point).talent_level
    seen = set()
    for row in account.get('attribute_levels') or []:
        talent = _number(row['talent_id'], 1)
        if talent > 5 or talent in seen:
            raise ValueError('五属性编号无效或重复')
        seen.add(talent)
        level = row.get('level')
        if level is None:
            continue
        _number(level)
        if talent in values and values[talent] != level:
            raise ValueError('五属性点数与等级不符')
        if level and not any(item.talent_level == level for item in load_levels()):
            raise ValueError('国服主库中没有此属性等级')
        values[talent] = level
    if len(values) != 5:
        notes.append(t('pcr.clan.calculator.training.levels'))
    return {str(i): values.get(i, 0) for i in range(1, 6)}


def _nodes(db_path, account, progress, notes):
    # Each table has one enhancement ID per available level and zeroes thereafter.
    attributes = progress.get('attribute_nodes')
    skill = account.get('attribute_skill') or {}
    if attributes is None:
        attributes = skill.get('node_levels')
    talent_nodes_table = team_nodes_table = None

    def talent_table():
        nonlocal talent_nodes_table
        if talent_nodes_table is None:
            try:
                talent_nodes_table = {row.node_id: row for row in read_talent_skill_nodes(db_path)}
            except DataError as error:
                raise ValueError('国服主库缺少技能节点表') from error
        return talent_nodes_table

    def team_table():
        nonlocal team_nodes_table
        if team_nodes_table is None:
            try:
                team_nodes_table = {row.node_id: row for row in read_team_skill_nodes(db_path)}
            except DataError as error:
                raise ValueError('国服主库缺少技能节点表') from error
        return team_nodes_table

    talent_nodes = {}
    page = None
    if attributes is None:
        notes.append(t('pcr.clan.calculator.training.nodes'))
    else:
        for key, value in attributes.items():
            node = _numeric_key(key)
            row = talent_table().get(node)
            if row is None or _number(value) > sum(level > 0 for level in row.enhance_level_ids):
                raise ValueError('属性技能节点或等级与国服主库不符')
            if (page is not None and row.page_num != page) or skill.get('page') not in (None, row.page_num):
                raise ValueError('属性技能节点页与账号资料不符')
            page = row.page_num
            talent_nodes[key] = value
        if page and page > 1 and not any(talent_nodes.values()):
            notes.append(t('pcr.clan.calculator.training.nodes_2'))

    latest = progress.get('master_node')
    summary = account.get('master_skill') or {}
    master_nodes = {}
    if latest is None and summary.get('node') is None:
        notes.append(t('pcr.clan.calculator.training.nodes_3'))
    else:
        node = _number(latest['id'] if latest is not None else summary['node'])
        if node:
            row = team_table().get(node)
            if row is None:
                raise ValueError('国服主库缺少大师技能节点')
            maximum = sum(value > 0 for value in row.enhance_level_ids)
            level = _number(latest['level']) if latest is not None else maximum
            if level > maximum:
                raise ValueError('大师技能等级超过国服主库上限')
            if level:
                master_nodes[str(node)] = level
            elif row.pre_node_id:
                # The normalized snapshot uses the completed predecessor when the
                # next node is reported at level zero. The engine skips zero entries.
                previous = team_table().get(row.pre_node_id)
                if previous is None:
                    raise ValueError('国服主库缺少大师技能前置节点')
                master_nodes[str(row.pre_node_id)] = sum(value > 0 for value in previous.enhance_level_ids)
        elif latest is not None and _number(latest['level']) != 0:
            raise ValueError('大师技能节点与等级不符')
    return talent_nodes, master_nodes


def _roles(db_path, account, progress, notes):
    roles = progress.get('role_slots')
    if roles is None:
        roles = account.get('unit_roles')
    slots_table = enhancements = None

    def load_slots():
        nonlocal slots_table
        if slots_table is None:
            try:
                slots_table = {(row.unit_role_id, row.slot_id): row.mastery_id
                               for row in read_unit_role_mastery_slots(db_path)}
            except DataError as error:
                raise ValueError('国服主库缺少职能强化表') from error
        return slots_table

    def load_enhancements():
        nonlocal enhancements
        if enhancements is None:
            try:
                enhancements = {(row.mastery_id, row.slot_level, row.enhance_level)
                                for row in read_unit_role_mastery_enhancements(db_path)}
            except DataError as error:
                raise ValueError('国服主库缺少职能强化表') from error
        return enhancements

    result = {}
    observed = set()
    for role in roles or []:
        role_id = _number(role['role_id'], 1)
        if role_id > 8 or role_id in observed:
            raise ValueError('职能编号无效或重复')
        observed.add(role_id)
        slots = set()
        for slot in role['slots']:
            idx = _number(slot['slot'], 1)
            if idx > 4 or idx in slots:
                raise ValueError('职能槽位无效或重复')
            slots.add(idx)
            level, enhancement = slot.get('slot_level'), slot.get('enhance_level')
            if level is None or enhancement is None:
                continue
            _number(level)
            _number(enhancement)
            mastery = load_slots().get((role_id, idx))
            if mastery is None:
                raise ValueError('国服主库缺少对应的职能槽位')
            if (level, enhancement) != (0, 0) and (mastery, level, enhancement) not in load_enhancements():
                raise ValueError('职能强化等级与国服主库不符')
            result[str(mastery)] = [level, enhancement]
    if len(result) != 32:
        notes.append(t('pcr.clan.calculator.training.roles'))
    return result


def team_training(db_path, account: dict) -> tuple[dict, list[str]]:
    """Return explicit per-request settings; upstream workers retain omitted values."""
    notes = []
    progress = account.get('calculator_progress') or {}
    levels = _levels(db_path, account, progress, notes)
    talents, masters = _nodes(db_path, account, progress, notes)
    roles = _roles(db_path, account, progress, notes)
    return dict(TalentSkillLevels=levels, TalentSkillNodeLevels=talents,
                MasterSkillNodeLevels=masters, RoleMastery=roles), notes
