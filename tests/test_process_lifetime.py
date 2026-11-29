import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(os.name != 'nt', reason='Windows job ownership')
def test_child_terminates_when_its_python_owner_exits(tmp_path):
    """Observe the child through a process handle held before terminating the owner."""
    ready = tmp_path / 'ready'
    owner_script = """
import os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from pcr_maa.process_lifetime import kill_on_parent_exit
with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)']) as child:
    with kill_on_parent_exit(child):
        marker = Path(sys.argv[2]).with_suffix('.tmp')
        marker.write_text(str(child.pid), encoding='ascii')
        marker.replace(sys.argv[2])
        time.sleep(15)
"""
    source = Path(__file__).resolve().parents[1] / 'src'
    owner = subprocess.Popen([sys.executable, '-B', '-c', owner_script, str(source), str(ready)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    child_handle = None
    try:
        deadline = time.monotonic() + 10
        while not ready.is_file() and time.monotonic() < deadline and owner.poll() is None:
            time.sleep(.05)
        assert ready.is_file(), f'child registration failed, owner exit={owner.poll()}'
        child_handle = kernel.OpenProcess(0x00100000, False, int(ready.read_text(encoding='ascii')))
        assert child_handle and kernel.WaitForSingleObject(child_handle, 0) == 258
        owner.kill()
        owner.wait(timeout=5)
        assert kernel.WaitForSingleObject(child_handle, 5000) == 0
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        if child_handle:
            kernel.CloseHandle(child_handle)
