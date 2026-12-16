"""Opt-in, one-frame MuMu reader shared by the GUI and the Labyrinth worker.

The isolated worker returns a standard Android RGBA/gzip frame to Maa. No
MuMu input functions, package discovery, additional DLLs or resident service.
"""
import ctypes as ct
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys


_MANAGER = 'e327b464cce9e4d3378fd311211c4f894a8c29ca99af69f8eabd9ad6852ba1a1'
_RENDERER = '8ded2b5d334cbe875e7e1223bb0b5d0eaa3fcaf1b1558e9a9d15095e41e02d0f'
_WIDTH, _HEIGHT = 1920, 1080
_WORKER = 'runtime/capture/PcrMuMuFrame.exe'


def _root():
    # Never accept a user-supplied library path or search the current directory.
    if sys.platform != 'win32' or ct.sizeof(ct.c_void_p) != 8:
        raise ValueError('Only Windows x64 is supported')
    path = ct.create_unicode_buffer(260)
    if ct.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, path) or not path.value:
        raise ValueError('Program Files unavailable')
    return Path(path.value) / 'Netease/MuMuPlayer-12.0'


def _verified(path, expected):
    if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Unknown MuMu binary')
    return path


def _frame_worker(package):
    """Accept only the helper shipped in this package. An unbuilt checkout uses Python."""
    target = package / _WORKER
    index = package / 'package-manifest.json'
    if not index.exists() and not target.exists():
        return None
    if index.resolve(strict=True) != index or index.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('Invalid package manifest')
    manifest = json.loads(index.read_bytes())
    rows = manifest.get('files') if isinstance(manifest, dict) else None
    if not isinstance(rows, list):
        raise ValueError('Invalid package manifest')
    matches = [row for row in rows if isinstance(row, dict) and row.get('path') == _WORKER]
    if not matches and not target.exists():
        return None
    if (len(matches) != 1 or type(matches[0].get('size')) is not int
            or not 0 < matches[0]['size'] <= 4 * 1024 * 1024
            or target.stat().st_size != matches[0]['size']):
        raise ValueError('Missing or unverified frame helper')
    return _verified(target, matches[0].get('sha256'))


def _process_start(pid):
    from ctypes import wintypes as wt
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = wt.DWORD, wt.BOOL, wt.DWORD
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.GetProcessTimes.argtypes = (wt.HANDLE,) + (ct.POINTER(wt.FILETIME),) * 4
    kernel.WaitForSingleObject.argtypes = wt.HANDLE, wt.DWORD
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)  # query limited information + synchronize
    if not handle:
        raise ValueError('MuMu process not accessible')
    try:
        times = [wt.FILETIME() for _ in range(4)]
        if (not kernel.GetProcessTimes(handle, *(ct.byref(t) for t in times))
                or kernel.WaitForSingleObject(handle, 0) != 258):  # WAIT_TIMEOUT = still running
            raise ValueError('MuMu process no longer running')
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def local_adb(connection):
    """Accept the bundled ADB and the identical copy reported by device discovery."""
    try:
        root = _root()
        main = root / 'nx_main/adb.exe'
        path = Path(connection['adb_path'])
        if path == main:
            return True
        if path != root / 'nx_device/12.0/shell/adb.exe':
            return False
        return (main.resolve(strict=True) == main and path.resolve(strict=True) == path
                and hashlib.sha256(main.read_bytes()).digest() == hashlib.sha256(path.read_bytes()).digest())
    except (KeyError, TypeError, ValueError, OSError):
        return False


