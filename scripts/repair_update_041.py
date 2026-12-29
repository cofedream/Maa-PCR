"""Offline v0.4.0 upgrade and first v0.4.1 refresh. Never launch the GUI or a task."""
import argparse
from pathlib import Path
import sys
import zipfile

BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BUNDLE / 'src'))
from pcr_maa import player_maintenance as m
from pcr_maa import player_update as updater


def repair(player, bundle=BUNDLE, *, check=False, process_probe=None):
    player, bundle = m._root(player), m._root(bundle)
    if bundle.is_relative_to(player):
        raise ValueError('请把修复工具解压到原安装目录以外。')
    m._path(player, 'MFAAvalonia.exe')
    data = m._read_json(m._path(bundle, 'repair-041.json'))
    target = data['target']
    m._require(updater._digest(target), 'invalid_v041_repair')
    sources = {m.SHOP_PREVIEW_BASE: 'from-040.zip', m.FIRST_041_MANIFEST: 'from-041.zip'}
    probe = process_probe or m._processes
    if probe(player):
        raise ValueError('请先退出 Maa-PCR，等待任务和 Agent 结束。')
    with updater._worker_lock(player):
        pending = m._recovery_material(player)
        if pending:
            intent = pending[1]
            base = intent['old_manifest_sha256']
            if check or base not in sources or intent['new_manifest_sha256'] != target:
                raise ValueError('还有一次更新未完成。请先使用对应的更新工具恢复。')
            return m.recover_update(player, process_probe=probe,
                repair_041=target if base == m.FIRST_041_MANIFEST else None)
        manifest = m._path(player, m.MANIFEST)
        base = m._sha(manifest)
        if base == target:
            m._verify(player, m._rows(m._read_json(manifest)))
            return {'status': 'up_to_date'}
        if base not in sources:
            raise ValueError('请选择正式 v0.4.0 或 v0.4.1 的原安装目录。')
        name = sources[base]
        archive = m._path(bundle, name)
        m._require(m._sha(archive) == data[name], 'repair_archive_changed')
        with zipfile.ZipFile(archive) as patch:
            link = m._json(patch.read(m.PATCH))
            m._require(link['base_manifest_sha256'] == base
                and link['target_manifest_sha256'] == target, 'repair_archive_mismatch')
        if check:
            m._verify(player, m._rows(m._read_json(manifest)))
            return {'status': 'ready'}
        return m.apply_update(player, archive, process_probe=probe,
            repair_041=target if base == m.FIRST_041_MANIFEST else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--player', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        print('正在核对安装文件，请保持程序关闭，等待操作完成。', flush=True)
        result = repair(args.player, check=args.check)
        print({
            'updated': '已更新到修复后的 v0.4.1。请从原目录启动 Maa-PCR。',
            'up_to_date': '当前已经是修复后的 v0.4.1，无需重复安装。',
            'ready': '检查通过，尚未安装。',
            'rolled_back': '已恢复上次中断前的版本。请再次运行本工具安装修复。'
        }[result['status']])
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as error:
        reason = {
            'payload_hash_mismatch': '安装目录的程序文件与原清单不符。',
            'payload_missing': '缺少必要文件。请检查所选目录，完整解压修复包。',
            'player_or_agent_running': '请完全退出 Maa-PCR，等待任务和 Agent 结束。',
            'updater_worker_running': '更新器正在运行，请等它退出。',
            'update_failed_rolled_back': '已回滚。请关闭占用安装文件的程序，再运行本工具。',
            'update_rollback_incomplete': '回滚遇到文件冲突，请保留安装目录和修复工具。'
        }.get(str(error), str(error))
        print('修复停止。' + reason, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
