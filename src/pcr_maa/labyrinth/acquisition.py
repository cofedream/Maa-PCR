"""Fixed protocol acquisition plugged into Batch; Maa owns game handoff/play.

The authenticated client and game adapter come from the same Owner session.
Explicit SDK phase restoration never retries or replays a labyrinth operation.
A concrete game adapter must qualify restore_opening before GUI execution.
"""
import asyncio,re
from time import monotonic
from dataclasses import dataclass,replace
from .routes import Node,SMART_MODE
from .batch import BatchStopped,current_position_basis
from .snapshots import OpeningSnapshot,canonical_map,validate_opening_graph
from .handoff import match_current_marker_consensus,VisibleBindingFailure
from .portrait_cache import joined_portrait_readback
from .interrupted_launch import InterruptedLaunch, interrupted_launch

def _score_enhancements(before, after):
    """Optional, same-session TOP evidence only. A missing list is not empty."""
    def nodes(row):
        values = row.get('labyrinth_enhance_node_list')
        if type(values) is not list or len(values) > 256:
            return None
        found = set()
        for value in values:
            if type(value) is str and re.fullmatch('[1-9][0-9]{0,9}', value):
                value = int(value)
            if type(value) is not int or not 0 < value <= 2_147_483_647:
                return None
            found.add(value)
        return found
    first, second = nodes(before), nodes(after)
    if first is None or first != second:
        return None
    return tuple(sorted(first.intersection((11, 21, 31, 41))))


@dataclass(frozen=True)
class _CreationAck:
    client:object
    generation:object
    account_id:int
    enter_id:int
    guild_id:int
    difficulty:int
    operation_id:str
    nodes:tuple
    creation:dict

@dataclass(frozen=True)
class _FreshMap:
    """Read-only ENTER graph for filtering. Never a game or movement receipt."""
    ack: _CreationAck
    sequence: int
    paused: float
    started: float
    enhancements: tuple | None


class GatewayIdle(Exception):
    """Owner-only evidence to archive, never settle, a missing response."""
    def __init__(self, port, operation_id, top):
        self.port, self.operation_id, self.top = port, operation_id, top


class GatewayOpening(Exception):
    """One new-session proof for a screened, untouched opening only."""
    def __init__(self, port, window, oid, top, started):
        self.window, self.oid, self.top = window, oid, top
        self.generation = port.client.session_generation
        self.sequence = port.client.request_sequence
        self.paused = getattr(port.stopped, 'paused_seconds', 0)
        self.started = started


@dataclass(frozen=True)
class _ObservedOpening:
    client:object
    generation:object
    account_id:int
    snapshot:OpeningSnapshot
    operation_id:str
    source_record:dict
    launch:InterruptedLaunch|None=None

@dataclass(frozen=True)
class _ScorePermit:
    """Single handoff from a verified map boundary to one matching retirement."""
    client:object
    game:object
    binding:object
    generation:object
    snapshot:OpeningSnapshot
    block_id:int
    frame:int

