"""CN game date at 05:00 Beijing time; never proof of server refresh."""
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def current_game_day(now=None):
    """Return ISO game date. Naive input explicitly means Beijing wall time."""
    if now is None:
        now = datetime.now(BEIJING)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=BEIJING)
    else:
        now = now.astimezone(BEIJING)
    return (now - timedelta(hours=5)).date().isoformat()


def observation_guard(game_day, report, *, read_day, now, monotonic):
    """Keep one observation valid for at most 180s within the original game day."""
    started = monotonic()
    last_wall = now(timezone.utc)
    if read_day(last_wall) != game_day:
        raise ValueError('current_game_day_required')

    def fresh():
        nonlocal last_wall
        wall = now(timezone.utc)
        if wall < last_wall:
            report['observation_invalid_reason'] = 'wall_clock_rollback_need_new_observation'
        elif read_day(wall) != game_day:
            report['observation_invalid_reason'] = 'game_day_changed_need_new_observation'
        elif monotonic() - started > 180:
            report['observation_invalid_reason'] = 'reading_expired'
        last_wall = wall
        return 'observation_invalid_reason' not in report

    return fresh
