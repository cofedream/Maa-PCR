"""Build the offline companion for installations carrying a known published hotfix."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

if __package__:
    from .release_baselines import BASELINE_HASHES, baseline_filename
else:
    from release_baselines import BASELINE_HASHES, baseline_filename


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'scripts/hotfix_baselines'
# Public issue #16 distributed these same four replacements for both releases.
LABYRINTH_RETEST = (
    'assets/resource/pipeline/labyrinth.json', 'src/pcr_maa/labyrinth/game_session.py',
    'src/pcr_maa/labyrinth/scene.py', 'src/pcr_maa/labyrinth/session.py',
)
# Each hotfix was subsequently shipped in the second revision in the pair.
KNOWN_FILES = {
    (82, 84): LABYRINTH_RETEST,
    (83, 84): LABYRINTH_RETEST,
    (90, 92): (
        'assets/resource/pipeline/abyss.json', 'assets/resource/pipeline/preset_execution.json',
        'assets/resource/pipeline/schedule_onekey.json', 'assets/resource/pipeline/schedule_quick.json',
        'src/pcr_maa/abyss_native.py', 'src/pcr_maa/onekey_flow.py', 'src/pcr_maa/onekey_history.py',
        'src/pcr_maa/onekey_page.py', 'src/pcr_maa/preset_execution_native.py',
        'src/pcr_maa/schedule_onekey.py', 'src/pcr_maa/schedule_quick.py',
    ),
    (93, 94): ('src/pcr_maa/preset_execution.py', 'src/pcr_maa/preset_result_reconcile.py'),
}
# The repair CLI imports the same locking and validation code as the updater.
# Embedded Python and its stdlib extensions load independently of the old installation.
RUNTIME_FILES = (
    'python.exe', 'python3.dll', 'python313.dll', 'python313.zip', 'LICENSE.txt',
    '_ctypes.pyd', 'libffi-8.dll', '_bz2.pyd', '_lzma.pyd', '_hashlib.pyd', '_ssl.pyd', '_socket.pyd', '_uuid.pyd',
    'select.pyd', 'libcrypto-3.dll', 'libssl-3.dll', 'vcruntime140.dll', 'vcruntime140_1.dll',
)
MODULES = ('scripts/repair_hotfix_baseline.py', 'src/pcr_maa/__init__.py',
           'src/pcr_maa/player_maintenance.py', 'src/pcr_maa/player_update.py')


def checked_bytes(content, sha256, label):
    if hashlib.sha256(content).hexdigest() != sha256:
        raise ValueError(f'repair_input_hash_mismatch: {label}')
    return content


def release_rows(revision):
    path = ROOT / baseline_filename(revision)
    manifest = json.loads(checked_bytes(path.read_bytes(), BASELINE_HASHES[revision], path.name))
    return manifest['update']['version'], {row['path']: row['sha256'] for row in manifest['files']}


def repair_payload():
    payload = {}
    baselines = {}
    with zipfile.ZipFile(ASSETS / 'originals.zip') as originals:
        for (revision, hotfix_revision), names in KNOWN_FILES.items():
            version, old_rows = release_rows(revision)
            _, fixed_rows = release_rows(hotfix_revision)
            files = {}
            for name in names:
                sha, hotfix = old_rows[name], fixed_rows[name]
                if sha == hotfix:
                    raise ValueError(f'unchanged_hotfix_file: {name}')
                payload['payload/' + sha] = checked_bytes(originals.read(sha), sha, name)
                files[name] = {'sha256': sha, 'hotfix_sha256': [hotfix]}
            baselines[BASELINE_HASHES[revision]] = {'version': version, 'files': files}
    data = {'schema_version': 1, 'baselines': baselines}
    payload['repair-data.json'] = (json.dumps(data, indent=2) + '\n').encode('utf-8')
    return payload


def add_041_repair(files, player, original, output):
    """Bind both offline routes to this sealed payload, including its updater."""
    from tempfile import TemporaryDirectory
    if __package__:
        from .build_pcr_player_patch import build_patch_from_manifest, maintenance as m
    else:
        from build_pcr_player_patch import build_patch_from_manifest, maintenance as m
    target = m._sha(player / m.MANIFEST)
    index = m._read_json(output / 'update-index.json')
    delta, = index['patches']
    m._require(index['target_manifest_sha256'] == target and index['version'] == 'v0.4.1'
        and delta['base_manifest_sha256'] == m.SHOP_PREVIEW_BASE, 'v041_delta_mismatch')
    files['from-040.zip'] = checked_bytes(
        m._path(output, delta['name']).read_bytes(), delta['sha256'], 'from-040.zip')
    with TemporaryDirectory(dir=output) as temp:
        path = Path(temp) / 'from-041.zip'
        result = build_patch_from_manifest(original, player, path, m.FIRST_041_MANIFEST,
                                           repair_041=target)
        files['from-041.zip'] = checked_bytes(path.read_bytes(), result['sha256'], 'from-041.zip')
    data = {'target': target, 'from-040.zip': delta['sha256'], 'from-041.zip': result['sha256']}
    files['repair-041.json'] = json.dumps(data, indent=2).encode('utf-8')
    files['scripts/repair_update_041.py'] = (ROOT / 'scripts/repair_update_041.py').read_bytes()
    files['修复更新到 v0.4.1.bat'] = files['repair-update.bat'].replace(
        b'repair_hotfix_baseline.py', b'repair_update_041.py')
    guide = ('更新到修复后的 v0.4.1\r\n\r\n'
             '适用于更新失败并已回滚的正式 v0.4.0，以及需要补装本次修复的首发 v0.4.1。\r\n'
             '请先完成当前批次并退出软件。把整个修复包解压到原安装目录以外的新文件夹，保留里面两个 ZIP。\r\n'
             '双击“修复更新到 v0.4.1.bat”，选择含 MFAAvalonia.exe 的原安装目录，等成功后从原目录启动。\r\n'
             '修复不会自动启动游戏。如果修复意外中断，请保留两个目录，再次运行同一入口恢复。\r\n\r\n')
    files['使用说明.txt'] = guide.encode('utf-8-sig') + files['使用说明.txt'].decode('utf-8-sig').encode('utf-8')


def build(player, output, *, original_041=None):
    files = repair_payload()
    manifest = json.loads((player / 'package-manifest.json').read_bytes())
    hashes = {row['path']: row['sha256'] for row in manifest['files']}
    for name in RUNTIME_FILES:
        source = 'runtime/python/' + name
        files['python/' + name] = checked_bytes((player / source).read_bytes(), hashes[source], source)
    files['python/python313._pth'] = b'python313.zip\r\n.\r\n'
    for name in MODULES:
        files[name] = (ROOT / name).read_bytes()
    files['repair-update.bat'] = (ASSETS / 'repair-update.bat').read_text(encoding='utf-8').replace('\n', '\r\n').encode('utf-8')
    files['使用说明.txt'] = (ASSETS / '使用说明.txt').read_bytes()
    files['LICENSE'] = (ROOT / 'LICENSE').read_bytes()
    files['licenses/Apache-2.0.txt'] = (ROOT / 'docs/licenses/nuget/CalcBindingAva/2.5.3/LICENSE').read_bytes()
    if original_041 is not None:
        add_041_repair(files, player, original_041, output.parent)
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(files.items()):
            entry = zipfile.ZipInfo(name)
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, content)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--player', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    options = parser.parse_args()
    build(options.player, options.output)
