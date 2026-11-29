"""Read-only GUI bridge for local clan battle receipts."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from pcr_maa.clan_trial_proof import read_trials

if __name__ == '__main__':
    request = json.load(sys.stdin.buffer)
    rows = read_trials(ROOT, request['plans'], request['battle_speed'])
    print(json.dumps(dict(version=1, records=rows), ensure_ascii=True, allow_nan=False))
