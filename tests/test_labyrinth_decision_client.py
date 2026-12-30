import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pcr_maa.labyrinth.decision_client import DecisionUnavailable, ScreenDecisionClient
from pcr_maa.labyrinth.decision_payload import DecisionPayloadError


@contextmanager
def component(handler, calls):
    class Request(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, self.headers, body))
            code, media, reply = handler(body)
            self.send_response(code)
            self.send_header('Content-Type', media)
            self.send_header('Content-Length', str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with ThreadingHTTPServer(('127.0.0.1', 0), Request) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
        thread.start()
        try:
            class Running:
                port = server.server_port
            yield Running()
        finally:
            server.shutdown()
            thread.join(2)
            assert not thread.is_alive()


def state():
    return dict(enter_id=1, region=1, block_id=10201, difficulty=5, gold=50,
                owned_unit_ids=[110301], owned_relic_ids=[], password='never_send')


def relics():
    return {'choices': [{'choice_num': 1, 'relic_id': 40001, 'count': 1, 'token': 'never_send'}]}


def test_complete_observation_contacts_only_local_service_once_per_decision():
    calls = []
    def reply(request):
        data = json.dumps({'request_id': request['request_id'], 'action': 'select', 'choice_num': 1})
        return 200, 'application/json; charset=UTF-8', data.encode()
    with ScreenDecisionClient(component(reply, calls)) as client:
        for _ in range(2):
            assert client.decide('relic_choice', state(), relics())['choice_num'] == 1
        assert len(calls) == 2
        path, headers, body = calls[0]
        assert path == '/labyrinth/decision' and int(headers['uid']) > 0
        assert headers['uid'] == calls[1][1]['uid'] and body['request_id'] != calls[1][2]['request_id']
        assert 'never_send' not in json.dumps(body)
    with pytest.raises(DecisionUnavailable, match='closed'):
        client.decide('relic_choice', state(), relics())


def test_incomplete_observation_and_local_only_route_never_start_the_service():
    @contextmanager
    def unused():
        pytest.fail('incomplete screen started a service')
        yield
    with ScreenDecisionClient(unused()) as client:
        with pytest.raises(DecisionPayloadError):
            client.decide('relic_choice', dict(state(), gold=None), relics())
        with pytest.raises(DecisionPayloadError):
            client.decide('path', state(), {'map_complete': False, 'map': []})


@pytest.mark.parametrize('code,media,raw,error', [
    (503, 'application/json', b'{}', DecisionUnavailable),
    (302, 'application/json', b'{}', DecisionUnavailable),
    (200, 'text/html', b'{}', DecisionUnavailable),
    (200, 'application/json', b'x' * 65537, DecisionUnavailable),
    (200, 'application/json', b'{"action":"select","action":"noop"}', DecisionUnavailable),
    (200, 'application/json', b'{"request_id":"old","action":"noop"}', DecisionPayloadError),
], ids=['unavailable', 'redirect', 'wrong-media', 'oversize', 'duplicate-key', 'stale'])
def test_bad_or_stale_reply_is_never_reused_or_retried(code, media, raw, error):
    calls = []
    with ScreenDecisionClient(component(lambda _: (code, media, raw), calls)) as client:
        with pytest.raises(error):
            client.decide('relic_choice', state(), relics())
        assert len(calls) == 1


def test_component_absent_does_not_launch_once_per_screen():
    starts = []
    @contextmanager
    def absent():
        starts.append(1)
        raise FileNotFoundError('decision component missing')
        yield
    with ScreenDecisionClient(absent()) as client:
        for _ in range(2):
            with pytest.raises(DecisionUnavailable, match='missing'):
                client.decide('relic_choice', state(), relics())
    assert len(starts) == 1


def test_receipts_distinguish_http_suggestion_from_dispatched_choice(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from pcr_maa.labyrinth.decision_receipts import DecisionReceipts
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.labyrinth import screen_link_choice

    # Free relics now use the verified local tier. LINK tickets still request
    # and dispatch the external recommendation, exercising the full receipt path.
    tickets = dict(choices=[dict(choice_num=1, ticket_id=40001, count=1, token='never_send')])
    observation = dict(scene='ticket_choice', handler='encounters', frame='f' * 64,
                       choices=tickets['choices'], candidate_actions=[
                           dict(type='select_ticket', choice_num=1, ticket_id=40001)])
    game = object.__new__(ScreenGamePort)
    game._latest = observation
    game._checkpoint = lambda: None
    game.runtime = SimpleNamespace(timings=SimpleNamespace(measure=lambda _: nullcontext()))
    game._prepare = lambda name: SimpleNamespace(choose=screen_link_choice.choose,
                                                 dispatch=lambda *_: 'clicked')
    calls = []
    def reply(request):
        data = dict(request_id=request['request_id'], action='select', choice_num=1)
        return 200, 'application/json', json.dumps(data).encode()
    def rows():
        return [json.loads(line) for line in (tmp_path / 'decision-receipts.ndjson').read_text(
            encoding='utf-8').splitlines()]

    with ScreenDecisionClient(component(reply, calls), receipts=DecisionReceipts(tmp_path)) as client:
        progress = dict(state(), actual_difficulty=5)
        client.begin_frame(observation['frame'])
        assert game.suggest(client, 'ticket_choice', tickets, observation,
                            dict(progress, owned_unit_ids=None)) is None
        assert not calls
        action = game.choose_action(observation, progress, client)
        assert [row['stage'] for row in rows()] == [
            'client_ready', 'missing_state', 'starting', 'submitted', 'suggested']
        assert game.dispatch(action, observation) == 'clicked'
        assert rows()[-1]['stage'] == 'adopted'
        assert rows()[-1]['request_id'] == calls[0][2]['request_id']
        assert 'never_send' not in json.dumps(rows())
