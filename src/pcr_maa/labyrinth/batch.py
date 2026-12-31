"""Bounded fresh-run batches. Maa adapters supply fresh, verified observations.

The journal is shared by both bot acquisition modes. An unresolved operation
stops subsequent invocations; changing guild/configuration does not reset it.
"""
from dataclasses import dataclass,replace
from contextlib import nullcontext
from time import monotonic
from uuid import uuid4
from .routes import select_route,Route
from .records import RunRecord
from .timing import Timings
from .snapshots import OpeningSnapshot
# The exception lives in the shared character layer; re-exported for every
# existing importer of this module.
from ..character.catalog import BatchStopped

def current_position_basis(observation):
    """Minimum independent local evidence, not a graph or target qualification.

    The consensus matcher still validates the complete observation schema and
    searches every feasible mapping. A marker alone cannot qualify this handoff.
    """
    if type(observation) is not dict: return False
    columns,marker=observation.get('columns'),observation.get('current_marker')
    if (type(columns) is not list or len(columns)<2 or type(marker) is not dict
            or type(marker.get('column')) is not int or type(marker.get('node')) is not int):
        return False
    for i,column in enumerate(columns):
        if type(column) is not dict or type(column.get('nodes')) is not list: return False
        for j,node in enumerate(column['nodes']):
            if type(node) is not dict: return False
            if ((i,j)!=(marker['column'],marker['node'])
                    and type(node.get('block_type')) is int and 1<=node['block_type']<=8):
                return True
    return False

@dataclass(frozen=True)
class Binding:
    account_id: int
    device_id: str
    def __post_init__(self):
        if type(self.account_id) is not int or self.account_id <= 0 or not self.device_id:
            raise ValueError('binding_required')
    def payload(self):
        return dict(account_id=self.account_id, device_id=self.device_id)

@dataclass(frozen=True)
class GameRunSession:
    """Ephemeral accepted opening facts; not a click or area-transition permit."""
    run_id: str
    binding: Binding
    route: Route
    guild_id: int
    difficulty: int
    creation_operation_id: str
    protocol_map_sha256: str
    current_block_id: int
    area: int
    accepted_frame: int

