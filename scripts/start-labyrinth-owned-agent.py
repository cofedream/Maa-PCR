"""Private GUI owner: one configuration, then pause/resume/stop controls."""
from pathlib import Path
import json
import sys
import threading
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from pcr_maa.labyrinth.owned_runtime import (parse_request, unique_object,
    ConfigurationError, run_owned, public_result)


def main(*, runner=run_owned, output=None):
    request=None
    value=None
    line=None
    if output is None:
        output=sys.stdout
    output_lock=threading.Lock()
    def emit(message):
        with output_lock:
            output.write(json.dumps(message,ensure_ascii=False,separators=(',',':'))+'\n')
            output.flush()
    from pcr_maa import player_log
    if len(sys.argv) == 3 and sys.argv[1] == '--player-log':
        player_log.configure(ROOT, sys.argv[2], 'labyrinth', emit)
    try:
        line=sys.stdin.readline(65537)
        if len(line)>65536:
            raise ConfigurationError('invalid_configuration')
        value=json.loads(line,object_pairs_hook=unique_object)
        line=None
        emit(dict(kind='progress',stage='validating'))
        request=parse_request(value)
        value=None
        result=runner(request,sys.stdin,emit)
        player_log.flush()
        emit(public_result(result))
        return 0
    except (ConfigurationError, ValueError, TypeError):
        emit(dict(kind='result',outcome='invalid_configuration',batch_complete=False))
        return 2
    except Exception:
        emit(dict(kind='result',outcome='adapter_failed',batch_complete=False))
        return 3
    finally:
        player_log.close()
        line=None
        if request is not None:
            request.clear()
        if type(value) is dict:
            credentials=value.pop('credentials',None)
            if type(credentials) is dict:
                credentials.clear()


if __name__=='__main__':
    from functools import partial
    # Some renderer builds write status text directly to file descriptor 1.
    # The owner pipe accepts JSON lines only, including during native teardown.
    import os
    with os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8', newline='\n') as channel:
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        raise SystemExit(main(runner=partial(run_owned, exclusive_process=True), output=channel))
