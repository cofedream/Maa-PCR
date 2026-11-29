"""Exercise the normal plan importer with local, synthetic capture fixtures."""
from base64 import b64decode
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from pcr_maa.clan_battle import validate_plan
from pcr_maa.clan_battle_batch import validate_daily_request
from test_clan_battle import bind, plan
from test_clan_battle_batch import daily_request, rebind


# A one-pixel grayscale PNG retained as the original in these import fixtures.
PNG = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNoAAAAggCBd81ytgAAAABJRU5ErkJggg==')
URL = 'https://gamewith.jp/pricone-re/article/show/117525#example3'


def capture(job, kind='web_capture'):
    old = job['source']
    image = Path(old['image_path']).with_name('captured-original.png')
    image.write_bytes(PNG)
    source = dict(kind=kind, region='JP' if kind == 'web_capture' else 'CN',
                  image_path=str(image), image_sha256=sha256(PNG).hexdigest(),
                  job_id=old['job_id'], reference_damage=job['reference_damage'],
                  settings_origin='author')
    if kind == 'web_capture':
        source['url'] = URL
    job['source'] = source
    bind(job)
    return source


@pytest.mark.parametrize('kind,origin,damage', [
    ('web_capture', 'author', 162000000),
    ('game_capture', 'player_trial', None),
    ('game_capture', 'author', 120000000),
])
def test_captured_plan_can_be_confirmed(plan, kind, origin, damage):
    plan['reference_damage'] = damage
    source = capture(plan, kind)
    source['settings_origin'] = origin
    assert validate_plan(bind(plan))['source'] == source


@pytest.mark.parametrize('change', [
    {'kind': 'untyped'}, {'region': 'unknown'}, {'settings_origin': 'guess'},
    {'reference_damage': 1}, {'reference_damage': False}, {'cid': 1}, {'job_id': '  '},
    {'job_id': 'A'*201}, {'job_id': '🦊'*101},
    {'url': 'http://example.org/job'}, {'url': 'https://user:pass@example.org/job'},
    {'url': 'https://example.org:wrong/job'}, {'url': 'https://example.org/a b'},
])
def test_provenance_must_match_original_source_schema(plan, change):
    capture(plan).update(change)
    with pytest.raises(ValueError, match='source_invalid'):
        validate_plan(bind(plan))


def test_capture_requires_explicit_damage_and_game_has_no_url(plan):
    source = capture(plan, 'game_capture')
    source['url'] = URL
    with pytest.raises(ValueError, match='source_invalid'):
        validate_plan(bind(plan))
    del source['url'], source['reference_damage']
    with pytest.raises(ValueError, match='source_invalid'):
        validate_plan(bind(plan))


def test_capture_binds_metadata_original_and_image_format(plan):
    source = capture(plan)
    source['region'] = 'TW'
    with pytest.raises(ValueError, match='confirmation_changed'):
        validate_plan(plan)
    image = Path(source['image_path'])
    image.write_bytes(b'not a PNG')
    with pytest.raises(ValueError, match='source_changed'):
        validate_plan(bind(plan))
    source['image_sha256'] = sha256(image.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='capture_png_required'):
        validate_plan(bind(plan))
    other = image.with_suffix('.html')
    other.write_bytes(PNG)
    source.update(image_path=str(other), image_sha256=sha256(PNG).hexdigest())
    with pytest.raises(ValueError, match='capture_png_required'):
        validate_plan(bind(plan))


def write_captured_job(request, settings_origin='author', extra_jobs=()):
    plan = request['slot_plans']['1']
    source = capture(plan)
    source['settings_origin'] = settings_origin
    rebind(request)
    ref = request['daily_plan']['slots'][0]
    bundle = Path(ref['bundle_path']).with_name('capture-bundle.json')
    data = dict(version=1, source={'kind': source['kind']}, jobs=[request['slot_materials']['1'], *extra_jobs])
    bundle.write_text(json.dumps(data), encoding='utf-8')
    ref.update(bundle_path=str(bundle), bundle_sha256=sha256(bundle.read_bytes()).hexdigest())
    return plan


def test_daily_capture_binds_the_original_bundle(daily_request):
    job = write_captured_job(daily_request)
    validate_daily_request(rebind(daily_request))
    job['source']['settings_origin'] = 'player_trial'
    with pytest.raises(ValueError, match='daily_bundle_source_changed'):
        validate_daily_request(rebind(daily_request))


@pytest.mark.parametrize('field,value', [('auto', False), ('stars', [4]*5), ('boss', 4), ('period', '2026-11')])
def test_author_capture_cannot_relabel_original_target_team_or_settings(daily_request, field, value):
    job = write_captured_job(daily_request)
    job[field] = value
    with pytest.raises(ValueError, match='daily_capture_material_changed'):
        validate_daily_request(rebind(daily_request))


def test_capture_bundle_forbids_mixed_sources(daily_request):
    write_captured_job(daily_request, extra_jobs=[deepcopy(daily_request['slot_materials']['2'])])
    with pytest.raises(ValueError, match='daily_capture_bundle_invalid'):
        validate_daily_request(rebind(daily_request))


def test_raw_capture_damage_cannot_be_a_boolean_alias(daily_request):
    daily_request['slot_plans']['1']['reference_damage'] = 1
    write_captured_job(daily_request)
    ref = daily_request['daily_plan']['slots'][0]
    bundle = Path(ref['bundle_path'])
    raw = json.loads(bundle.read_bytes())
    raw['jobs'][0]['source']['reference_damage'] = True
    bundle.write_text(json.dumps(raw), encoding='utf-8')
    ref['bundle_sha256'] = sha256(bundle.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='daily_bundle_source_changed'):
        validate_daily_request(rebind(daily_request))


def test_player_trial_can_change_settings_while_preserving_the_captured_team(daily_request):
    job = write_captured_job(daily_request, 'player_trial')
    job['auto'] = False
    validate_daily_request(rebind(daily_request))
    job['unit_ids'].reverse()
    with pytest.raises(ValueError, match='daily_capture_material_changed'):
        validate_daily_request(rebind(daily_request))
