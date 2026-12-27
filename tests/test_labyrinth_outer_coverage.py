"""Bounded outer-batch contract checks; no device calls or real run facts."""
import json
from dataclasses import replace
from pathlib import Path
import pytest
from pcr_maa.labyrinth.batch import Batch
from pcr_maa.labyrinth.config import Settings,Goal
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.preset_execution import Journal
from test_labyrinth import Port

class TerminalPort(Port):
    def __init__(self,failures=1):super().__init__();self.failures=failures;self.reconnected=[]
    def play(self,route,batch):
        failed=self.enters<=self.failures
        return self.observe(enter_id=route.enter_id,guild_id=self.guild,difficulty=self.difficulty,
            outcome='defeated' if failed else 'cleared',clear_verified=not failed,failure_verified=failed)
    def resume_failed_run(self,enter):self.reconnected.append(enter)

def test_actual_failure_retires_then_continues_without_clear_count(tmp_path):
    port=TerminalPort();journal=Journal(tmp_path)
    result=Batch(Settings((Goal(1,1),),difficulty=1),port,journal,port.binding).run()
    assert result['batch_complete'] and result['completed']=={1:1}
    assert port.enters==2 and port.retires==1 and port.reconnected==[1]
    rows=[json.loads(v) for v in (tmp_path/'runs'/result['run_id']/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [r['stage'] for r in rows]==['started','failed','cleared','finished']
    assert rows[1]['failed']=={'1':1} and rows[1]['completed']=={'1':0}

def test_attempt_goal_counts_only_verified_terminal_failure(tmp_path):
    port=TerminalPort(10);result=Batch(Settings((Goal(1,2,'attempts'),),difficulty=1),port,Journal(tmp_path),port.binding).run()
    assert result['batch_complete'] and result['completed']=={1:2}
    assert port.enters==2 and port.retires==2
    port=Port(defeated=True);result=Batch(Settings((Goal(1,1,'attempts'),),difficulty=1),port,Journal(tmp_path/'unknown'),port.binding).run()
    assert result['outcome']=='defeated' and result['completed']=={1:0}

def test_failure_cycle_preserves_attempt_cap(tmp_path):
    port=TerminalPort(10);result=Batch(Settings((Goal(1,1),),difficulty=1,max_attempts=2),port,Journal(tmp_path),port.binding).run()
    assert result['outcome']=='reroll_attempt_limit' and port.enters==2 and port.retires==1

def test_start_existing_run_retires_actual_id_once(tmp_path):
    class Active(Port):
        def top(self):return self.observe(enter_id=42 if not self.retires else 0,fresh_start=bool(self.retires))
        def retire(self,enter,oid):assert enter==42;return super().retire(enter,oid)
    port=Active();result=Batch(Settings((Goal(1,1),),difficulty=1),port,Journal(tmp_path),port.binding).run()
    assert result['batch_complete'] and port.retires==1 and port.enters==1

def test_safe_checkpoint_reuses_real_record_counts(tmp_path):
    port=Port();settings=Settings((Goal(1,2),),difficulty=1);record=RunRecord(tmp_path,'a'*32,port.binding)
    legacy_settings=settings.payload()
    legacy_settings['strategy'].pop('refresh_min_balance',None)
    record.append('started',settings=legacy_settings)
    record.append('cleared',enter_id=50,guild_id=1,difficulty=1,frame=100,completed={1:1})
    record.checkpoint(legacy_settings,'ready',{1:1},{1:0})
    changed = Settings.parse(dict(legacy_settings,strategy=dict(legacy_settings['strategy'],refresh_min_balance=500)))
    assert RunRecord.recover(tmp_path,port.binding,changed.payload()) is None
    result=Batch(settings,port,Journal(tmp_path),port.binding,resume=True).run()
    assert result['run_id']=='a'*32 and result['completed']=={1:2} and port.enters==1
    rows=[json.loads(v) for v in record.path.read_text(encoding='utf-8').splitlines()]
    assert [r['stage'] for r in rows]==['started','cleared','cleared','finished']

def test_mid_run_checkpoint_never_supplies_roles_relics_or_counts(tmp_path):
    port=Port();settings=Settings((Goal(1,2),),difficulty=1);record=RunRecord(tmp_path,'b'*32,port.binding)
    record.append('started',settings=settings.payload());record.checkpoint(settings.payload(),'playing',{1:1},{1:0})
    assert RunRecord.recover(tmp_path,port.binding,settings.payload()) is None
    result=Batch(settings,port,Journal(tmp_path),port.binding,resume=True).run()
    assert result['run_id']!='b'*32 and result['completed']=={1:2} and port.enters==2

@pytest.mark.parametrize(('winerror', 'blocked', 'expected_attempts'), [(5, 1, 2), (32, 8, 6), (3, 8, 1)])
def test_checkpoint_replace_retries_only_temporary_windows_errors(tmp_path, monkeypatch,
        winerror, blocked, expected_attempts):
    from pcr_maa.labyrinth import records

    record = RunRecord(tmp_path, 'a'*32, Port().binding)
    record.checkpoint({}, 'playing', {1:0}, {1:0})
    target = tmp_path/'batch-checkpoint.json'
    original = Path.replace
    attempts = []

    def replace_checkpoint(source, destination):
        assert destination == target
        attempts.append(source)
        if len(attempts) <= blocked:
            assert json.loads(target.read_bytes())['stage'] == 'playing'
            error = PermissionError('checkpoint replace blocked')
            error.winerror = winerror
            raise error
        return original(source, destination)

    monkeypatch.setattr(Path, 'replace', replace_checkpoint)
    monkeypatch.setattr(records, 'sleep', lambda seconds: None, raising=False)
    if blocked == 1:
        record.checkpoint({}, 'ready', {1:0}, {1:1})
        assert json.loads(target.read_bytes())['stage'] == 'ready'
    else:
        with pytest.raises(PermissionError, match='checkpoint replace blocked'):
            record.checkpoint({}, 'ready', {1:0}, {1:1})
        assert json.loads(target.read_bytes())['stage'] == 'playing'
    assert len(attempts) == expected_attempts

def test_checkpoint_cannot_invent_terminal_counts(tmp_path):
    import pytest
    port=Port();settings=Settings((Goal(1,2),),difficulty=1);record=RunRecord(tmp_path,'c'*32,port.binding)
    record.append('started',settings=settings.payload());record.checkpoint(settings.payload(),'ready',{1:1},{1:0})
    with pytest.raises(ValueError,match='batch_resume_record_invalid'):RunRecord.recover(tmp_path,port.binding,settings.payload())

def test_final_attempt_at_attempt_cap_finishes_without_another_enter(tmp_path):
    port=TerminalPort(10)
    result=Batch(Settings((Goal(1,1,'attempts'),),difficulty=1,max_attempts=1),port,Journal(tmp_path),port.binding).run()
    assert result['batch_complete'] and result['completed']=={1:1} and port.enters==1 and port.retires==1

def test_recovery_rejects_path_injection_before_reading_file(tmp_path):
    import pytest
    port=Port();settings=Settings((Goal(1,1),),difficulty=1);record=RunRecord(tmp_path,'d'*32,port.binding)
    record.append('started',settings=settings.payload());record.checkpoint(settings.payload(),'ready',{1:0},{1:0})
    p=tmp_path/'batch-checkpoint.json';value=json.loads(p.read_text(encoding='utf-8'));value['run_id']='../elsewhere'
    p.write_text(json.dumps(value),encoding='utf-8')
    with pytest.raises(ValueError,match='invalid_run_id'):RunRecord.recover(tmp_path,port.binding,settings.payload())



def test_ready_attempt_checkpoint_retains_mixed_real_terminal_counts(tmp_path):
    port=TerminalPort(0);settings=Settings((Goal(1,3,'attempts'),),difficulty=1);run_id='a'*32
    record=RunRecord(tmp_path,run_id,port.binding);record.append('started',settings=settings.payload())
    record.append('failed',enter_id=101,guild_id=1,difficulty=1,frame=1,outcome='failed_max_retry',completed={1:1},failed={1:1})
    record.append('cleared',enter_id=102,guild_id=1,difficulty=1,frame=2,completed={1:2})
    record.checkpoint(settings.payload(),'ready',{1:2},{1:1})
    result=Batch(settings,port,Journal(tmp_path),port.binding,resume=True).run()
    assert result['run_id']==run_id and result['completed']=={1:3} and port.enters==1
    rows=[json.loads(x) for x in record.path.read_text(encoding='utf-8').splitlines()]
    assert [r['stage'] for r in rows]==['started','failed','cleared','cleared','finished']
