"""Check actual module paths in the packaged settings-only GUI, without starting a task."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]
CRT = ('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll',
       'msvcp140_1.dll', 'msvcp140_atomic_wait.dll', 'concrt140.dll')


def close_settings_window(pid):
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    windows = []

    @callback
    def visit(handle, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(512)
            user.GetWindowTextW(handle, title, len(title))
            if 'PCR 玩家设置隔离验收' in title.value:
                windows.append(handle)
        return True

    user.EnumWindows(visit, 0)
    assert len(windows) == 1 and user.PostMessageW(windows[0], 0x0010, 0, 0)


def test_packaged_gui_loads_local_crt_and_wheel(tmp_path):
    value = os.environ.get('PCR_PLAYER_PACKAGE_ROOT')
    if os.name != 'nt' or not value:
        pytest.skip('Requires an explicitly prepared Windows player candidate')
    package = Path(value).resolve()
    assert package.is_relative_to(ROOT / '.runtime')
    with tempfile.TemporaryDirectory(prefix='gui-crt-', dir=ROOT / '.runtime') as folder:
        repo = Path(folder) / 'p'
        app = repo / '.runtime/player-win32-20260929/count-restore-fix/formal-settings/app'
        for target in (repo, app):
            shutil.copytree(package, target, ignore=shutil.ignore_patterns('.runtime'))
        (app / 'pcr-repository.txt').write_text(str(repo), encoding='utf-8')
        (app / 'player-settings.ready').write_bytes(b'PCR PLAYER SETTINGS COUNT RESTORE WIN32 ONLY\n')
        startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
        with (tmp_path / 'gui.log').open('wb') as log:
            proc = subprocess.Popen([str(app / 'MFAAvalonia.exe'), '--pcr-settings-diagnostic'],
                                    cwd=app, startupinfo=startup, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT)
            try:
                ready = app / 'diagnostic' / f'ready-{proc.pid}.json'
                deadline = time.monotonic() + 60
                while not ready.is_file() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.2)
                assert ready.is_file() and proc.poll() is None, f'GUI failed to start: {proc.poll()}'
                query = f'(Get-Process -Id {proc.pid}).Modules.FileName | ConvertTo-Json -Compress'
                paths = json.loads(subprocess.check_output(
                    ['pwsh', '-NoProfile', '-NonInteractive', '-Command', query], timeout=15))
                close_settings_window(proc.pid)
                assert proc.wait(timeout=25) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        wheel = app / 'runtime/python/Lib/site-packages/maa/bin'
        expected = [app / name for name in CRT] + [wheel / 'MaaFramework.dll', wheel / 'MaaToolkit.dll']
        names = {path.name.lower() for path in expected}
        actual = [Path(path) for path in paths if Path(path).name.lower() in names]
        (tmp_path / 'gui-modules.json').write_text(json.dumps([str(p) for p in actual], indent=2), encoding='utf-8')
        assert set(actual) == set(expected)