class ProtocolAcquisitionPort:
    def __init__(self,client,game,binding,*,stopped=lambda:False):
        self.client,self.game,self.binding=client,game,binding
        self.stopped=stopped
        self.runner=asyncio.Runner()
        self.sequence=0;self.game_frame=-1;self.openings={};self.creations={};self.closed=False
        self._game_enter_id=None
        self._creation_acks={};self._opening_receipts={};self._created_snapshots={};self._observed_openings={}
        self._prior_launch=None
        self._play_started=False;self._play_finished=False
        self._resume_after_clear=False;self._resume_after_defeat=False
        self._score_resume=None;self._score_retire=None;self._score_retired=False
        self._score_nodes=None
        self._idle=None
        self.entry_started=False
        self._gateway_idle=None
        self._gateway_opening=None
        self._screen_permit=None
        self._fresh_map=None
        self._handoff_receipt=None

    def _fail(self,code):
        self.close()
        raise BatchStopped(code)

    def _checkpoint(self):
        if self.closed:raise BatchStopped('protocol_binding_unknown')
        if self.stopped():self._fail('stopped')

    def _protocol(self):
        self._checkpoint()
        if (self.client.phase!='protocol' or not self.client.logged_in
                or type(self.client.auth.viewer_id) is not int
                or self.client.auth.viewer_id!=self.binding.account_id):
            self._fail('protocol_binding_unknown')

    def _game_phase(self):
        self._checkpoint()
        if self.client.phase!='game' or self.client.logged_in:
            self._fail('game_phase_unknown')

    def _run(self,method,*args):
        self._checkpoint()
        try:value=self.runner.run(method(*args))
        except asyncio.CancelledError:self._fail('stopped')
        except Exception:
            self.close();raise
        self._checkpoint()
        return value

    def _call(self,method,*args):
        # Once the matching TOP/RESUME/TOP was read, only retire may consume
        # that proof. An intervening endpoint revokes it.
        if self._score_retire is not None or self._score_resume is not None:self._fail('score_retire_unverified')
        self._protocol()
        value=self._run(method,*args)
        self._protocol()
        return value

    def stamp(self,**fields):
        self.sequence+=1
        return dict(verified=True,binding=self.binding.payload(),frame=self.sequence,**fields)

    def _checked_launch(self,top):
        if self._prior_launch is None:return None
        launch,generation,journal=self._prior_launch
        if (not launch.matches(top) or generation is not self.client.session_generation
                or (journal.last_event() or {}).get('operation_id')!=launch.launch_id):
            self._fail('opening_changed')
        return launch

    def top(self):
        self._checkpoint()
        if self.client.phase=='game':
            # Permission is minted only by this port's fresh completed play
            # result. Clear it before the one explicit SDK login attempt.
            if not self._resume_after_clear:self._fail('protocol_resume_not_allowed')
            self._resume_after_clear=False
            try:resumed=self._run(self.client.resume_protocol)
            except BatchStopped:raise
            except Exception:self._fail('protocol_resume_failed')
            if resumed is not True:self._fail('protocol_resume_failed')
            self._protocol()
            self.openings.pop(self._game_enter_id,None)
            self.creations.pop(self._game_enter_id,None)
            self._creation_acks.pop(self._game_enter_id,None);self._opening_receipts.pop(self._game_enter_id,None);self._created_snapshots.pop(self._game_enter_id,None);self._observed_openings.pop(self._game_enter_id,None)
            self._game_enter_id=None
        value=self._call(self.client.top)
        self._checked_launch(value)
        self._remember_idle(value)
        enter=value.get('enter_id')
        if enter is None:enter=0
        if type(enter) is not int or enter<0:self._fail('top_unknown')
        return self.stamp(enter_id=enter,fresh_start=enter==0,**{k:value[k] for k in ('guild_id','difficulty') if k in value})

    def _remember_idle(self,top):
        self._idle=None
        generation=getattr(self.client,'session_generation',None)
        sequence=getattr(self.client,'request_sequence',None)
        if generation is not None and type(sequence) is int and top.get('enter_id') in (None,0):
            self._idle=(generation,sequence,top)

    def _gateway_stopped(self):
        event=getattr(self.stopped,'event',None)
        return self.stopped() or (event is not None and event.is_set())

    def _gateway_empty(self,value,generation,oid):
        if (self.client.session_generation is generation or self.client.session_generation is None
                or value.top.get('enter_id') not in (None,0)):
            self._fail('restart_state_changed')
        self._remember_idle(value.top)
        self._gateway_idle=GatewayIdle(self,oid,self.stamp(enter_id=0,fresh_start=True))
        raise self._gateway_idle

    def enter(self,guild,difficulty,oid):
        if type(oid) is not str or not oid:self._fail("enter_identity_unknown")
        generation=getattr(self.client,"session_generation",None)
        from .protocol import IdleAfterGateway
        idle,self._idle=self._idle,None
        self._fresh_map=None
        self._screen_permit=None
        owned=(idle is not None and idle[0] is generation and idle[1]==self.client.request_sequence
               and callable(getattr(self.client,'enter_for_batch',None)))
        paused=getattr(self.stopped,'paused_seconds',0)
        started=monotonic()
        self.entry_started=True
        if owned:
            value=self._call(lambda: self.client.enter_for_batch(guild,difficulty,stopped=self._gateway_stopped))
        else:
            value=self._call(self.client.enter,guild,difficulty)
        if type(value) is IdleAfterGateway:
            if not owned:self._fail('restart_state_changed')
            self._gateway_empty(value,generation,oid)
        # ENTER proves creation; read its actual active identity before settling.
        # Configuration is only the expectation, never observed guild/difficulty.
        top=self._call(self.client.top)
        if (type(value) is not dict or type(value.get('enter_id')) is not int
                or value['enter_id']<=0 or type(top) is not dict
                or any(type(top.get(k)) is not int for k in ('enter_id','guild_id','difficulty'))
                or top['enter_id']!=value['enter_id']
                or top['guild_id']!=guild or top['difficulty']!=difficulty):
            self._fail('enter_identity_unknown')
        if type(oid) is not str or not oid:self._fail('enter_identity_unknown')
        created=self.stamp(enter_id=top['enter_id'],guild_id=top['guild_id'],
            difficulty=top['difficulty'],operation_id=oid,source='protocol')
        self.creations[top['enter_id']]=dict(created)
        if hasattr(self.client,'session_generation'):
            if generation is None or generation is not self.client.session_generation:self._fail('opening_creation_unknown')
            try:nodes=tuple(Node.parse(n) for n in value['map_list']);canonical_map([n.payload() for n in nodes])
            except (KeyError,TypeError,ValueError):self._fail('opening_ack_unknown')
            self._creation_acks[top['enter_id']]=_CreationAck(self.client,generation,self.binding.account_id,
                top['enter_id'],top['guild_id'],top['difficulty'],oid,nodes,self.creations[top['enter_id']])
            if (owned and self.client.request_sequence==idle[1]+2
                    and callable(getattr(self.client,'retire_and_readback',None))):
                self._fresh_map=_FreshMap(self._creation_acks[top['enter_id']],self.client.request_sequence,
                    paused,started,_score_enhancements(idle[2],top))
        self._score_retired=False
        return created

    def consume_gateway_idle(self,lost,oid):
        self._protocol()
        if (lost is not self._gateway_idle or lost.port is not self or lost.operation_id!=oid
                or not self._idle or self._idle[0] is not self.client.session_generation
                or self._idle[1]!=self.client.request_sequence or lost.top['frame']!=self.sequence):
            self._fail('restart_state_changed')
        self._gateway_idle=None
        return lost.top

    def _fresh_identity(self,batch,window):
        self._protocol()
        ack=window.ack
        if (self._fresh_map is not window or self._require_ack(ack.enter_id) is not ack
                or batch.port is not self or batch.binding!=self.binding
                or self.client.request_sequence!=window.sequence
                or not self.sequence==batch.last_frame==ack.creation['frame']
                or ack.enter_id in self.openings or ack.enter_id in self._observed_openings):
            self._fail('opening_creation_unknown')
        last=batch.journal.last_event()
        if (not last or last.get('state')!='settled' or last.get('operation')!='enter'
                or last.get('operation_id')!=ack.operation_id or last.get('binding')!=self.binding.payload()
                or last.get('result')!=ack.creation):
            self._fail('opening_creation_unknown')

    def preview_new(self,batch,opening):
        """Only the immediately preceding idle → ENTER → matching TOP is eligible."""
        window=self._fresh_map
        if window is None:return None
        self._fresh_identity(batch,window)
        if opening!=window.ack.creation:self._fail('opening_creation_unknown')
        try:validate_opening_graph(window.ack.enter_id,window.ack.nodes,window.ack.difficulty)
        except (ValueError,TypeError,KeyError):self._fail('map_invalid')
        return window

    def check_fast_retire(self,batch,window):
        # Called inside the deferred transaction immediately before journaling.
        # An intervening pause or slow response needs a real cursor read again.
        self._fresh_identity(batch,window)
        if (getattr(self.stopped,'paused_seconds',0)!=window.paused
                or monotonic()-window.started>5):
            ack=window.ack
            receipt=self.read_opening(ack.enter_id)
            batch.observation(receipt,enter_id=ack.enter_id,guild_id=ack.guild_id,
                              difficulty=ack.difficulty,current_block_id=0)
            if (batch.score and batch.score.opening is not None
                    and self.score_enhancements(ack.enter_id)!=window.enhancements):
                self._fail('opening_changed')
        self._screen_permit=window,self.client.request_sequence,self.sequence

    def retire_screened(self,window,enter_id,oid,*,recover=False):
        """Settle once from RETIRE's own authenticated TOP, never a cached TOP."""
        permit,self._screen_permit=self._screen_permit,None
        if (not permit or permit[0] is not window or permit[1:]!=(self.client.request_sequence,self.sequence)
                or window.ack.enter_id!=enter_id or self._require_ack(enter_id) is not window.ack
                or type(oid) is not str or not oid or self._score_retired or self._score_retire is not None):
            self._fail('opening_creation_unknown')
        self._fresh_map=None
        if recover and callable(getattr(self.client,'retire_for_screening',None)):
            from .protocol import ActiveAfterGateway,IdleAfterGateway
            top=self._call(lambda:self.client.retire_for_screening(enter_id,stopped=self._gateway_stopped))
            if type(top) is IdleAfterGateway:
                self._forget_opening(enter_id)
                self._gateway_empty(top,window.ack.generation,oid)
            if type(top) is ActiveAfterGateway:
                self._verify_gateway_opening(top,window,oid)
        else:
            top=self._call(self.client.retire_and_readback,enter_id)
        if (window.ack.generation is not self.client.session_generation or type(top) is not dict
                or top.get('enter_id') not in (None,0)):
            self._fail('retire_result_unknown')
        self._remember_idle(top)
        self._forget_opening(enter_id)
        return self.stamp(enter_id=enter_id,operation_id=oid,idle_verified=True)

    def _verify_gateway_opening(self,proof,window,oid):
        ack=window.ack
        identity=dict(enter_id=ack.enter_id,guild_id=ack.guild_id,difficulty=ack.difficulty)
        resume=proof.resumed
        status=resume.get('status')
        if (self.client.session_generation is None or self.client.session_generation is ack.generation
                or any(type(row.get(k)) is not int or row[k]!=v for k,v in identity.items()
                       for row in (proof.before,proof.after))
                or any(k in resume and (type(resume[k]) is not int or resume[k]!=v) for k,v in identity.items())
                or window.enhancements is None or _score_enhancements(proof.before,proof.after)!=window.enhancements
                or type(status) is not dict or type(status.get('type')) is not int or status['type']!=1
                or resume.get('unit_list')!=[] or resume.get('deck_list')!=[]):
            self._fail('gateway_active_run')
        try:
            snapshot=OpeningSnapshot.read_created(ack.account_id,ack.enter_id,proof.after,resume,
                enter_ack=dict(enter_id=ack.enter_id,map_list=[n.payload() for n in ack.nodes]))
        except ValueError:self._fail('gateway_active_run')
        if snapshot.protocol_current_block_id!=snapshot.initial_start_block_id:self._fail('gateway_active_run')
        self._forget_opening(ack.enter_id)
        top=self.stamp(**identity,fresh_start=False,map_sha256=snapshot.fingerprint)
        self._gateway_opening=GatewayOpening(self,window,oid,top,proof.started)
        raise self._gateway_opening

    def check_gateway_opening(self,lost,window,oid):
        self._protocol()
        if self._gateway_stopped():self._fail('stopped')
        if (lost is not self._gateway_opening or lost.window is not window or lost.oid!=oid
                or lost.generation is not self.client.session_generation or lost.sequence!=self.client.request_sequence
                or lost.top['frame']!=self.sequence or getattr(self.stopped,'paused_seconds',0)!=lost.paused
                or monotonic()-lost.started>5):
            self._fail('restart_state_changed')

    def retire_rechecked(self,lost,oid):
        self.check_gateway_opening(lost,lost.window,lost.oid)
        self._gateway_opening=None
        if not oid or oid==lost.oid:self._fail('restart_records_invalid')
        enter=lost.window.ack.enter_id
        top=self._call(self.client.retire_and_readback,enter)
        if lost.generation is not self.client.session_generation or top.get('enter_id') not in (None,0):
            self._fail('retire_result_unknown')
        self._remember_idle(top)
        return self.stamp(enter_id=enter,operation_id=oid,previous_operation_id=lost.oid,idle_verified=True)

    def remember_interrupted_launch(self,journal,top,settings):
        self._protocol()
        generation=getattr(self.client,'session_generation',None)
        if generation is not None and self.game.server.server_id=='cn-bilibili':
            launch=interrupted_launch(journal,self.binding,top,settings)
            if launch is not None:self._prior_launch=(launch,generation,journal)

    def observe_existing_opening(self,guild,difficulty,oid,*,policy=None):
        """Read a real untouched opening; no ENTER receipt or mid-run state is invented."""
        if type(oid) is not str or not oid:self._fail('opening_identity_required')
        generation=getattr(self.client,'session_generation',None)
        before=self._call(self.client.top)
        if type(before) is not dict:self._fail('top_unknown')
        launch=self._checked_launch(before)
        self._prior_launch=None
        enter=before.get('enter_id')
        if enter is None or type(enter) is int and enter==0:return None
        if type(enter) is not int or enter<=0:self._fail('top_unknown')
        keys=('enter_id','guild_id','difficulty')
        if any(type(before.get(k)) is not int for k in keys):self._fail('opening_identity_unknown')
        if before['guild_id']!=guild or before['difficulty']!=difficulty:return None
        resumed=self._call(self.client.resume,enter)
        after=self._call(self.client.top)
        if (type(after) is not dict or any(type(after.get(k)) is not int or after[k]!=before[k] for k in keys)
                or hasattr(self.client,'session_generation') and generation is not self.client.session_generation):
            self._fail('opening_changed')
        if type(resumed) is not dict:self._fail('opening_identity_unknown')
        try:
            if launch is not None:
                snapshot=OpeningSnapshot.read_interrupted(self.binding.account_id,launch,after,resumed)
            else:
                block=resumed.get('block_id')
                if type(block) is int and block>0:return None
                snapshot=OpeningSnapshot.read(self.binding.account_id,enter,after,resumed)
        except ValueError as error:
            if launch is not None and str(error)=='mid_run_not_supported':return None
            self._fail(str(error))
        if policy is not None:
            from .routes import select_route
            if select_route(enter,snapshot.nodes,difficulty,policy,source='protocol') is None:return None
        self._score_nodes=snapshot,_score_enhancements(before,after)
        receipt=self.stamp(**dict(snapshot.payload(),operation_id=oid,source='protocol',opening_origin='observed_existing'))
        if launch is not None:receipt.update(launch.fields())
        source_record=dict(receipt)
        self.openings[enter]=snapshot;self.creations[enter]=source_record
        self._opening_receipts[enter]=receipt
        self._observed_openings[enter]=_ObservedOpening(self.client,generation,self.binding.account_id,snapshot,oid,source_record,launch)
        return receipt

    def _require_ack(self,enter_id):
        self._checkpoint()
        if self.client.phase=='protocol':self._protocol()
        elif self.client.phase=='game':self._game_phase()
        else:self._fail('opening_creation_unknown')
        ack=self._creation_acks.get(enter_id)
        public=self.creations.get(enter_id)
        if (type(ack) is not _CreationAck or ack.client is not self.client
                or ack.generation is None or ack.generation is not getattr(self.client,'session_generation',None)
                or ack.account_id!=self.binding.account_id or public is not ack.creation
                or any(public.get(k)!=v for k,v in dict(enter_id=ack.enter_id,guild_id=ack.guild_id,
                    difficulty=ack.difficulty,operation_id=ack.operation_id).items())):
            self._fail('opening_creation_unknown')
        return ack

    def require_created_opening(self,snapshot,*,batch=None):
        """An equal/constructed snapshot or public receipt cannot mint this source."""
        self._checkpoint()
        if (type(snapshot) is not OpeningSnapshot or self.openings.get(snapshot.enter_id) is not snapshot
                or self._created_snapshots.get(snapshot.enter_id) is not snapshot and self._observed_openings.get(snapshot.enter_id) is None):
            self._fail('opening_creation_unknown')
        observed=self._observed_openings.get(snapshot.enter_id)
        if observed is not None:
            if self.client.phase=='protocol':self._protocol()
            elif self.client.phase=='game':self._game_phase()
            else:self._fail('opening_creation_unknown')
            if (type(observed) is not _ObservedOpening or observed.client is not self.client
                    or observed.generation is not getattr(self.client,'session_generation',None)
                    or observed.account_id!=self.binding.account_id or observed.snapshot is not snapshot
                    or self.creations.get(snapshot.enter_id) is not observed.source_record
                    or any(observed.source_record.get(k)!=v for k,v in dict(source='protocol',opening_origin='observed_existing',
                        operation_id=observed.operation_id,enter_id=snapshot.enter_id,guild_id=snapshot.guild_id,
                        difficulty=snapshot.difficulty,binding=self.binding.payload()).items())):
                self._fail('opening_creation_unknown')
            launch=observed.launch
            if launch is None:
                if snapshot.protocol_current_block_id not in (None,0):self._fail('opening_creation_unknown')
            elif (type(launch) is not InterruptedLaunch or not launch.matches(observed.source_record)
                    or snapshot.protocol_current_block_id!=snapshot.initial_start_block_id
                    or any(observed.source_record.get(k)!=v for k,v in launch.fields().items())):
                self._fail('opening_creation_unknown')
            if batch is not None:
                if (batch.port is not self or batch.binding!=self.binding
                        or not batch.journal.any_event(
                            lambda event: event.get('state')=='settled' and event.get('operation')=='existing_opening'
                            and event.get('operation_id')==observed.operation_id and event.get('binding')==self.binding.payload()
                            and type(event.get('result')) is dict and event['result'].get('enter_id')==snapshot.enter_id
                            and event['result'].get('source')=='protocol' and event['result'].get('opening_origin')=='observed_existing'
                            and (launch is None or event['result']==observed.source_record))):
                    self._fail('opening_creation_unknown')
            return snapshot
        ack=self._require_ack(snapshot.enter_id)
        if batch is not None:
            try:attempted=batch.journal.any_event(
                lambda event: event.get('state')=='settled' and event.get('operation')=='enter'
                and event.get('operation_id')==ack.operation_id and event.get('binding')==self.binding.payload()
                and type(event.get('result')) is dict and event['result'].get('enter_id')==snapshot.enter_id)
            except Exception:self._fail('opening_creation_unknown')
            if (batch.port is not self or batch.binding!=self.binding
                    or type(ack.creation.get('frame')) is not int or not 0<ack.creation['frame']<=batch.last_frame
                    or not attempted):
                self._fail('opening_creation_unknown')
        return snapshot

    def require_opening_snapshot(self,receipt):
        self._protocol()
        enter=receipt.get('enter_id') if type(receipt) is dict else None
        if self._opening_receipts.get(enter) is not receipt:self._fail('opening_creation_unknown')
        snapshot=self.openings.get(enter)
        if type(snapshot) is not OpeningSnapshot:self._fail('opening_creation_unknown')
        try:
            if (canonical_map(receipt.get('map_list'))!=canonical_map([n.payload() for n in snapshot.nodes])
                    or receipt.get('map_sha256')!=snapshot.fingerprint):raise ValueError()
        except ValueError:self._fail('opening_changed')
        if hasattr(self.client,'session_generation'):self.require_created_opening(snapshot)
        return snapshot

    def read_opening(self,enter_id):
        self._protocol()
        self._fresh_map=None
        ack=self._require_ack(enter_id) if hasattr(self.client,'session_generation') else None
        before=self._call(self.client.top)
        if ack:self._require_ack(enter_id)
        resumed=self._call(self.client.resume,enter_id)
        if ack:self._require_ack(enter_id)
        after=self._call(self.client.top)
        if ack:self._require_ack(enter_id)
        keys=('enter_id','guild_id','difficulty')
        if (type(before) is not dict or type(after) is not dict
                or any(type(before.get(k)) is not int or before[k]!=after.get(k) for k in keys)):
            self._fail('opening_changed')
        try:
            if ack:
                if any(after.get(k)!=v for k,v in dict(enter_id=ack.enter_id,guild_id=ack.guild_id,difficulty=ack.difficulty).items()):
                    raise ValueError('opening_changed')
                snapshot=OpeningSnapshot.read_created(self.binding.account_id,enter_id,after,resumed,
                    enter_ack=dict(enter_id=ack.enter_id,map_list=[n.payload() for n in ack.nodes]))
            else:snapshot=OpeningSnapshot.read(self.binding.account_id,enter_id,after,resumed)
        except ValueError as error:self._fail(str(error))
        self.openings[enter_id]=snapshot
        if ack:self._created_snapshots[enter_id]=snapshot
        self._score_nodes=snapshot,_score_enhancements(before,after)
        receipt=self.stamp(**snapshot.payload());self._opening_receipts[enter_id]=receipt
        return receipt

    def score_enhancements(self,enter_id):
        if self._fresh_map and self._fresh_map.ack.enter_id==enter_id:
            return self._fresh_map.enhancements
        if self._score_nodes and self.openings.get(enter_id) is self._score_nodes[0]:
            return self._score_nodes[1]
        return None

    def retire(self,enter_id,oid):
        if self._score_retired:self._fail('score_retire_unverified')
        if self._score_retire is not None:
            permit,self._score_retire=self._score_retire,None
            self._check_score_permit(permit,enter_id)
            if type(oid) is not str or not oid:self._fail('score_retire_unverified')
            self._score_retired=True
            self._game_enter_id=None
        if self._call(self.client.retire,enter_id) is not True:self._fail('retire_result_unknown')
        self._forget_opening(enter_id)
        return self.stamp(enter_id=enter_id,operation_id=oid)

    def _forget_opening(self,enter_id):
        self._fresh_map=None
        self.openings.pop(enter_id,None)
        self.creations.pop(enter_id,None)
        self._creation_acks.pop(enter_id,None);self._opening_receipts.pop(enter_id,None);self._created_snapshots.pop(enter_id,None);self._observed_openings.pop(enter_id,None)

    def _game(self,value,**expected):
        self._game_phase()
        if (type(value) is not dict or value.get('verified') is not True or value.get('binding')!=self.binding.payload()
                or type(value.get('frame')) is not int or value['frame']<=self.game_frame
                or any(value.get(k)!=v for k,v in expected.items())):
            self._fail('game_handoff_unknown')
        self.game_frame=value['frame']
        # The adapter uses this port's stamp for native subtransactions too.
        # Never restamp behind a frame already consumed by Batch.
        self.sequence=max(self.sequence,self.game_frame)
        fields={k:v for k,v in value.items() if k not in ('verified','binding','frame')}
        return self.stamp(**fields,game_frame=self.game_frame)

    def _invoke_game(self,method,*args,**kwargs):
        self._game_phase()
        try:value=method(*args,**kwargs)
        except asyncio.CancelledError:self._fail('stopped')
        except Exception:
            self.close();raise
        self._game_phase()
        return value

    def _invitation(self,value,snapshot,local_frame,created_frame):
        # This is a receipt chain, not an invented screenshot freshness token.
        # The concrete adapter owns fresh Maa captures and the initial inputs.
        if (type(value) is not dict or value.get('source')!='maa'
                or type(value.get('enter_id')) is not int or value['enter_id']!=snapshot.enter_id):
            self._fail('handoff_invitation_unknown')
        previous=created_frame
        for key,nodes in (('empty',('LabyOpeningEmptyObserved',)),
                         ('joined',()),
                         ('closed',('LabyMapObserved',))):
            step=value.get(key)
            if (type(step) is not dict or step.get('verified') is not True
                    or step.get('binding')!=self.binding.payload()
                    or step.get('source')!='maa' or type(step.get('enter_id')) is not int
                    or step['enter_id']!=snapshot.enter_id
                    or type(step.get('frame')) is not int or not previous<step['frame']<local_frame):
                self._fail('handoff_invitation_unknown')
            native=step.get('native')
            if (type(native) is not dict or native.get('native_ok') is not True
                    or native.get('tasker_inited') is not True
                    or type(native.get('task_id')) is not int or native['task_id']<=0
                    or type(native.get('nodes')) is not list or len(native['nodes'])!=1
                    or type(native['nodes'][0]) is not dict
                    or not (native['nodes'][0].get('name') in nodes or (key=='joined'
                        and type(native['nodes'][0].get('name')) is str
                        and re.fullmatch(r'LabyCharacters[0-9a-f]{32}Read',native['nodes'][0].get('name',''))))
                    or native['nodes'][0].get('completed') is not True):
                self._fail('handoff_invitation_unknown')
            previous=step['frame']
        try:layout,characters=joined_portrait_readback(value['joined']['native'])
        except BatchStopped:self._fail('handoff_invitation_unknown')
        if layout!='joined3' or len(characters)!=3:self._fail('handoff_invitation_unknown')
        # Actual joined-page identities remain independent of configured choices.
        return [dict(character_id=item.character_id,raw_name=item.raw_text,
                     name_score=item.score if item.alias_source!='full-pack-portrait' else None,
                     identity_source=item.alias_source,identity_score=item.score) for item in characters]

    def handoff(self,route,batch):
        self._protocol()
        snapshot=self.openings.get(route.enter_id)
        if snapshot is None or canonical_map([n.payload() for n in snapshot.nodes])!=canonical_map([n.payload() for n in route.full_map]):
            self._fail('opening_changed')
        if hasattr(self.client,'session_generation'):self.require_created_opening(snapshot,batch=batch)
        elif snapshot.protocol_current_block_id not in (None,0):self._fail('opening_creation_unknown')
        created=self.creations.get(route.enter_id)
        if (type(created) is not dict or created.get('verified') is not True
                or type(created.get('frame')) is not int or not 0<created['frame']<=batch.last_frame
                or created.get('source')!='protocol'
                or created.get('binding')!=self.binding.payload()
                or created.get('enter_id')!=snapshot.enter_id
                or created.get('guild_id')!=snapshot.guild_id
                or created.get('difficulty')!=snapshot.difficulty
                or type(created.get('operation_id')) is not str or not created['operation_id']
                or batch.binding!=self.binding or batch.port is not self):
            self._fail('opening_creation_unknown')
        # Invalidate the protocol SID before the actual game-session restoration.
        if self._run(self.client.suspend_for_game) is not True:self._fail('game_phase_unknown')
        self._game_phase()
        self._resume_after_clear=False
        self._game_enter_id=None
        self._play_started=self._play_finished=False
        raw=self._invoke_game(self.game.restore_opening,snapshot,batch,creation=dict(created))
        basis='observed_opening_invitation_map_start' if created.get('opening_origin')=='observed_existing' else 'created_opening_invitation_map_start'
        start_source='observed_invitation_map_sequence' if created.get('opening_origin')=='observed_existing' else 'created_invitation_map_sequence'
        sequence_start=raw.get('position_basis')==basis if type(raw) is dict else False
        if sequence_start:
            verify=getattr(self.game,'verify_start_handoff',None)
            if (not callable(verify) or verify(snapshot,raw,batch) is not True
                    or raw.get('start_source')!=start_source
                    or raw.get('initial_map_area')!=1):
                self._fail('handoff_start_mismatch')
        if (type(raw) is not dict or type(raw.get('frame')) is not int
                or raw['frame']<batch.last_frame or raw['frame']>self.sequence
                or any(type(raw.get(k)) is not int for k in
                    ('enter_id','game_account_id','game_area','game_current_block_id'))
                or raw.get('protocol_current_block_id') is not None and type(raw.get('protocol_current_block_id')) is not int):
            self._fail('game_handoff_unknown')
        # Legacy synthetic adapters echo a route sentinel; never expose it as a
        # protocol null-to-zero conversion. Actual generation-bound adapters must
        # echo the exact retained RESUME value.
        if (not hasattr(self.client,'session_generation') and snapshot.protocol_current_block_id is None
                and type(raw.get('protocol_current_block_id')) is int and raw['protocol_current_block_id']==0):
            raw=dict(raw,protocol_current_block_id=None)
        result=self._game(raw,
            enter_id=route.enter_id,game_account_id=self.binding.account_id,
            protocol_map_sha256=snapshot.fingerprint,protocol_current_block_id=snapshot.protocol_current_block_id,game_area=1)
        if sequence_start:
            # A new ENTER ACK plus the real initial invitation/map sequence is
            # the upstream's start basis. It is not a visual full-map match.
            local_frame=result.get('initial_map_frame')
            map_native=result.get('initial_map_native')
            if (type(local_frame) is not int or not created['frame']<local_frame<=result['game_frame']
                    or type(map_native) is not dict or map_native.get('native_ok') is not True):
                self._fail('handoff_local_observation_unknown')
            joined=self._invitation(result.get('invitation'),snapshot,local_frame,created['frame'])
            first_column=min(n.column for n in snapshot.nodes if n.area==1)
            starts=[n for n in snapshot.nodes if n.area==1 and n.column==first_column and n.block_type==1]
            if len(starts)!=1:self._fail('handoff_start_mismatch')
            current=starts[0].block_id
            matched=dict(scope=basis,
                current_marker_binding_verified=True,bound_protocol_block_id=current,
                start_source=start_source,ui_map_fingerprint_verified=False,
                next_target_qualified=False,safe_to_navigate=False)
        else:
            local=result.get('local_observation')
            if (type(local) is not dict or type(local.get('frame')) is not int
                    or local['frame']>result['game_frame'] or local.get('area')!=result['game_area']):
                self._fail('handoff_local_observation_unknown')
            joined=self._invitation(result.get('invitation'),snapshot,local['frame'],created['frame'])
            if not current_position_basis(local):self._fail('handoff_current_basis_unknown')
            try:
                matched=match_current_marker_consensus([n.payload() for n in snapshot.nodes],local,stopped=self.stopped)
            except VisibleBindingFailure as error:
                if str(error)=='observed_subgraph_stopped':self._fail('stopped')
                self._fail(str(error))
            current=matched['bound_protocol_block_id']
        first=min(n.column for n in snapshot.nodes if n.area==1)
        bound=next(n for n in snapshot.nodes if n.block_id==current)
        if (type(result.get('game_current_block_id')) is not int
                or result['game_current_block_id']!=current or bound.area!=1 or bound.column!=first
                or not route.nodes or route.nodes[0].block_id!=current
                or snapshot.protocol_current_block_id not in (None,0,current)):
            self._fail('handoff_start_mismatch')
        # Protocol identity and full map remain protocol facts; the game proves
        # account, invitation lifecycle and consensus over the current marker.
        # Neighbor mappings and the next click remain independently unqualified.
        # Only this narrow contract crosses the adapter boundary. Unrecognized
        # game flags, next-target coordinates and neighbor-ID mappings cannot
        # leak into a current-only receipt through an old adapter's extra fields.
        fields=('verified','binding','frame','game_frame','enter_id','game_account_id',
                'account_source','protocol_map_sha256','protocol_current_block_id',
                'game_area','game_current_block_id','invitation','local_observation',
                'local_native','session_native','account_native','initial_map_native',
                'initial_map_area','initial_map_frame','start_source','position_basis')
        result={key:result[key] for key in fields if key in result}
        result.update(source='protocol_maa_handoff',identity_source='protocol',
            guild_id=snapshot.guild_id,difficulty=snapshot.difficulty,
            creation_operation_id=created['operation_id'],scope='fresh_opening_current',
            current_binding=matched,current_marker_binding_verified=True,
            ui_map_fingerprint_verified=False,next_target_qualified=False,joined_characters=joined)
        self._game_enter_id=route.enter_id
        self._handoff_receipt=result
        return result

    def require_handoff_receipt(self,receipt):
        self._game_phase()
        if receipt is not self._handoff_receipt:self._fail('game_handoff_unknown')
        return receipt

    def play(self,route,batch):
        self._game_phase()
        snapshot=self.openings.get(route.enter_id)
        if self._game_enter_id!=route.enter_id or snapshot is None or self._play_started:
            self._fail('game_handoff_unknown')
        self._play_started=True
        raw=self._invoke_game(self.game.play,route,batch)
        if (type(raw) is dict and raw.get('outcome')=='score_retire_requested'
                and ('game_frame' in raw or raw.get('frame')!=self.sequence or type(raw.get('binding')) is not dict
                     or type(raw['binding'].get('account_id')) is not int)):
            self._fail('score_retire_unverified')
        result=self._game(raw,enter_id=route.enter_id,guild_id=snapshot.guild_id,difficulty=snapshot.difficulty)
        self._play_finished=True
        self._resume_after_clear=result.get('clear_verified') is True and result.get('outcome')=='cleared'
        self._resume_after_defeat=result.get('outcome')=='defeated' and result.get('failure_verified') is True
        if result.get('outcome')=='score_retire_requested':
            try:
                self._grant_score_resume(route,batch,snapshot,result)
            except BaseException:
                self.close()
                raise
        elif not self._resume_after_clear and not self._resume_after_defeat:
            # Partial or unknown can be reported to Batch, but can never
            # grant a reconnect or another opening from this invocation.
            self.close()
        return result

    def _grant_score_resume(self,route,batch,snapshot,result):
        # A result payload alone is never a retreat request. It must match
        # the batch's retained decision and this owner's own fresh ENTER.
        validate=getattr(batch,'validate_score_retire',None)
        settings=getattr(batch,'settings',None)
        policy=getattr(settings,'policy',None)
        block=result.get('score_retire_block_id')
        visited=result.get('confirmed_nodes')
        if (getattr(policy,'mode',None)!=SMART_MODE or policy.score_action!='continuous'
                or not policy.target_score or settings.reroll is not True
                or policy.score_max_rerolls<1
                or result.get('score_retire_reason')=='probability_low' and policy.score_screening!='strict'
                or result.get('source')!='maa'
                or result.get('score_retire_reason') not in ('upper_below','probability_low')
                or result.get('clear_verified') is not False or result.get('failure_verified') is not False
                or any(type(result.get(k)) is not int for k in ('enter_id','guild_id','difficulty','current_block_id'))
                or type(block) is not int or block!=result['current_block_id']
                or not any(node.block_id==block and node.block_type!=8 for node in snapshot.nodes)
                or result.get('final_boss_won',False) is not False
                or result.get('terminal_clear_observed',False) is not False
                or 'confirmed_nodes' in result and (type(visited) is not list or not visited
                    or type(visited[-1]) is not int or visited[-1]!=block)
                or self._created_snapshots.get(route.enter_id) is not snapshot
                or route.enter_id in self._observed_openings or self._handoff_receipt is None
                or self._handoff_receipt.get('protocol_map_sha256')!=snapshot.fingerprint
                or result['game_frame']<=batch.last_frame or not callable(validate)):
            self._fail('score_retire_unverified')
        self.require_created_opening(snapshot,batch=batch)
        if validate(route,result) is not True:self._fail('score_retire_unverified')
        self._score_resume=_ScorePermit(self.client,self.game,self.binding,
            self.client.session_generation,snapshot,block,result['frame'])

    def _check_score_permit(self,permit,enter_id):
        if (type(permit) is not _ScorePermit or permit.client is not self.client
                or permit.game is not self.game or permit.binding is not self.binding
                or permit.generation is None or getattr(self.client,'session_generation',None) is not permit.generation
                or type(enter_id) is not int or enter_id!=self._game_enter_id
                or self.openings.get(enter_id) is not permit.snapshot
                or self._created_snapshots.get(enter_id) is not permit.snapshot
                or permit.snapshot.enter_id!=enter_id or permit.frame!=self.sequence):
            self._fail('score_retire_unverified')

    def resume_score_run(self,enter_id,block_id):
        """Consume a single score decision, then qualify the precise active run.

        RESUME normally omits enter_id and difficulty. The surrounding TOPs
        provide those facts in the same fresh authenticated generation.
        """
        self._game_phase()
        permit,self._score_resume=self._score_resume,None
        self._check_score_permit(permit,enter_id)
        self.require_created_opening(permit.snapshot)
        if type(block_id) is not int or block_id!=permit.block_id:
            self._fail('score_retire_unverified')
        if self._run(self.client.resume_protocol) is not True:self._fail('protocol_resume_failed')
        self._protocol()
        generation=getattr(self.client,'session_generation',None)
        if generation is None or generation is permit.generation:self._fail('score_retire_unverified')
        permit=replace(permit,generation=generation)
        snapshot=permit.snapshot
        identity=dict(enter_id=enter_id,guild_id=snapshot.guild_id,difficulty=snapshot.difficulty)

        def checked_top():
            value=self._call(self.client.top)
            self._check_score_permit(permit,enter_id)
            if (type(value) is not dict
                    or any(type(value.get(k)) is not int or value[k]!=v for k,v in identity.items())):
                self._fail('score_retire_unverified')

        checked_top()
        resumed=self._call(self.client.resume,enter_id)
        self._check_score_permit(permit,enter_id)
        if (type(resumed) is not dict or type(resumed.get('block_id')) is not int
                or resumed['block_id']!=block_id or 'guild_id' not in resumed
                or any(type(resumed[k]) is not int or resumed[k]!=v for k,v in identity.items() if k in resumed)):
            self._fail('score_retire_unverified')
        try:
            if canonical_map(resumed.get('map_list'))!=canonical_map([n.payload() for n in snapshot.nodes]):
                self._fail('score_retire_unverified')
        except ValueError:self._fail('score_retire_unverified')
        checked_top()
        self._score_retire=permit
        return True

    def resume_failed_run(self,enter_id):
        self._game_phase()
        if not self._resume_after_defeat or self._game_enter_id!=enter_id:self._fail('protocol_resume_not_allowed')
        self._resume_after_defeat=False
        if self._run(self.client.resume_protocol) is not True:self._fail('protocol_resume_failed')
        self._protocol();self._game_enter_id=None

    def buy_relic(self,quote,oid):
        self._game_phase()
        if self._play_finished or quote.get('enter_id')!=self._game_enter_id:
            self._fail('game_handoff_unknown')
        return self._game(self._invoke_game(self.game.buy_relic,quote,oid),operation_id=oid)

    def close(self):
        if not self.closed:
            self.closed=True
            self._score_nodes=None
            self.openings.clear()
            self.creations.clear()
            self._creation_acks.clear();self._opening_receipts.clear();self._created_snapshots.clear();self._observed_openings.clear()
            self._prior_launch=None
            self._resume_after_clear=False;self._resume_after_defeat=False
            self._score_resume=None;self._score_retire=None
            self._handoff_receipt=None
            self._game_enter_id=None
            try:self.client.close()
            finally:self.runner.close()
