"""Read the selected national-server master for a local clan battle calculation."""
from contextlib import contextmanager
from pathlib import Path
import re

from pcr_data import (
    DataError,
    read_clan_battle_boss,
    read_clan_battle_maps,
    read_clan_battle_periods,
    read_unit_equipment_slots,
)

from .database import verified_database


def cached_master_identity(data_dir=None):
    """Verify the currently selected pcr-data master and return its path and identity."""
    info = verified_database(data_dir)
    if info is None:
        raise ValueError('Cannot verify the current CN master cache')
    return Path(info.path), {
        'sha256': info.sha256, 'content_version': str(info.version),
    }


@contextmanager
def open_master(product_root: Path, version: str, *, data_dir=None):
    """Only the snapshot's exact version can describe this account's battle."""
    if not isinstance(version, str) or not re.fullmatch(r'[1-9][0-9]{11}', version):
        raise ValueError('账号资料缺少有效的国服主库版本号。')
    try:
        info = verified_database(data_dir, version=version)
    except (OSError, ValueError, DataError) as exc:
        raise ValueError(f'无法读取国服主库 {version}，请检查缓存目录。') from exc
    if info is None or str(info.version) != version:
        raise ValueError(f'账号资料所需的国服主库 {version} 缺失或校验失败，请在黎明界更新游戏数据库后刷新资料。')
    yield info


def battle_layout(db_path, period, phases):
    """Resolve all visible slots, including neighbours used to navigate the boss list."""
    try:
        periods = [row for row in read_clan_battle_periods(db_path)
                   if row.start_time[:7] == period.replace('-', '/')]
        if len(periods) != 1:
            raise ValueError(f'国服主库中 {period} 的公会战期次缺失或不唯一，请更新游戏数据库和账号资料。')
        maps = read_clan_battle_maps(db_path, periods[0].clan_battle_id)
        names, levels = None, {}
        for row in maps:
            if row.phase not in phases:
                continue
            bosses = [read_clan_battle_boss(db_path, row.map_id, slot) for slot in range(1, 6)]
            current = [boss.name for boss in bosses]
            values = [boss.level for boss in bosses]
            if (any(boss.slot != n for n, boss in enumerate(bosses, 1))
                    or any(type(name) is not str or not name.strip() or len(name) > 100 for name in current)
                    or len(set(current)) != 5 or names is not None and names != current
                    or any(type(level) is not int or not 1 <= level <= 9999 for level in values)
                    or row.phase in levels and levels[row.phase] != values):
                raise ValueError('当期首领名称或等级不唯一，无法安全核对目标。')
            names, levels[row.phase] = current, values
    except DataError as exc:
        raise ValueError('无法从国服主库核对当期五个首领。') from exc
    if not names:
        raise ValueError('当期主库没有与游戏页面对应的公会战阶段。')
    return names, levels


def resolve_target(db_path, job: dict) -> int:
    period, phase, slot = job.get('period'), job.get('phase'), job.get('boss')
    first, last = job.get('round_min'), job.get('round_max')
    if (not isinstance(period, str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', period)
            or phase not in ('A', 'B', 'C', 'BC', 'D', 'E') or type(slot) is not int or not 1 <= slot <= 5
            or type(first) is not int or not 1 <= first <= 100_000
            or last is not None and (type(last) is not int or not first <= last <= 100_000)):
        raise ValueError('作业的期次、阶段、Boss 编号或周目无效。')
    try:
        periods = [row for row in read_clan_battle_periods(db_path)
                   if row.start_time[:7] == period.replace('-', '/')]
        if len(periods) != 1:
            raise ValueError(f'国服主库中 {period} 的公会战期次缺失或不唯一。')
        maps = read_clan_battle_maps(db_path, periods[0].clan_battle_id)
    except DataError as error:
        raise ValueError(str(error)) from error

    # A guide may be labelled BC or leave its upper lap open. Only maps allowed by
    # BOTH restrictions are applicable. A single estimate must cover the same enemy.
    upper = 100_000 if last is None else last
    selected = [row for row in maps
                if row.lap_num_from <= upper
                and (row.lap_num_to is None or row.lap_num_to >= first)]
    phases = set(phase)
    targets = set()
    previous_end = 0
    for row in selected:
        start, end = row.lap_num_from, row.lap_num_to
        if (type(start) is not int or (end is not None and type(end) is not int)
                or start <= previous_end or (end is not None and end < start)):
            raise ValueError('国服主库的周目区间无效或重叠。')
        previous_end = 100_000 if end is None else end
        if row.phase not in phases:
            continue
        if row.param_adjust_id or row.param_adjust_interval:
            raise ValueError('此周目的敌人属性会随周目调整，当前计算器无法复现。')
        try:
            boss = read_clan_battle_boss(db_path, row.map_id, slot)
        except DataError as error:
            raise ValueError(f'国服主库中 {slot} 号 Boss 的敌人记录缺失或不唯一。') from error
        if job.get('boss_name') and job['boss_name'] != boss.name:
            raise ValueError(f'作业 Boss 名称与国服主库的“{boss.name}”不匹配。')
        targets.add(boss.enemy_id)
    if len(targets) != 1:
        raise ValueError('该作业的阶段和周目没有对应的敌人，或跨越了不同敌人。')
    return targets.pop()


def equipment_slots(db_path, unit_id: int, rank: int) -> list[bool]:
    if type(unit_id) is not int or unit_id <= 0 or type(rank) is not int or rank <= 0:
        raise ValueError('角色编号或 Rank 无效。')
    try:
        return list(read_unit_equipment_slots(db_path, unit_id, rank))
    except DataError as error:
        raise ValueError(f'国服主库缺少角色 {unit_id} 在 Rank {rank} 的完整装备槽记录。') from error
