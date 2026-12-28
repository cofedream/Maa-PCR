"""Install the pinned upstream server and its runtime data, outside the app bundle."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.error import URLError
from urllib.request import urlopen
import zipfile

from .. import clan_calculator_runtime as runtime

VERSION = '2.11.0'
PACKAGE = f'PCRCalculator-{VERSION}-win-x64.zip'
RELEASE = f'https://github.com/cc004/PCRCalculator/releases/download/v{VERSION}/{PACKAGE}'
PACKAGE_SIZE = 143845724
PACKAGE_SHA256 = '42bf8558909eb6e14b4ba5c4c1ff484a9e00c27ce1934b4d8ff1c947a6975e6b'


def location(root):
    return Path(root) / '.runtime' / 'labyrinth-calculator' / VERSION / runtime._SERVER


def cache_dir(root):
    # Reuse the existing data files and the same interprocess lock.
    return Path(root).resolve() / '.runtime' / 'clan-calculator-cache'


def _download(path):
    with urlopen(RELEASE, timeout=45) as response, path.open('xb') as out:
        remaining = PACKAGE_SIZE
        while chunk := response.read(1024 * 1024):
            remaining -= len(chunk)
            if remaining < 0:
                raise runtime.CalculatorError('下载的压缩包大小不符。')
            out.write(chunk)


def _unpack(archive, stage):
    with Path(archive).open('rb') as source:
        if (Path(archive).stat().st_size != PACKAGE_SIZE
                or hashlib.file_digest(source, 'sha256').hexdigest() != PACKAGE_SHA256):
            raise runtime.CalculatorError(f'文件校验失败，请选择完整的官方 {PACKAGE}。')
        with zipfile.ZipFile(source) as package:
            for entry in package.infolist():
                name = entry.filename
                if name == f'{VERSION}/PCRGuildCalculator_Data/StreamingAssets/Datas/rainbow.json':
                    relative = runtime._DICTIONARY
                elif name.startswith(f'{VERSION}/server/') and not entry.is_dir() and not name.endswith('.meta'):
                    relative = Path(name.removeprefix(f'{VERSION}/server/'))
                    if relative.parts[0] not in ('Data', 'Models', runtime._SERVER, 'classdata.tpk'):
                        continue
                else:
                    continue
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as incoming, target.open('xb') as out:
                    shutil.copyfileobj(incoming, out)
    runtime.verify_install(stage / runtime._SERVER)


def install(root, archive=None, *, installed=None):
    """Stage and verify before promotion. A failed import leaves the old copy usable."""
    exe = location(root)
    parent = exe.parent.parent
    parent.mkdir(parents=True, exist_ok=True)
    if archive is None and installed is None and exe.is_file():
        try:
            runtime.verify_install(exe)
            return exe
        except runtime.CalculatorError:
            pass
    with tempfile.TemporaryDirectory(prefix='prepare-', dir=parent) as work:
        stage = Path(work) / 'server'
        if installed is not None:
            # The clan trial feature owns its settings. Copy only the verified
            # upstream files and keep its original installation untouched.
            runtime._check_install(installed, stage)
        else:
            if archive is None:
                archive = Path(work) / PACKAGE
                _download(archive)
            _unpack(archive, stage)
        if exe.is_file():
            try:
                runtime.verify_install(exe)
                return exe
            except runtime.CalculatorError:
                pass
        # A damaged installation can contain user files. Keep it recoverable.
        old = parent / ('previous-' + Path(work).name)
        if exe.parent.exists():
            exe.parent.rename(old)
        try:
            stage.rename(exe.parent)
        except OSError:
            if old.exists():
                old.rename(exe.parent)
            raise
    return exe


def prepare_assets(app, models, progress):
    """Exercise the official simulator at D5 with borrowed units only, one seed per wave."""
    from .battle_difficulty import boss_matches
    from .battle_work import ordinary_pool
    from .calculator import SEEDS

    quests = models.catalog.rows['quests']
    targets = [q for area in range(1, 6) for q in ordinary_pool(models, area)]
    targets += sorted(qid for qid, q in quests.items() if q['quest_type'] == 2 or boss_matches(q, 5))
    roster = sorted(app.inputs.npc.keys() & models.catalog.rows['units'].keys())
    count = max(len(targets), (len(roster)+4)//5)
    if not targets or len(roster) < 5:
        raise ValueError('model')
    for i in range(count):
        quest = quests[targets[i % len(targets)]]
        team = tuple(roster[(5*i+j) % len(roster)] for j in range(5))
        context = dict(db_version=models.catalog.version, area=quest['area'], difficulty=5,
                       owned_unit_ids=list(team), quest_id=quest['quest_id'],
                       alpha_rupee=5000, relic_ids=[40005, 11001, 21001])
        app.compare(quest, context, [team], (11, 21, 31, 41), 5, timeout=120, seeds=SEEDS[:1])
        if progress:
            progress(i+1, count)


def trial(root, database, *, assets=False):
    from ..database import DATABASE_SNAPSHOT
    from .battle_runtime import _load
    from .calculator import Calculator, SEEDS
    from .calculator_inputs import Training

    token = DATABASE_SNAPSHOT.set(database)
    try:
        models = _load().models
    finally:
        DATABASE_SNAPSHOT.reset(token)
    if models is None:
        raise ValueError('model')
    # Fixed borrowed roles only. This tests the actual labyrinth endpoint and
    # does not log in, read a player's box or award a counted run.
    quest = models.catalog.rows['quests'][770110101]
    app = Calculator(root, location(root), database, Training(database.version, {}, {}, ()))
    try:
        app.open()
        if assets:
            def report(done, total):
                if done == total or done % max(1, (total+19)//20) == 0:
                    print(f'assets {done}/{total}', file=sys.stderr, flush=True)
            prepare_assets(app, models, report)
        results = app.probe(quest, timeout=180, seeds=SEEDS)
        if len(results) != 1 or results[0].samples != 3:
            raise ValueError('calculator_invalid_result')
    finally:
        app.close()


def prepare(root, mode, source=None):
    if mode in ('trial', 'assets'):
        from ..database import current_snapshot
        if not location(root).is_file():
            return 'missing'
        database = current_snapshot()
        if not (database.version and database.path and database.facts):
            return 'database'
        trial(root, database, assets=mode == 'assets')
        return 'prepared' if mode == 'assets' else 'ready'
    if mode == 'download':
        install(root)
    elif mode == 'import' and source:
        install(root, source)
    elif mode == 'reuse' and source:
        install(root, installed=source)
    else:
        raise ValueError('missing_source')
    return 'installed'


def main(args):
    mode, *sources = args
    try:
        status = prepare(Path.cwd(), mode, *sources)
    except (URLError, TimeoutError):
        status = 'network'
    except runtime.CacheBusy:
        status = 'busy'
    except runtime.CalculatorError:
        status = 'resources' if mode in ('trial', 'assets') else 'invalid'
    except (ValueError, LookupError, TypeError, OSError, zipfile.BadZipFile) as error:
        status = 'model' if str(error) == 'model' else 'resources' if mode in ('trial', 'assets') else 'invalid'
    print(json.dumps(dict(version=VERSION, status=status)))
    return 0 if status in ('ready', 'installed', 'prepared') else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
