"""Optional HP read from the simulation target frame that opened formation."""
import hashlib
import re


_NUMBER = r'(?:[0-9]{1,16}|[0-9]{1,3}(?:[,，][0-9]{3}){1,5})'
HEALTH_PATTERN = rf'^({_NUMBER})\s*/\s*({_NUMBER})$'


def target_health_roi(calibration):
    # Simulation and formal modes display the same health bar on the CN boss detail screen.
    target = calibration.get('daily', {}).get('pages', {}).get('target', {})
    return target.get('fields', {}).get('health')


def _numbers(text):
    match = re.fullmatch(HEALTH_PATTERN, text) if isinstance(text, str) else None
    if match:
        current, maximum = (int(re.sub('[,，]', '', part)) for part in match.groups())
        if 0 < current <= maximum <= 10**15:
            return current, maximum
    return None, None


def observe_target_health(reader, context, image):
    if not target_health_roi(reader.calibration):
        return None
    try:
        text = reader.word(context, image, 'CBField_simulation_target_health')
    except RuntimeError:
        return None
    if _numbers(text)[0] is None:
        return None
    return dict(text=text, frame_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                calibration_id=reader.calibration['calibration_id'])


def verified_simulation_health(report, intent, plan):
    """Only return HP when both pre-start team reads retained the same native target action."""
    try:
        before = intent['team_evidence']['native_evidence']
        after = report['result']['native_evidence']
        receipt = before['open_formation']
        start = after['start']
        node = receipt['nodes'][-1]
        detail = node['recognition']['best']['detail']
        observation = detail['health_observation']
        if (intent['intent_id'] != report['intent_id'] or intent['confirmed_for'] != plan['confirmed_for']
                or before['evidence_kind'] != 'device_saved_frame' or receipt != after['ready']['open_formation']
                or receipt['native_ok'] is not True or receipt['tasker_inited'] is not True
                or type(receipt['task_id']) is not int or not 0 < receipt['task_id'] < start['task_id']
                or node['name'] != 'CBAction_open_formation' or node['completed'] is not True
                or node['action']['success'] is not True or detail['page'] != 'target' or detail['simulation'] is not True
                or detail['live_state'] not in ('off', 'absent') or observation['calibration_id'] != before['calibration_id']
                or not re.fullmatch('[0-9a-f]{64}', observation['frame_pixel_sha256'])
                or any(detail[key] != start['nodes'][0]['recognition']['best']['detail'][key]
                       for key in ('period', 'phase', 'boss'))
                or detail['boss'] != plan['boss'] or detail['period'] != plan['period']):
            return None, None
        return _numbers(observation['text'])
    except (AttributeError, IndexError, KeyError, TypeError):
        return None, None  # Legacy receipts only recorded the mode switch, not numeric HP.
