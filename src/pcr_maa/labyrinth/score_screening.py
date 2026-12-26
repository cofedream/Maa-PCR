"""Score advice for the unified screen, independent of withdrawal permissions.

Known rules define the scenarios, not their probabilities.  Keep historical
residuals anchored to the uncorrected, wallet-constrained forecast.  The
historical D5 39,800 -> 44,000 miss sets a floor for the opening buffer.
"""

OPENING_MARGIN = 4200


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
        row['opening_margin'] = max(OPENING_MARGIN, upside)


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


def opening_reason(report, target):
    """All paths must miss both protections. No estimates can end a started map."""
    if report.get('offset') != 0 or type(report.get('offset')) is not int:
        return 'upper_unknown'
    chosen, expected, high, bound, margin = (report.get(k) for k in (
        'expected_score', 'map_expected_score', 'upper_score', 'map_upper_score', 'map_opening_margin'))
    if (not all(type(v) is int for v in (chosen, expected, high, bound, margin))
            or not (0 < chosen <= expected <= bound and chosen <= high <= bound
                    and OPENING_MARGIN <= margin <= 6000)
            or report.get('enhancements_known') is not True):
        return 'incomplete'
    if bound >= target:
        return 'possible'
    if expected + margin >= target:
        return 'within_margin'
    if report.get('map_observed_hit') is True:
        return 'history_support'
    return 'smart_low'
