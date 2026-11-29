"""Translate observed account-wide upgrades to PCRCalculator v2.11.0 inputs."""


def _number(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError('账号强化数值无效')
    return value


def _numeric_key(key):
    if type(key) is not str or not key.isascii() or not key.isdigit() or str(int(key)) != key:
        raise ValueError('账号强化编号无效')
    return _number(int(key), 1)


def _levels(db, account, progress, notes):
    values = {}
    points = progress.get('attribute_points')
    if points is not None:
        for key, total in points.items():
            talent = _numeric_key(key)
            if talent > 5:
                raise ValueError('五属性编号超出范围')
            if total is None:
                continue
            total = _number(total)
            row = db.execute('SELECT talent_level FROM experience_talent_level WHERE total_point <= ? '
                             'AND ? <= (SELECT max(total_point) FROM experience_talent_level) '
                             'ORDER BY total_point DESC LIMIT 1', (total, total)).fetchone()
            if row:
                values[talent] = row[0]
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
        if level and not db.execute('SELECT 1 FROM experience_talent_level WHERE talent_level=?',
                                    (level,)).fetchone():
            raise ValueError('国服主库中没有此属性等级')
        values[talent] = level
    if len(values) != 5:
        notes.append('缺少的属性等级按 0 计算')
    return {str(i): values.get(i, 0) for i in range(1, 6)}


def _nodes(db, account, progress, notes):
    # Each table has one enhancement ID per available level and zeroes thereafter.
    level_columns = ','.join(f'enhance_level_id_{n}' for n in range(1, 6))
    attributes = progress.get('attribute_nodes')
    skill = account.get('attribute_skill') or {}
    if attributes is None:
        attributes = skill.get('node_levels')
    talent_nodes = {}
    page = None
    if attributes is None:
        notes.append('属性技能节点未知，按未强化计算')
    else:
        for key, value in attributes.items():
            node = _numeric_key(key)
            row = db.execute(f'SELECT page_num,{level_columns} FROM talent_skill_node WHERE node_id=?',
                             (node,)).fetchone()
            if row is None or _number(value) > sum(level > 0 for level in row[1:]):
                raise ValueError('属性技能节点或等级与国服主库不符')
            if (page is not None and row[0] != page) or skill.get('page') not in (None, row[0]):
                raise ValueError('属性技能节点页与账号资料不符')
            page = row[0]
            talent_nodes[key] = value
        if page and page > 1 and not any(talent_nodes.values()):
            notes.append('当前属性页没有已强化节点，未计前页强化')

    latest = progress.get('master_node')
    summary = account.get('master_skill') or {}
    master_nodes = {}
    if latest is None and summary.get('node') is None:
        notes.append('大师技能节点未知，按未强化计算')
    else:
        node = _number(latest['id'] if latest is not None else summary['node'])
        if node:
            row = db.execute(f'SELECT pre_node_id,{level_columns} FROM team_skill_node WHERE node_id=?',
                             (node,)).fetchone()
            if row is None:
                raise ValueError('国服主库缺少大师技能节点')
            maximum = sum(value > 0 for value in row[1:])
            level = _number(latest['level']) if latest is not None else maximum
            if level > maximum:
                raise ValueError('大师技能等级超过国服主库上限')
            if level:
                master_nodes[str(node)] = level
            elif row[0]:
                # The normalized snapshot uses the completed predecessor when the
                # next node is reported at level zero. The engine skips zero entries.
                previous = db.execute(f'SELECT {level_columns} FROM team_skill_node WHERE node_id=?',
                                      (row[0],)).fetchone()
                if previous is None:
                    raise ValueError('国服主库缺少大师技能前置节点')
                master_nodes[str(row[0])] = sum(value > 0 for value in previous)
        elif latest is not None and _number(latest['level']) != 0:
            raise ValueError('大师技能节点与等级不符')
    return talent_nodes, master_nodes


def _roles(db, account, progress, notes):
    roles = progress.get('role_slots')
    if roles is None:
        roles = account.get('unit_roles')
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
            row = db.execute('SELECT mastery_id FROM unit_role_mastery_id WHERE unit_role_id=? AND slot_id=?',
                             (role_id, idx)).fetchone()
            if row is None:
                raise ValueError('国服主库缺少对应的职能槽位')
            mastery = row[0]
            if (level, enhancement) != (0, 0) and not db.execute(
                'SELECT 1 FROM unit_role_mastery_enhance_data WHERE mastery_id=? AND slot_level=? AND enhance_level=?',
                (mastery, level, enhancement),
            ).fetchone():
                raise ValueError('职能强化等级与国服主库不符')
            result[str(mastery)] = [level, enhancement]
    if len(result) != 32:
        notes.append('缺少的职能强化按未强化计算')
    return result


def team_training(db, account: dict) -> tuple[dict, list[str]]:
    """Return explicit per-request settings; upstream workers retain omitted values."""
    notes = []
    progress = account.get('calculator_progress') or {}
    levels = _levels(db, account, progress, notes)
    talents, masters = _nodes(db, account, progress, notes)
    roles = _roles(db, account, progress, notes)
    return dict(TalentSkillLevels=levels, TalentSkillNodeLevels=talents,
                MasterSkillNodeLevels=masters, RoleMastery=roles), notes
