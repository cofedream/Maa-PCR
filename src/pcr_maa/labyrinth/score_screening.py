"""Score advice for the unified screen, independent of withdrawal permissions.

Known rules define the scenarios, not their probabilities.  Keep historical
residuals anchored to the uncorrected, wallet-constrained forecast.  Only
a chosen route's raw estimate can satisfy a player-specified opening threshold.
"""

OPENING_MARGIN = 1000


def opening_floor(target):
    """Minimum unadjusted estimate for a new automatically screened opening."""
    return max(0, target - OPENING_MARGIN)


def competitive_floor(target, peers, *, selective=False):
    """Use more draws for a high required settlement when retries are plentiful."""
    if peers is None:
        return opening_floor(target)
    close = max(0, target - (200 if selective else 400))
    if len(peers) < (8 if selective else 4):
        return close
    # Use actual refunded openings from this acquisition. A single unusually
    # lucky roll should not make the rest of the batch impossible to start.
    return min(close, sorted(peers)[-2])


def route_floor(row, target, threshold):
    # For a weak economy a relative best can be below the normal reference.
    # Require an independent way to close that gap without stacking luck.
    base = opening_floor(target)
    if threshold < base and max(row.get('combat_score', 0), row.get('event_score', 0)) < target:
        return base
    return threshold


def calibration(history, offset, ex):
    """Small-sample advice can be absent without blocking a new account."""
    read = getattr(history, 'calibration', None)
    if callable(read):
        try:
            row = read(offset, ex)
            direct, nearby, shift, upside = (row[k] for k in ('samples', 'nearby_samples', 'adjustment', 'upside'))
            if (all(type(v) is int for v in (direct, nearby, shift, upside))
                    and min(direct, nearby) >= 0 and 0 < direct + nearby <= 512
                    and -2000 <= shift <= 2000 and max(0, shift) <= upside <= 6000):
                return direct, nearby, shift, upside
        except (LookupError, ValueError, TypeError, ArithmeticError, OSError):
            pass
    return 0, 0, 0, 0


def advise(row, evidence, offset):
    """Rank by a bounded personalized estimate, never extrapolate a verified end."""
    direct, nearby, shift, upside = evidence
    base = row['expected_score']
    if (row['upper_certified'] or row.get('revived_battles')
            or offset and not (row.get('inventory_verified') and row.get('gold_verified'))):
        direct = nearby = shift = upside = 0
    row.update(calibrated_score=min(row['upper_score'], max(row['conservative_score'], base + shift)),
               calibration_samples=direct, calibration_nearby=nearby)
    if not offset:
        row['opening_margin'] = OPENING_MARGIN


def potential(row, target):
    """Use independent sources of upside before requiring several lucky outcomes."""
    if not target:
        return 0
    if row['conservative_score'] >= target:
        return 4
    if row['calibrated_score'] >= target:
        return 3
    if max(row.get('combat_score', 0), row.get('event_score', 0)) >= target:
        return 2
    return int(row['upper_score'] >= target)


def qualifying_score(row, *, adaptive=False):
    """Only repeatable, matched results may rescue a borderline map."""
    raw = row['expected_score']
    if adaptive and row.get('calibration_samples', 0) >= 4 and row.get('enhancements_known') is True:
        calibrated = row.get('calibrated_score')
        if type(calibrated) is int:
            return max(raw, min(calibrated, raw + OPENING_MARGIN, row['upper_score']))
    return raw


def opening_reason(report, target, *, manual=0, adaptive=False):
    """A manual floor always applies to the chosen route before calibration."""
    if report.get('offset') != 0 or type(report.get('offset')) is not int:
        return 'upper_unknown'
    chosen, expected, high, bound, margin = (report.get(k) for k in (
        'expected_score', 'map_expected_score', 'upper_score', 'map_upper_score', 'map_opening_margin'))
    if (not all(type(v) is int for v in (chosen, expected, high, bound, margin))
            or not (0 < chosen <= expected <= bound and chosen <= high <= bound
                    and (margin in (OPENING_MARGIN, 2000) or 4200 <= margin <= 6000))):
        return 'incomplete'
    # Accept older reports for comparison, but never use their larger margin.
    floor = manual or (report.get('opening_threshold', opening_floor(target)) if adaptive else opening_floor(target))
    if type(floor) is not int or floor < 0 or not manual and floor > target:
        return 'incomplete'
    if chosen >= floor:
        return 'possible' if chosen >= target else 'within_margin'
    if not manual and qualifying_score(report, adaptive=adaptive) >= floor:
        return 'history_support'
    if report.get('enhancements_known') is not True:
        return 'incomplete'
    return 'smart_low'