class Batch:
    def __init__(self, settings, port, journal, binding, *, stopped=lambda:False, clock=monotonic, progress=lambda v:None,log=lambda text:None,resume=False,keep_old_run=False,require_fresh_start=False,animation_setting_off=False,journal_locked=False):
        self.settings,self.port,self.journal,self.binding=settings,port,journal,binding
        self.stopped,self.clock,self.progress=stopped,clock,progress
        self._journal_locked=journal_locked
        # Owner-supplied live trace. Never business evidence: a failure to
        # deliver one line must not change any result or settlement.
        self.log=log
        self._trace_progress=''
        self._last_log=''
        self.last_frame=-1
        self.timings=getattr(port,'timings',None) or Timings()
        self.run_id=uuid4().hex
        self.completed={g.guild_id:0 for g in settings.goals}
        self._game_session=None;self._game_session_owner=None
        self._first_acquire_done=False;self.resume=resume;self.failed={g.guild_id:0 for g in settings.goals}
        self.keep_old_run=keep_old_run
        self.require_fresh_start=require_fresh_start
        # Settled fact: the client was confirmed to have the join
        # animation switched off (local pref/root or in-run UI).
        self.animation_setting_off=animation_setting_off
        self._startup_acquire=True
        from .run_statistics import RunStatistics
        self.statistics=RunStatistics()
        self.score=None
        if getattr(getattr(settings, 'policy', None), 'mode', None)=='smart_score':
            from .score_run import ScoreRun
            self.score=ScoreRun(self)
            self.require_fresh_start=True

    def validate_score_retire(self,route,result):
        return self.score is not None and self.score.validate(route,result)

    def _ready(self,record):
        extra={'score_budget':self.score.budget.snapshot()} if self.score else {}
        record.checkpoint(self.settings.payload(),'ready',self.completed,self.failed,**extra)

    def invalidate_game_session(self):
        self._game_session=None;self._game_session_owner=None

    def _game_owner(self):
        game=getattr(self.port,'game',None)
        return self.port,game,getattr(game,'tasker',None),getattr(game,'stamp',None)

    def require_game_session(self,session,route):
        """Accept only this Batch's retained handle, never a caller-built copy.

        The initial position remains area1 until a separate, qualified movement
        or transition implementation reads back and commits a new position.
        Native recognition IDs cannot advance this handle or prove freshness.
        """
        self.checkpoint()
        owner=self._game_owner();previous=self._game_session_owner
        if (type(session) is not GameRunSession or session is not self._game_session
                or previous is None or any(a is not b for a,b in zip(owner[:3],previous[:3]))
                or owner[3]!=previous[3] or session.run_id!=self.run_id
                or session.binding!=self.binding or session.route!=route
                or session.accepted_frame>self.last_frame):
            raise BatchStopped('game_session_unknown')
        return session

    def game_session(self,route):
        return self.require_game_session(self._game_session,route)

    def checkpoint(self):
        try:
            pause=getattr(self.stopped,'checkpoint',None)
            if callable(pause):pause()
            stopped=self.stopped()
        except BaseException:
            self.invalidate_game_session();raise
        if stopped:
            self.invalidate_game_session();raise BatchStopped('stopped')

    def emit_log(self, text):
        # Identical consecutive lines add nothing and hide the step that moved.
        if not text or text==self._last_log:return
        self._last_log=text
        try:
            self.log(text)
        except Exception:
            pass

    def _begin_statistics(self, route, guild_id):
        # Legacy route estimates remain informational. Smart decisions have a separate audit.
        from .route_planning import compare_routes, summarize_route
        policy=self.settings.policy
        summary=None
        try:
            summary=summarize_route(route,self.settings.difficulty)
            if policy.mode in ('stable','fast','score'):
                label={'stable':'稳定通关','fast':'快速通关','score':'冲分'}[policy.mode]
                message=(f"{label}路线 · 预计移动 {summary['moves']} 格，普通战 {summary['normal_battles']} 场，"
                         f"EX {summary['ex_battles']} 场，商店 {summary['shops']} 家。")
                if policy.mode=='score':
                    estimate=summary['estimated_score']
                    message+=f"假定通关约 {estimate:,} 分（含预计奖励，不含商店和随机事件）。"
                    if policy.target_score:
                        gap=max(0,policy.target_score-estimate)
                        message+=f"距目标还差约 {gap:,} 分。" if gap else "预计已达目标，仍以结算为准。"
                self.emit_log(message)
        except Exception:
            self.emit_log('本局无法估分，继续按已选路线运行。')
        if summary is not None:
            try:
                projections=compare_routes(route.full_map,self.settings.difficulty,policy)
                summary['route_estimates']={mode:row['estimated_score'] for mode,row in projections.items()}
            except Exception:
                # Optional comparisons use stricter map checks than legacy routes.
                # Preserve the selected route, its estimate and the game result.
                pass
        self.statistics.begin(self.journal.directory,self.binding.account_id,guild_id,
                              self.settings.difficulty,route,policy,summary=summary,
                              goal=self.score.goal.row if self.score else None)
        if self.score is not None and self.score.report is not None:
            self.statistics.forecast(route,self.score.report)

    def _trace_detail(self, value, expected):
        """Whitelisted scalars only: no credentials, exception text or URLs."""
        parts=[]
        page=expected.get('page') or value.get('page')
        if type(page) is str and 0<len(page)<=32:parts.append('页面 '+page)
        for key in ('role_id','enter_id','guild_id','difficulty','area','item_id','price','count','currency','outcome','attempt',
                    'current_block_id','game_current_block_id','game_area','fresh_start'):
            item=value.get(key,expected.get(key))
            if type(item) is int or type(item) is str and 0<len(item)<=32:parts.append(f'{key}={item}')
        return parts

    def observation(self, value, *, _trace=True, **expected):
        self.checkpoint()
        if (type(value) is not dict or value.get('verified') is not True
                or value.get('binding') != self.binding.payload()
                or type(value.get('frame')) is not int or value['frame'] <= self.last_frame
                or any(value.get(k)!=v for k,v in expected.items())):
            self.invalidate_game_session()
            raise BatchStopped('observation_unknown')
        self.last_frame=value['frame']
        if self.score:self.score.goal.observe(value)
        self.statistics.observation(value)
        if _trace:
            detail=self._trace_detail(value,expected)
            progress='/'.join(f'{k}:{v}' for k,v in sorted(self.completed.items()))
            # One line per confirmed page; the goal counter only when it moves.
            if progress and progress!=self._trace_progress:
                self._trace_progress=progress;detail.append('进度 '+progress)
            self.emit_log('确认 '+' '.join(detail) if detail else '确认 ok')
        return value

    def transaction(self, operation, expected, send,*,operation_id=None,before_intent=None):
        # Ledger failures and cancellation revoke the accepted game session too.
        from ..native import NativeInputNotSent
        try:
            with self.stopped.defer() if hasattr(self.stopped,'defer') else nullcontext():
                self.checkpoint()
                last=self.journal.last_event()
                if last and last['state']=='in_flight':
                    self.invalidate_game_session();raise BatchStopped('blocked_in_flight')
                # A pause may have occurred while entering defer(). Revalidate the
                # exact plan here, before recording any new team or battle intent.
                guard = getattr(self, '_battle_guard', None)
                if guard is not None:
                    guard(operation, expected)
                if before_intent is not None:
                    before_intent()
                    # defer() shields an already sent transaction. A pause may
                    # have required three reads, but no RETIRE has been sent yet.
                    event=getattr(self.stopped,'event',None)
                    if self.stopped() or (event is not None and event.is_set()):
                        raise BatchStopped('stopped')
                operation_id=operation_id or uuid4().hex
                intent=dict(state='in_flight',operation=operation,operation_id=operation_id,
                            binding=self.binding.payload(),**expected)
                self.journal.append(intent)
                self.emit_log(f'操作 {operation} 已发出，等待确认')
                # An unresolved or partly written intent is never retried.
                try:result=send(operation_id)
                except NativeInputNotSent as error:
                    # Positive native completion evidence only; never reconcile old unknowns.
                    self.journal.append(dict(intent,state='settled',result=dict(
                        operation_id=operation_id,binding=self.binding.payload(),
                        input_execution='not_sent',input_action_verified=False,
                        business_result_verified=False,native=error.receipt)))
                    raise BatchStopped('native_input_not_sent') from error
                # The confirm line is merged into this one: three lines per
                # operation would double the panel without adding state.
                self.observation(result,_trace=False,operation_id=operation_id,**expected)
                self.journal.append(dict(intent,state='settled',result=result))
                self.statistics.transaction(operation,expected,result)
                detail=self._trace_detail(result,dict(operation_id=operation_id,**expected))
                progress='/'.join(f'{k}:{v}' for k,v in sorted(self.completed.items()))
                if progress and progress!=self._trace_progress:
                    self._trace_progress=progress;detail.append('进度 '+progress)
                self.emit_log(f'操作 {operation} 已确认'+(' · '+' '.join(detail) if detail else ''))
                return result
        except BaseException as error:
            if not (isinstance(error,BatchStopped) and error.args==('native_input_not_sent',)
                    and isinstance(error.__cause__,NativeInputNotSent)):
                self.invalidate_game_session()
            raise

    def route_for(self, opening, guild_id, enter_id,*,consume=True,forecast=None):
        if consume:self.observation(opening,enter_id=enter_id,guild_id=guild_id,difficulty=self.settings.difficulty,current_block_id=0)
        if opening.get('complete') is not True: raise BatchStopped('incomplete_map')
        try:
            retained=getattr(self.port,'require_opening_snapshot',None)
            if callable(retained):snapshot=retained(opening)
            else:
                snapshot=OpeningSnapshot.read(self.binding.account_id,enter_id,
                    {k:opening[k] for k in ('enter_id','guild_id','difficulty')},
                    dict(guild_id=opening['guild_id'],block_id=opening.get('protocol_current_block_id',opening['current_block_id']),map_list=opening['map_list']))
            if ('protocol_current_block_id' in opening and
                    (type(opening['protocol_current_block_id']) is not type(snapshot.protocol_current_block_id)
                     or opening['protocol_current_block_id']!=snapshot.protocol_current_block_id)):
                raise ValueError('opening_position_mismatch')
            if opening.get('map_sha256')!=snapshot.fingerprint:raise ValueError('opening_fingerprint_mismatch')
            if (forecast is not None and self.score and forecast.enter_id==enter_id
                    and forecast.full_map==snapshot.nodes
                    and self.port.score_enhancements(enter_id)==self.score.enhancements):
                # Reuse only the score calculation, after the authoritative
                # RESUME and two same-run TOP observations have agreed.
                return forecast
            return self._plan_opening(enter_id,guild_id,snapshot.nodes)
        except (KeyError,TypeError,ValueError): raise BatchStopped('map_invalid') from None

    def _plan_opening(self,enter_id,guild_id,nodes,*,hard_only=False):
        diagnostics={}
        policy=self.settings.policy
        if hard_only and self.score:policy=replace(policy,mode='score')
        options=self.score.options(guild_id,enter_id) if self.score and not hard_only else {}
        with self.timings.measure('strategy'):
            route=select_route(enter_id,nodes,self.settings.difficulty,policy,
                               source='protocol',diagnostics=diagnostics,**options)
        if self.score is not None:self._score_diagnostics=diagnostics
        if diagnostics.get('reason')=='ex_minimum':
            self.emit_log(f"本图符合条件的路线最多有 {diagnostics['max_reachable_ex']} 场 EX，"
                          f"低于所选的 {policy.min_ex_battles} 场。")
        elif diagnostics.get('reason')=='boss_or_choice':
            self.emit_log('本图没有同时满足首领和第三格偏好的通关路线。')
        return route

    def _preview_new(self,guild_id,opening):
        """Only discard a map here. A map sent to Maa still needs the full readback."""
        preview=getattr(self.port,'preview_new',None)
        if not callable(preview):return None
        window=preview(self,opening)
        if window is None:return None
        try:
            enter_id=opening['enter_id']
            route=self._plan_opening(enter_id,guild_id,window.ack.nodes,hard_only=True)
            if route is None:return window,None
            if self.score and window.enhancements is not None:
                # The same account and session showed identical enhancements on
                # the preceding idle TOP and the TOP bound to this ENTER.
                from .score_run import score_reason,OPENING_REJECTIONS
                route=self._plan_opening(enter_id,guild_id,window.ack.nodes)
                if route is not None and score_reason(self.settings.policy,
                        self._score_diagnostics['smart_score']) in OPENING_REJECTIONS:
                    return window,route
                if route is not None:return None,route
        except (KeyError,TypeError,ValueError):raise BatchStopped('map_invalid') from None
        return None

    def retire_opening(self,enter_id,window,*,operation_id=None):
        if window is None:
            self.transaction('retire',dict(enter_id=enter_id),
                lambda oid:self.port.retire(enter_id,oid),operation_id=operation_id)
            self.observation(self.port.top(),enter_id=0,**({'fresh_start':True} if self.score else {}))
        else:
            from .acquisition import GatewayIdle
            recover=self._low_opening(window,operation_id)
            try:
                self.transaction('retire',dict(enter_id=enter_id),
                    lambda oid:self.port.retire_screened(window,enter_id,oid,recover=recover),
                    operation_id=operation_id,before_intent=lambda:self.port.check_fast_retire(self,window))
            except GatewayIdle as lost:
                if not recover:raise BatchStopped('restart_state_changed') from None
                self._recover_screened(lost,window,operation_id)

    def _low_opening(self,window,oid):
        from .score_run import score_reason
        score=self.score
        ack=window.ack
        return (score is not None and not score.adopted and score.budget.automatic
                and score.budget.pending==(ack.guild_id,oid,ack.enter_id,'smart_low')
                and score.opening is not None and score.opening.enter_id==ack.enter_id
                and score.opening.full_map==ack.nodes and score.enhancements==window.enhancements
                and window.enhancements is not None and score_reason(score.policy,score.report)=='smart_low')

    def _recover_screened(self,lost,window,oid):
        from .restart import _archive
        self.checkpoint()
        ack=window.ack
        pending=self.journal.last_event()
        if pending!=dict(state='in_flight',operation='retire',operation_id=oid,
                         binding=self.binding.payload(),enter_id=ack.enter_id):
            raise BatchStopped('restart_records_invalid')
        top=self.observation(self.port.consume_gateway_idle(lost,oid),enter_id=0,fresh_start=True)
        _archive(self.journal,pending,top,session_reestablished=True)
        self.emit_log('重新登录后已核实票数恢复且两次确认空局。原请求保留为未知，继续筛图。')

    def _archive_gateway(self,lost,oid,guild_id):
        from .restart import _archive
        expected=dict(state='in_flight',operation='enter',operation_id=oid,binding=self.binding.payload(),
                      guild_id=guild_id,difficulty=self.settings.difficulty)
        pending=self.journal.last_event()
        if pending!=expected:raise BatchStopped('restart_records_invalid')
        top=self.observation(self.port.consume_gateway_idle(lost,oid),enter_id=0,fresh_start=True)
        _archive(self.journal,pending,top,session_reestablished=True)
        self.emit_log('重新登录后连续两次确认空局，已保留原开图请求结果未知的记录。')

    def _screening_summary(self,started,baseline,retired):
        """Aggregated diagnostics only, outside transaction and settlement logic."""
        try:
            elapsed=max(0.001,self.clock()-started)
            current=self.timings.payload()
            def delta(kind,field):
                return (current.get(kind) or {}).get(field,0)-(baseline.get(kind) or {}).get(field,0)
            requests=delta('protocol_request','count')
            network=delta('protocol_request','total_ms')/retired
            strategy=delta('strategy','total_ms')/retired
            self.emit_log(f'筛图统计 · 已退 {retired} 张，每分钟约 {retired*60/elapsed:.1f} 张，'
                          f'平均每张 {elapsed*1000/retired:.0f} 毫秒，'
                          f'其中协议 {network:.0f} 毫秒（{requests/retired:.1f} 次），选路 {strategy:.0f} 毫秒。')
        except Exception:
            pass

    def acquire(self,guild_id):
        self.invalidate_game_session()
        starting=self._startup_acquire;self._startup_acquire=False
        first=not self._first_acquire_done;self._first_acquire_done=True
        if self.score:self.score.start_acquisition()
        top=self.observation(self.port.top());reused=None
        if starting and self.require_fresh_start and top.get('fresh_start') is not True:
            raise BatchStopped('restart_state_changed')
        if top.get('fresh_start') is not True:
            enter=top.get('enter_id')
            if type(enter) is not int or enter<=0:raise BatchStopped('top_unknown')
            observe=getattr(self.port,'observe_existing_opening',None)
            if first and callable(observe):
                read_id=uuid4().hex
                actual=observe(guild_id,self.settings.difficulty,read_id,policy=self.settings.policy)
                if actual is not None:
                    reused=self.transaction('existing_opening',dict(enter_id=enter,guild_id=guild_id,
                        difficulty=self.settings.difficulty),lambda oid:actual,operation_id=read_id)
            if reused is None:
                if self.score or (starting and self.keep_old_run):raise BatchStopped('kept_existing_run')
                self.transaction('retire',dict(enter_id=enter),lambda oid:self.port.retire(enter,oid))
                self.observation(self.port.top(),enter_id=0)
        attempts=self.settings.policy.score_max_rerolls+1 if self.score else self.settings.max_attempts
        from .acquisition import GatewayIdle
        gateway_last=False
        retired=0
        started=self.clock()
        baseline=self.timings.payload()
        for attempt in range(1,attempts+1):
            self.checkpoint()
            if self.score:self.score.budget.check_time()
            self.progress(dict(stage='opening',guild_id=guild_id,attempt=attempt,completed=dict(self.completed)))
            self.emit_log(f'开始第 {attempt} 次开局筛选（工会 {guild_id}）')
            window=None
            if attempt==1 and reused is not None:
                opening=observed=reused
                route=self.route_for(observed,guild_id,opening['enter_id'],consume=False)
            else:
                can_retry=(self.settings.reroll and attempt<attempts
                           and (not self.score or self.score.budget.automatic
                                and self.score.budget.rerolls<self.settings.policy.score_max_rerolls))
                self.checkpoint()
                reservation=self.score.budget.reserve(guild_id) if self.score else uuid4().hex
                try:
                    opening=self.transaction('enter',dict(guild_id=guild_id,difficulty=self.settings.difficulty),
                        lambda oid:self.port.enter(guild_id,self.settings.difficulty,oid),operation_id=reservation)
                except GatewayIdle as lost:
                    self._archive_gateway(lost,reservation,guild_id)
                    self.checkpoint()
                    if gateway_last:raise BatchStopped('gateway_retry_exhausted') from None
                    if not can_retry:
                        self.emit_log('没有可用的重刷次数，未再次开图。')
                        raise BatchStopped('network_failed') from None
                    if self.score:self.score.budget.retry_after_gateway(guild_id,reservation)
                    self.emit_log('使用一次重刷次数另开新图。')
                    gateway_last=True
                    continue
                gateway_last=False
                preview=self._preview_new(guild_id,opening) if can_retry else None
                if preview is not None and preview[0] is not None:
                    window,route=preview
                    observed=None
                else:
                    observed=self.port.read_opening(opening['enter_id'])
                    route=self.route_for(observed,guild_id,opening['enter_id'],
                                         forecast=preview[1] if preview else None)
            if self.score:
                retry=self.score.select(route,self._score_diagnostics,adopted=attempt==1 and reused is not None)
                if retry:
                    if route is not None:self._begin_statistics(route,guild_id)
                    self.score.retire(opening['enter_id'],guild_id,retry,window=window)
                    retired+=1
                    if retired%50==0:self._screening_summary(started,baseline,retired)
                    continue
            if route is not None:
                if observed is None:raise BatchStopped('opening_creation_unknown')
                # Keep the complete map in the protocol. Maa independently
                # proves only the fresh opening's current marker plus invitation.
                if self.score:self.score.budget.check_time()
                if self.score:self.score.goal.phase('handoff')
                self.progress(dict(stage='handoff',guild_id=guild_id,completed=dict(self.completed)))
                self.opening_route = route
                live=self.observation(self.port.handoff(route,self),enter_id=route.enter_id,guild_id=guild_id,
                    difficulty=self.settings.difficulty,game_account_id=self.binding.account_id,
                    protocol_current_block_id=observed.get('protocol_current_block_id',observed['current_block_id']),protocol_map_sha256=observed['map_sha256'],
                    game_area=1,game_current_block_id=route.nodes[0].block_id,
                    creation_operation_id=opening['operation_id'],source='protocol_maa_handoff',
                    identity_source='protocol',scope='fresh_opening_current',
                    current_marker_binding_verified=True,ui_map_fingerprint_verified=False,next_target_qualified=False)
                if any(type(live.get(k)) is not int for k in
                        ('enter_id','guild_id','difficulty','game_account_id','game_area','game_current_block_id')):
                    raise BatchStopped('observation_unknown')
                if live.get('protocol_current_block_id') is not None and type(live.get('protocol_current_block_id')) is not int:
                    raise BatchStopped('observation_unknown')
                if (live.get('current_marker_binding_verified') is not True
                        or live.get('ui_map_fingerprint_verified') is not False
                        or live.get('next_target_qualified') is not False):
                    raise BatchStopped('observation_unknown')
                binding=live.get('current_binding')
                sequence_basis=live.get('position_basis')
                sequence_start=sequence_basis in ('created_opening_invitation_map_start','observed_opening_invitation_map_start')
                if sequence_start:
                    require=getattr(self.port,'require_handoff_receipt',None)
                    if (not callable(require) or require(live) is not live
                            or type(binding) is not dict
                            or binding.get('scope')!=sequence_basis
                            or binding.get('start_source')!=('observed_invitation_map_sequence' if sequence_basis=='observed_opening_invitation_map_start' else 'created_invitation_map_sequence')
                            or live.get('initial_map_area')!=1):
                        raise BatchStopped('handoff_current_binding_unknown')
                elif (type(binding) is not dict or binding.get('scope')!='current_marker_consensus'
                        or binding.get('search_complete') is not True
                        or type(binding.get('candidate_count')) is not int or binding['candidate_count']<1):
                    raise BatchStopped('handoff_current_binding_unknown')
                if (binding.get('current_marker_binding_verified') is not True
                        or type(binding.get('bound_protocol_block_id')) is not int
                        or binding['bound_protocol_block_id']!=live['game_current_block_id']
                        or binding.get('ui_map_fingerprint_verified') is not False
                        or binding.get('next_target_qualified') is not False
                        or binding.get('safe_to_navigate') is not False):
                    raise BatchStopped('handoff_current_binding_unknown')
                # Only the already validated live handoff can create this owner
                # handle. It stores actual accepted current/frame, not settings.
                self._game_session=GameRunSession(self.run_id,self.binding,route,live['guild_id'],
                    live['difficulty'],opening['operation_id'],observed['map_sha256'],
                    live['game_current_block_id'],live['game_area'],live['frame'])
                self._game_session_owner=self._game_owner()
                return route
            if attempt==1 and reused is not None and starting and self.keep_old_run:
                raise BatchStopped('kept_existing_run')
            mismatch=f'第 {attempt} 次开局候选不符合路线计划'
            if not self.settings.reroll:
                self.emit_log(mismatch+'，未开启重刷，保留本图并停止。')
                raise BatchStopped('opening_not_matching')
            if attempt>=self.settings.max_attempts:
                self.emit_log(mismatch+'，已达重刷上限，保留本图并停止。')
                raise BatchStopped('reroll_attempt_limit')
            self.emit_log(mismatch+'，撤退后重开')
            self.retire_opening(opening['enter_id'],window)
            retired+=1
            if retired%50==0:self._screening_summary(started,baseline,retired)
        raise BatchStopped('reroll_attempt_limit')

    def purchase(self,enter_id,item_id,quote,*,readback=None):
        if not self.settings.buy_relics: raise BatchStopped('purchase_disabled')
        self.observation(quote,enter_id=enter_id,item_id=item_id,kind='relic',currency='run_coins')
        price,balance=quote.get('price'),quote.get('balance')
        if (type(price) is not int or price<=0 or type(balance) is not int or balance<price
                or quote.get('purchasable') is not True): raise BatchStopped('purchase_quote_invalid')
        buy_relic=getattr(self.port,'buy_relic',None)
        if not callable(buy_relic):raise BatchStopped('shop_purchase_unbound')
        result=self.transaction('purchase',dict(enter_id=enter_id,item_id=item_id,price=price),
            lambda oid:buy_relic(quote,oid))
        if readback is not None:
            result=self.observation(readback(result),enter_id=enter_id,item_id=item_id,price=price,inventory_added=True)
        if result.get('inventory_added') is not True: raise BatchStopped('purchase_result_unknown')
        return result

    def run(self):
        self.invalidate_game_session()
        try:
            outcome='unknown'
            with nullcontext() if self._journal_locked else self.journal.locked():
                recovered=RunRecord.recover(self.journal.directory,self.binding,self.settings.payload()) if self.resume else None
                if recovered:
                    self.run_id=recovered['run_id'];self.completed={int(k):v for k,v in recovered['completed'].items()}
                    self.failed={int(k):v for k,v in recovered['failed'].items()}
                    self._first_acquire_done=bool(sum(self.completed.values())+sum(self.failed.values()))
                record=RunRecord(self.journal.directory,self.run_id,self.binding,resume=bool(recovered))
                if not recovered:record.append('started',settings=self.settings.payload())
                paired,last=self.journal.paired_tail('operation_id','binding')
                if not paired:
                    raise ValueError('labyrinth_journal_invalid')
                if last and last['state']=='in_flight':
                    result=dict(outcome='blocked_in_flight',completed=dict(self.completed),batch_complete=False)
                    record.append('finished',**result,timings=self.timings.payload())
                    return dict(result,run_id=self.run_id)
                try:
                    if self.score:self.score.budget.attach(record,recovered)
                    for goal in self.settings.goals:
                        failures_this_invocation=self.failed[goal.guild_id]
                        while self.completed[goal.guild_id]<goal.clears:
                            self._ready(record)
                            self.checkpoint()
                            record.checkpoint(self.settings.payload(),'acquiring',self.completed,self.failed)
                            if self.score:self.score.goal.start(goal.guild_id)
                            route=self.acquire(goal.guild_id)
                            if self.score:self.score.goal.phase('playing')
                            self._begin_statistics(route,goal.guild_id)
                            record.checkpoint(self.settings.payload(),'playing',self.completed,self.failed)
                            self.progress(dict(stage='playing',guild_id=goal.guild_id,completed=dict(self.completed)))
                            # Adapter owns all screenshots/recognition/input via Maa. It
                            # may use purchase() but cannot turn a retry into settlement.
                            result=self.observation(self.port.play(route,self),enter_id=route.enter_id,
                                guild_id=goal.guild_id,difficulty=self.settings.difficulty)
                            if self.score and result.get('outcome')=='score_retire_requested':
                                self.score.goal.phase('restart')
                                self.score.retire(route.enter_id,goal.guild_id,result.get('score_retire_reason'),result=result)
                                self._ready(record)
                                continue
                            if result.get('outcome')=='defeated' and result.get('failure_verified') is True:
                                failed=dict(self.failed);failed[goal.guild_id]+=1
                                completed=dict(self.completed)
                                if goal.mode=='attempts':completed[goal.guild_id]+=1
                                record.append('failed',enter_id=route.enter_id,guild_id=goal.guild_id,
                                    difficulty=self.settings.difficulty,frame=result['frame'],outcome='failed_max_retry',
                                    completed=completed,failed=failed)
                                self.completed,self.failed=completed,failed
                                self.statistics.finish('failed')
                                if self.score:
                                    self.score.goal.defeat()
                                    self.score.goal.phase('restart')
                                    if goal.mode == 'attempts':
                                        self.score.goal.finish('defeated')
                                    # An actual defeat can count towards an attempts goal.
                                    # A fresh retry, if needed, has its own reservation.
                                    if all(self.completed[g.guild_id]>=g.clears for g in self.settings.goals):
                                        self.emit_log('已确认战败，尝试次数已完成，不再开局。')
                                        break
                                    budget = self.score.budget
                                    if not (budget.policy.split_budget or budget.automatic):
                                        raise BatchStopped('failed_max_retry')
                                    budget.check_retry('defeated')
                                    self.score.retire(route.enter_id,goal.guild_id,'defeated')
                                    self._ready(record)
                                    continue
                                failures_this_invocation+=1
                                if completed[goal.guild_id]<goal.clears and failures_this_invocation>=self.settings.max_attempts:raise BatchStopped('reroll_attempt_limit')
                                self.port.resume_failed_run(route.enter_id)
                                self.transaction('retire',dict(enter_id=route.enter_id),lambda oid:self.port.retire(route.enter_id,oid))
                                self.observation(self.port.top(),enter_id=0)
                                self._ready(record)
                                continue
                            if result.get('outcome')!='cleared' or result.get('clear_verified') is not True:
                                import re
                                reason=result.get('outcome')
                                raise BatchStopped(reason if type(reason) is str and reason!='cleared' and re.fullmatch('[a-z][a-z0-9_]{0,95}',reason) else 'clear_unknown')
                            # Count once only after dedicated victory plus return/top.
                            self.observation(self.port.top(),enter_id=0)
                            completed=dict(self.completed);completed[goal.guild_id]+=1
                            record.append('cleared',enter_id=route.enter_id,guild_id=goal.guild_id,
                                difficulty=self.settings.difficulty,frame=result['frame'],completed=completed)
                            self.completed=completed
                            stop = self.score.settled(self.statistics.settled_score()) if self.score else None
                            self.statistics.finish('cleared')
                            self._ready(record)
                            self.progress(dict(stage='cleared',guild_id=goal.guild_id,completed=dict(self.completed)))
                            if stop:
                                raise BatchStopped(stop)
                    outcome='complete'
                except Exception as error:
                    from pathlib import Path
                    import re
                    from ..native import NativeInputNotSent
                    from .protocol import ProtocolFailure
                    frames=[];causes=[];cause=error;seen=set()
                    while cause is not None and id(cause) not in seen:
                        seen.add(id(cause));tb=cause.__traceback__
                        while tb is not None:
                            frames.append(dict(file=Path(tb.tb_frame.f_code.co_filename).name,
                                function=tb.tb_frame.f_code.co_name,line=tb.tb_lineno));tb=tb.tb_next
                        item=dict(error_type=type(cause).__name__)
                        reason=str(cause) if isinstance(cause,BatchStopped) else cause.receipt.get('reason') if isinstance(cause,NativeInputNotSent) else None
                        if isinstance(cause,ProtocolFailure) and cause.args in (('network_failed',),('network_or_protocol_failed',),
                                ('gateway_active_run',),('passport_unverified',),('stopped',)):
                            reason=cause.args[0]
                        if type(reason) is str and re.fullmatch('[a-z][a-z0-9_]{0,95}',reason):item['reason']=reason
                        causes.append(item);cause=cause.__cause__ or cause.__context__
                    record.append('adapter_error',error_type=type(error).__name__,frames=frames,causes=causes)
                    outcome=str(error) if isinstance(error,BatchStopped) else 'adapter_failed'
                    if isinstance(error,ProtocolFailure) and causes[0].get('reason'):
                        outcome=causes[0]['reason']
                    where=', '.join(f"{item['file']}:{item['line']}" for item in frames[-3:])
                    self.emit_log(f'本次停止：{outcome}' + (f'（位置 {where}）' if where else ''))
                    kind=type(error).__name__
                    if outcome=='adapter_failed' and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',kind):
                        phase=self.timings.phase[0] if self.timings.phase else '未记录'
                        self.emit_log(f'黎明界批次异常（阶段 {phase}，异常类型 {kind}）。')
                if self.score:self.score.goal.finish(outcome)
                finish_timings=getattr(self.port,'finish_timings',None)
                if callable(finish_timings):finish_timings()
                result=dict(outcome=outcome,completed=dict(self.completed),batch_complete=outcome=='complete')
                record.append('finished',**result,timings=self.timings.payload())
                self.emit_log('批次结果 '+outcome+' 进度 '
                    +('/'.join(f'{k}:{v}' for k,v in sorted(self.completed.items())) or '无'))
                record.checkpoint(self.settings.payload(),'finished',self.completed,self.failed)
            return dict(result,run_id=self.run_id)
        finally:
            self.invalidate_game_session()
            self.statistics.finish('unknown')