def prepare(connection, server, logical, physical):
    """Return a fixed read command only after checking the current ADB binding."""
    if (os.environ.get('PCR_MUMU_CAPTURE') != '1' or server != 'cn-bilibili'
            or type(logical) is not int or not 1 <= logical <= 255
            or type(physical) is not str or not physical.isascii() or not physical.isdigit()
            or physical.startswith('0') or len(physical) > 20):
        return None
    try:
        root = _root()
        if not local_adb(connection):
            return None
        manager = _verified(root / 'nx_main/MuMuManager.exe', _MANAGER)
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        # The GUI owner's control thread can be blocked reading a Windows pipe.
        # A child inheriting that pipe may hang even during Python startup.
        reply = subprocess.run([str(manager), 'info', '-v', '0'], capture_output=True,
                               stdin=subprocess.DEVNULL, check=True, timeout=5, creationflags=flags)
        info = json.loads(reply.stdout)
        if (not isinstance(info, dict) or info.get('index') != '0'
                or info.get('is_process_started') is not True or info.get('is_android_started') is not True
                or info.get('adb_host_ip') != '127.0.0.1' or type(info.get('adb_port')) is not int
                or connection['serial'] != f"127.0.0.1:{info['adb_port']}"
                or type(info.get('pid')) is not int or not 0 < info['pid'] < 2**32):
            return None
        pid = info['pid']
        source = Path(__file__).resolve()
        helper = _frame_worker(source.parents[2])
        command = [str(helper)] if helper else [sys.executable, '-I', '-S', '-B', str(source)]
        command.extend((str(logical), str(pid), str(_process_start(pid))))
        subprocess.run(command, check=True, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=flags)
        return command
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
        return None


def probe(request):
    """The GUI supplies its verified binding and constructs its own fixed command."""
    if (not isinstance(request, dict)
            or set(request) != {'adb_path', 'serial', 'app_package', 'logical', 'physical'}
            or request['app_package'] != 'com.bilibili.priconne'
            or not all(isinstance(request[k], str) and request[k] for k in ('adb_path', 'serial'))):
        return None
    command = prepare(request, 'cn-bilibili', request['logical'], request['physical'])
    if command:
        return ('native ' if len(command) == 4 else '') + ' '.join(command[-2:])
    return None


def _renderer(root):
    path = _verified(root / 'nx_device/12.0/shell/sdk/external_renderer_ipc.dll', _RENDERER)
    lib = ct.WinDLL(str(path))
    number = ct.c_int
    pointer = ct.POINTER(number)
    lib.nemu_connect.argtypes = ct.c_wchar_p, number
    lib.nemu_disconnect.argtypes = (number,)
    lib.nemu_disconnect.restype = None
    lib.nemu_get_display_id.argtypes = number, ct.c_char_p, number
    lib.nemu_capture_display.argtypes = number, ct.c_uint, number, pointer, pointer, ct.POINTER(ct.c_ubyte)
    return lib


def _pixels(lib, root, logical):
    handle = lib.nemu_connect(str(root), 0)
    if handle <= 0:
        raise ValueError('Connection failed')
    try:
        def check_display():
            if not 1 <= logical <= 255 or lib.nemu_get_display_id(handle, b'com.bilibili.priconne', 0) != logical:
                raise ValueError('Game display changed')

        def read(length, buffer):
            w, h = ct.c_int(), ct.c_int()
            if (lib.nemu_capture_display(handle, logical, length, ct.byref(w), ct.byref(h), buffer)
                    or (w.value, h.value) != (_WIDTH, _HEIGHT)):
                raise ValueError('Unexpected capture or size')

        check_display()
        read(0, None)
        stride = 4 * _WIDTH
        pixels = (ct.c_ubyte * (stride * _HEIGHT))()
        read(len(pixels), pixels)
        check_display()
        data = memoryview(pixels).cast('B')
        return b''.join(data[i:i + stride] for i in range(len(data) - stride, -1, -stride))
    finally:
        lib.nemu_disconnect(handle)


def _write_frame(logical, pid, started):
    # The renderer writes status lines to stdout, even on disconnect.
    with os.fdopen(os.dup(sys.stdout.fileno()), 'wb') as output:
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        if _process_start(pid) != started:
            raise ValueError('MuMu restarted')
        root = _root()
        pixels = _pixels(_renderer(root), root, logical)
        if _process_start(pid) != started:
            raise ValueError('MuMu restarted during capture')
        header = struct.pack('<4I', _WIDTH, _HEIGHT, 1, 1)
        output.write(gzip.compress(header + pixels, compresslevel=0, mtime=0))


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['--probe']:
            line = sys.stdin.buffer.readline(8193)
            if len(line) > 8192 or not line.endswith(b'\n'):
                sys.exit(1)
            print(probe(json.loads(line)) or 'unavailable')
        elif len(sys.argv) == 4:
            _write_frame(*map(int, sys.argv[1:]))
        else:
            sys.exit(1)
    except (OSError, ValueError, AttributeError, RecursionError):
        sys.exit(1)
