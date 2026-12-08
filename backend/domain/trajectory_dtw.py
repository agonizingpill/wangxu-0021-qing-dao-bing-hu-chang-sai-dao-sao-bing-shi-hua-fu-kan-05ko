"""Compare speed and deceleration with a phase-warp limit of three samples.

The cost of a warp path is the *worst* local mismatch along it (bottleneck /
minimax DTW) instead of its average.  A localized icy spot therefore keeps its
full weight no matter where the recording stops or how much extra tail was
appended afterwards; a longer run cannot dilute the drop.  An extra drop that
only appears in a supplemental tail is likewise carried by the path.

Calibration of the pass limit is cached per immutable batch digest, so a
recheck pays the leave-one-out nearest-neighbour cost at most once per batch.
"""
from collections import OrderedDict
from hashlib import sha256
import json
import math
from statistics import median

from core.errors import DomainError

RADIUS = 3
SPEED_SCALE = 0.30
DECEL_SCALE = 0.12
LIMIT_FLOOR = 0.24
INF = math.inf

_LIMITS = OrderedDict()
_LIMIT_ENTRIES = 64


def channels(speeds):
    return [(value, value - following) for value, following in zip(speeds, speeds[1:])]


def distance(one, two, cap=INF):
    """Bottleneck DTW cost between two (speed, deceleration) traces.

    ``cap`` prunes paths that can no longer beat a known bound; when pruning
    happens the returned value is ``cap`` itself, never a strictly better match.
    """
    n, m = len(one), len(two)
    if abs(n - m) > RADIUS:
        return INF
    sqrt = math.sqrt
    previous = [INF] * (m + 1)
    previous[0] = 0.0
    for i in range(1, n + 1):
        value, loss = one[i - 1]
        current = [INF] * (m + 1)
        left = INF
        row_min = INF
        low = i - RADIUS
        if low < 1:
            low = 1
        high = i + RADIUS
        if high > m:
            high = m
        for j in range(low, high + 1):
            other, other_loss = two[j - 1]
            dx = (value - other) / SPEED_SCALE
            dy = (loss - other_loss) / DECEL_SCALE
            penalty = sqrt(dx * dx + dy * dy)
            best = previous[j - 1]
            if previous[j] < best:
                best = previous[j]
            if left < best:
                best = left
            cost = penalty if penalty > best else best
            current[j] = cost
            left = cost
            if cost < row_min:
                row_min = cost
        if row_min >= cap:
            return cap
        previous = current
    return previous[m]


def neighbours(series):
    """Leave-one-out nearest bottleneck distance for each reference trace."""
    count = len(series)
    nearest = [INF] * count
    if count < 2:
        return nearest
    for i in range(count - 1):
        value = distance(series[i], series[i + 1])
        if value < nearest[i]:
            nearest[i] = value
        if value < nearest[i + 1]:
            nearest[i + 1] = value
    for i in range(count):
        if nearest[i] <= 0.0:
            continue
        for j in range(i + 1, count):
            if nearest[i] <= 0.0:
                break
            bound = nearest[i] if nearest[i] > nearest[j] else nearest[j]
            value = distance(series[i], series[j], bound)
            if value < nearest[i]:
                nearest[i] = value
            if value < nearest[j]:
                nearest[j] = value
    return nearest


def digest(references):
    """Content hash of one complete batch, independent of row order."""
    rows = sorted(
        ({"ref": ref["ref"], "speed_ms": [float(value) for value in ref["speed_ms"]]} for ref in references),
        key=lambda ref: ref["ref"],
    )
    return sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _cached(key, compute):
    if key in _LIMITS:
        _LIMITS.move_to_end(key)
        return _LIMITS[key]
    value = compute()
    _LIMITS[key] = value
    while len(_LIMITS) > _LIMIT_ENTRIES:
        _LIMITS.popitem(last=False)
    return value


class Baseline:
    """A pinned, immutable clean-ice batch used by every comparison of a run.

    The pass limit is calibrated once from the whole batch, so the same drop is
    judged against the same threshold regardless of how much tail a recording
    carries.
    """

    def __init__(self, references, training_digest=None, pass_limit=None):
        self.references = sorted(references, key=lambda ref: ref["ref"])
        self.training_digest = training_digest or digest(self.references)
        self.series = [channels(ref["speed_ms"]) for ref in self.references]
        self.lengths = [len(ref["speed_ms"]) for ref in self.references]
        self._limit = pass_limit

    def matched(self, length):
        return [i for i, own in enumerate(self.lengths) if abs(own - length) <= RADIUS]

    def limit(self):
        if self._limit is not None:
            return self._limit
        if len(self.references) < 4:
            raise DomainError(409, "Clean-ice references do not have comparable trace lengths")

        def compute():
            finite = [value for value in neighbours(self.series) if math.isfinite(value)]
            if len(finite) < 4:
                raise DomainError(409, "Clean-ice references do not have comparable trace lengths")
            return max(LIMIT_FLOOR, median(finite) * 2.8)

        self._limit = _cached(self.training_digest, compute)
        return self._limit

    def compare(self, speeds):
        indexes = self.matched(len(speeds))
        if len(indexes) < 4:
            raise DomainError(409, "Four matched clean-ice reference traces are required for this set and cadence")
        limit = self.limit()
        observed = channels(speeds)
        best_distance = INF
        best_reference = None
        for index in indexes:
            value = distance(observed, self.series[index], best_distance)
            if value < best_distance:
                best_distance, best_reference = value, self.references[index]["ref"]
        return {
            "best_reference": best_reference,
            "distance": round(best_distance, 6),
            "pass_limit": round(limit, 6),
            "passed": best_distance <= limit,
            "samples": len(indexes),
            "training_digest": self.training_digest,
        }


def compare(data, references, training_digest=None, pass_limit=None):
    return Baseline(references, training_digest, pass_limit).compare(data)
