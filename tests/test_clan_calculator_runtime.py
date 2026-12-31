import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from pcr_maa import clan_calculator_runtime as runtime


REQUEST = {
    'IsGuildBattle': True, 'PlayerList': [{'unitId': 100101 + n * 100} for n in range(5)],
    'GuildEnemyList': [401811401], 'NeedOnceResult': True,
    'Settings': {'UseFixedRandomSeed': True, 'RandomSeed': 666},
}
VERSION = '202611131613'


# A real subprocess owns an ephemeral local listener. Test the same transport
# and parent-lifetime logic without installing game data on the CI machine.
STAND_IN = r"""
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
mode = sys.argv[1]
if mode == 'early_exit':
    sys.exit(38)
if mode == 'no_listen':
    time.sleep(60)
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/simulate':
            self.send_error(404)
            return
        batch = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if mode == 'slow':
            time.sleep(60)
        success = mode != 'row_error'
        obj = [dict(Success=success, CurrentSeed=q['Settings']['RandomSeed']) for q in batch]
        if mode == 'wrong_rows':
            obj = []
        if mode == 'bad_success':
            obj = [dict(Success=1)]
        body = (b'{' if mode == 'bad_json' else json.dumps(obj).encode())
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
srv = HTTPServer(('127.0.0.1', 0), Handler)
print('Now listening on: http://127.0.0.1:' + str(srv.server_port), flush=True)
srv.serve_forever()
"""


@pytest.fixture
def local_server(monkeypatch, tmp_path):
    child_procs, versions = [], []

    def install(mode):
        def launch(stage, cache, version_settings):
            assert cache == tmp_path
            versions.append(json.loads(version_settings))
            child = subprocess.Popen([sys.executable, '-I', '-u', '-c', STAND_IN, mode],
                                     cwd=stage, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            child_procs.append(child)
            return child

        monkeypatch.setattr(runtime, '_check_install', lambda *args: None)
        monkeypatch.setattr(runtime, '_launch', launch)
        return lambda **kw: runtime.run_batch(Path('fake.exe'), tmp_path, VERSION, [REQUEST], **kw)

    yield install, versions
    for child in child_procs:
        assert child.poll() is not None
    assert not list(tmp_path.glob('.maa-sim-*'))


@pytest.mark.parametrize('mode, success', [('ok', True), ('row_error', False)])
def test_child_owns_loopback_and_original_rows_are_returned(local_server, monkeypatch, mode, success):
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    install, versions = local_server
    assert install(mode)() == [{'Success': success, 'CurrentSeed': 666}]
    assert versions == [dict(CharacterVersionJP=10067700, BossVersionJP=10066500,
                             BossVersionCN=202611131613, useJP=False, useQA=False, useLatestProd=False, newAB=False)]


@pytest.mark.parametrize('mode,message', [('early_exit', '38'), ('no_listen', '启动超时'),
                                         ('slow', '模拟超时'), ('wrong_rows', '数量'),
                                         ('bad_success', '格式'), ('bad_json', 'JSON')])
def test_failure_reaps_child_and_releases_work_directory(local_server, mode, message):
    install, _ = local_server
    timeout = .5 if mode == 'no_listen' else 15
    with pytest.raises(runtime.CalculatorError, match=message):
        install(mode)(timeout=timeout)


@pytest.mark.parametrize('expired, message', [(True, '模拟超时'), (False, '断开')])
def test_disconnect_distinguishes_watchdog_from_server(monkeypatch, expired, message):
    process = Mock()
    timer = Mock()

    def arm(delay, kill):
        if expired:
            timer.start.side_effect = kill
        return timer

    monkeypatch.setattr(runtime.threading, 'Timer', arm)
    monkeypatch.setattr(runtime, '_await_port', Mock(return_value=1))
    monkeypatch.setattr(runtime, '_post', Mock(side_effect=ConnectionResetError()))
    with pytest.raises(runtime.CalculatorError, match=message):
        runtime._exchange(process, None, b'', 1, runtime.time.monotonic() + 15)
    assert process.kill.call_count == int(expired)


def test_bounded_response_is_checked_before_read(local_server, monkeypatch):
    install, _ = local_server
    monkeypatch.setattr(runtime, '_RESPONSE_LIMIT', 5)
    with pytest.raises(runtime.CalculatorError, match='响应过大'):
        install('ok')()


def test_cancel_reaps_started_process(local_server, monkeypatch):
    install, _ = local_server
    run = install('ok')
    def interrupt(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(runtime, '_post', interrupt)
    with pytest.raises(KeyboardInterrupt):
        run()


def test_refuse_nonofficial_file_and_invalid_request_before_launch(tmp_path):
    fake = tmp_path / 'PCRCalculatorServer.exe'
    fake.write_bytes(b'not the release')
    with pytest.raises(runtime.CalculatorError, match='官方'):
        runtime.run_batch(fake, tmp_path, VERSION, [REQUEST])
    for input_ in (dict(REQUEST, account='fake'), dict(REQUEST, PlayerList=[{'account': 1}] * 5),
                   dict(REQUEST, Settings={'RandomSeed': 'private-text'}),
                   dict(REQUEST, Settings={'unrelated': 123}), dict(REQUEST, IsGuildBattle=False)):
        with pytest.raises(runtime.CalculatorError, match='五人公会战'):
            runtime.run_batch(fake, tmp_path, VERSION, [input_])
    with pytest.raises(runtime.CalculatorError, match='12 位'):
        runtime.run_batch(fake, tmp_path, 'latest', [REQUEST])
    with pytest.raises(runtime.CalculatorError, match='最多'):
        runtime.run_batch(fake, tmp_path, VERSION, [REQUEST] * (runtime.MAX_BATCH + 1))


def test_same_cache_refuses_concurrent_owner(tmp_path):
    with runtime._quota_lock(tmp_path / '.maa-simulation.lock'):
        with pytest.raises(runtime.CalculatorError, match='缓存'):
            runtime.run_batch(tmp_path / 'unused', tmp_path, VERSION, [REQUEST])
