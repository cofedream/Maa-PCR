"""Choose one legal proposal. No adapter, device, ledger or solver dependencies."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Decision:
    action: object
    points: float = 0.
    success: float = 1.
    seconds: float = 0.
    reaches: float = 0.
    fit: float = 0.
    cost: int = 0
    reason: str = ''


def _score(row):
    return round(row.points, 8), round(row.reaches, 8), row.success, -row.seconds, row.fit


def _stable(row):
    return row.success, row.fit, row.points, -row.seconds


def _fast(row):
    return -row.seconds, row.success, row.points, row.fit


class DecisionPolicy:
    """Strategies share eligibility and preserve caller order on an exact tie."""
    strategies = {'smart_score': _score, 'stable': _stable, 'fast': _fast}

    @classmethod
    def decide(cls, snapshot, candidates, goal, budget):
        mode = snapshot if isinstance(snapshot, str) else snapshot.mode
        rank = cls.strategies.get(mode, _score)
        legal = [row for row in candidates if 0 <= row.cost <= budget]
        if goal == 'win':
            # A confirmed kill beats a faster timeout, including on the fast route.
            winners = [row for row in legal if row.success == 1.]
            if winners:
                legal = winners
        return max(legal, key=rank, default=None)
