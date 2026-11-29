"""Ask the pinned local decision service about one observed Labyrinth screen."""
import http.client
import json
import secrets
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from .decision_component import DecisionComponent, DecisionComponentError
from .decision_payload import DecisionPayloadError, build_request, verify_response
from .decision_receipts import DecisionReceipts


class DecisionUnavailable(RuntimeError):
    """This observation has no usable answer from the local service."""


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate decision response field')
    return result


class ScreenDecisionClient:
    """One child service per GUI run, started only for a complete observation."""

    def __init__(self, component, *, refresh_min_balance=0, timeout=8.0, receipts=None):
        self._component = component
        self._reserve = refresh_min_balance
        self._timeout = timeout
        self._stack = ExitStack()
        self._port = None
        self._startup_error = None
        self._closed = False
        self._receipts = receipts
        self._frame = None
        self._recommendation = None
        # The upstream uses this positive number only to group decision logs.
        self._local_log_id = str(secrets.randbelow(2**63 - 1) + 1)

    @classmethod
    def for_repository(cls, repository, run_directory=None, *, refresh_min_balance=0):
        root = Path(repository).resolve()
        if run_directory is None:
            run_directory = root / '.runtime' / 'labyrinth-decision' / uuid4().hex
        return cls(DecisionComponent(root, Path(run_directory)), refresh_min_balance=refresh_min_balance,
                   receipts=DecisionReceipts(run_directory))

    def __enter__(self):
        if self._closed:
            raise DecisionUnavailable('decision_client_closed')
        self._record('service', 'client_ready')
        return self

    def __exit__(self, exc_type, exc, traceback):
        self._closed = True
        self._stack.close()

    def _record(self, kind, stage, **fields):
        if self._receipts is not None:
            self._receipts.write(kind, stage, frame=self._frame, **fields)

    def begin_frame(self, frame):
        self._frame = frame
        self._recommendation = None

    def missing_state(self, kind, missing):
        self._record(kind, 'missing_state', missing=missing)

    def record_selection(self, observation, action, *, dispatched=False):
        if self._recommendation is None or self._frame != observation.get('frame'):
            return
        from .decision_selection import adopted_choice
        kind, reply = self._recommendation
        matches = adopted_choice(kind, reply, observation, action)
        if matches and not dispatched:
            return
        self._record(kind, 'adopted' if matches else 'not_adopted', request_id=reply['request_id'],
                     action=(action or {}).get('type'), choice_num=reply.get('choice_num'))
        self._recommendation = None

    def _service_port(self, kind, request_id):
        if self._closed:
            raise DecisionUnavailable('decision_client_closed')
        if self._startup_error is not None:
            raise DecisionUnavailable(self._startup_error)
        if self._port is None:
            self._record(kind, 'starting', request_id=request_id)
            try:
                service = self._stack.enter_context(self._component)
                port = service.port
                if type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError('decision_component_port_invalid')
                self._port = port
            except (RuntimeError, OSError, ValueError) as exc:
                self._stack.close()
                if isinstance(exc, DecisionComponentError):
                    reason = str(exc).split(':', 1)[0]
                elif isinstance(exc, FileNotFoundError):
                    reason = 'decision_component_file_missing'
                else:
                    reason = type(exc).__name__
                    if getattr(exc, 'winerror', None) is not None:
                        reason = f'WinError {exc.winerror}'
                self._startup_error = reason
                raise DecisionUnavailable(self._startup_error) from exc
        return self._port

    def decide(self, kind, common, observed):
        self._recommendation = None
        request_id = uuid4().hex
        try:
            request = build_request(kind, common, observed, request_id)
        except DecisionPayloadError as exc:
            self._record(kind, 'invalid_request', request_id=request_id, reason=str(exc))
            raise
        body = json.dumps(request, allow_nan=False, separators=(',', ':')).encode('utf-8')
        try:
            port = self._service_port(kind, request_id)
        except DecisionUnavailable as exc:
            self._record(kind, 'unavailable', request_id=request_id, reason=str(exc))
            raise
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=self._timeout)
        try:
            connection.request('POST', '/labyrinth/decision', body, headers={
                'Content-Type': 'application/json', 'uid': self._local_log_id,
                'Accept': 'application/json', 'Connection': 'close',
            })
            self._record(kind, 'submitted', request_id=request_id)
            response = connection.getresponse()
            if response.status != 200:
                raise DecisionUnavailable(f'decision_service_http_{response.status}')
            if response.getheader('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
                raise DecisionUnavailable('decision_response_type_invalid')
            raw = response.read(65537)
            if len(raw) > 65536:
                raise DecisionUnavailable('decision_response_too_large')
            data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
        except DecisionUnavailable as exc:
            self._record(kind, 'rejected', request_id=request_id, reason=str(exc))
            raise
        except (http.client.HTTPException, OSError, ValueError) as exc:
            self._record(kind, 'rejected', request_id=request_id, reason=type(exc).__name__)
            raise DecisionUnavailable('decision_service_response_unavailable') from exc
        finally:
            connection.close()
        try:
            reply = verify_response(request, data, refresh_min_balance=self._reserve)
        except DecisionPayloadError as exc:
            self._record(kind, 'rejected', request_id=request_id, reason=str(exc))
            raise
        action = reply['action']
        self._record(kind, 'noop' if action == 'noop' else 'suggested', request_id=request_id,
                     action=action, choice_num=reply.get('choice_num'))
        if action != 'noop':
            self._recommendation = (kind, reply)
        return reply
