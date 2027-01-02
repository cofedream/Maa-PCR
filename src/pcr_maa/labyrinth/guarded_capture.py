"""Check MuMu's live package display on both sides of each cached SDK capture."""
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import weakref

from maa.controller import CustomController

from .. import mumu_capture as mm, native, player_log


def _read_codes(pipe, results):
    try:
        while pipe.read(1) == b'1':
            results.put(True)
    except (OSError, ValueError):
        pass
    finally:
        results.put(False)


def _close_child(process, reader):
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)
    reader.join(timeout=1)
    process.stdout.close()


class DisplayWatch:
    """Read a live display id without sharing Maa's cached MuMu connection."""
    def __init__(self, identity):
        self.codes = queue.SimpleQueue()
        self.lock = threading.Lock()
        self.process = child = subprocess.Popen(
            [sys.executable, '-I', '-S', '-B', str(Path(mm.__file__).resolve()), '--watch-display'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        reader = threading.Thread(target=_read_codes, args=(child.stdout, self.codes), daemon=True)
        reader.start()
        self.cleanup = weakref.finalize(self, _close_child, child, reader)
        try:
            self._write(json.dumps(identity, separators=(',', ':')).encode('ascii') + b'\n')
            if not self.matches(timeout=5):
                raise ValueError('Display verification failed')
        except BaseException:
            self.close()
            raise

    def _write(self, frame):
        if len(frame) > 8192 or self.process.stdin.write(frame) != len(frame):
            raise ValueError('Display verification write failed')

    def matches(self, timeout=1):
        with self.lock:
            if not self.cleanup.alive or self.process.poll() is not None:
                return False
            try:
                self._write(b'?')
                if self.codes.get(timeout=timeout):
                    return True
            except (queue.Empty, OSError, ValueError):
                pass
            self.cleanup()
            return False

    def close(self):
        with self.lock:
            self.cleanup()


class CheckedCapture(CustomController):
    """Keep the inner controller at the same scale. Input remains ADB-only."""
    def __init__(self, transport, display, *, readonly=False, confirm_focus=None):
        super().__init__()
        self.transport = transport
        self.display = display
        self.readonly = readonly
        self.confirm_focus = confirm_focus
        self.failed = False
        self.failure_reason = None
        self.observed = False

    def connect(self):
        return self._live() and self.transport.connected

    def connected(self):
        return not self.failed and self.transport.connected

    def close(self):
        self.failed = True
        self.failure_reason = 'closed'
        self.observed = False
        self.display.close()

    def request_uuid(self):
        return self.transport.uuid

    def get_features(self):
        return 0

    def _fail(self, reason):
        if not self.failed:
            try:
                player_log.text(f'MuMu 直连截图校验失败：{reason}。将在重新核对显示和前台后继续。')
            except Exception:
                pass
        self.failed = True
        self.failure_reason = reason
        self.observed = False

    def _live(self, *, focus=False):
        # Re-check on every call instead of latching failure forever: cold start
        # or in-app transitions can briefly lose the foreground query while the
        # same verified display is still selected. Input stays blocked until a
        # fresh frame passes the verification again.
        try:
            if not self.display.matches():
                self._fail('display_watch_mismatch')
                return False
            if focus and self.confirm_focus is not None and not self.confirm_focus():
                self._fail('foreground_not_game')
                return False
        except Exception as exc:
            self._fail('live_check_' + type(exc).__name__)
            return False
        self.failed = False
        self.failure_reason = None
        return True

    def screencap(self):
        if not self._live():
            raise RuntimeError('capture_display_changed')
        try:
            job = native.wait_job(self.transport.post_screencap(), seconds=10, short_frame=True)
            image = job.get() if job.succeeded else None
            if image is None or image.shape != (720, 1280, 3):
                self._fail('invalid_screenshot')
                raise RuntimeError('capture_display_changed')
            if not self._live(focus=True):
                raise RuntimeError('capture_display_changed')
            self.observed = True
            self.failed = False
            self.failure_reason = None
            return image
        except Exception as exc:
            if not (isinstance(exc, RuntimeError) and str(exc) == 'capture_display_changed'):
                self._fail('screencap_' + type(exc).__name__)
            raise

    def _send(self, action, *args):
        if self.readonly or not self.observed or not self._live(focus=True):
            return False
        try:
            if native.wait_job(action(*args), seconds=20).succeeded:
                return True
        except Exception:
            pass
        self._fail('input_action_failed')
        return False

    def click(self, x, y):
        return self._send(self.transport.post_click, x, y)

    def swipe(self, x1, y1, x2, y2, duration):
        return self._send(self.transport.post_swipe, x1, y1, x2, y2, duration)

    def shell(self, cmd, timeout):
        # Channel notice detection uses these fixed, read-only requests.
        if not self._live() or cmd not in ('dumpsys window windows', 'dumpsys window displays',
                                          'uiautomator dump /dev/tty'):
            return None
        try:
            result = native.wait_job(self.transport.post_shell(cmd, timeout=5000), seconds=6)
            if result.succeeded and self._live():
                return result.get()
        except Exception as exc:
            self._fail('shell_' + type(exc).__name__)
        if not self.failed:
            self._fail('shell_query_failed')
        return None

    def denied(self, *args):
        return False

    start_app = stop_app = touch_down = touch_move = touch_up = denied
    click_key = input_text = key_down = key_up = denied
