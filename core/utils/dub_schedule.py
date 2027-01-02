"""Plan in output samples. An overloaded passage can borrow time from either side."""
import math

RATE = 16000


def frames(seconds):
    if not math.isfinite(seconds):
        raise ValueError("Non-finite audio duration")
    return int(math.floor(seconds * RATE + .5))


def schedule(starts, deadlines, sizes, horizon, minimum, preferred, maximum):
    starts, deadlines, sizes = list(starts), list(deadlines), list(sizes)
    if not (
        len(starts) == len(deadlines) == len(sizes)
        and sizes
        and math.isfinite(horizon)
        and horizon > 0
    ):
        raise ValueError("Invalid dubbing timeline")
    if (
        any(not math.isfinite(n) or n <= 0 for n in sizes)
        or any(not math.isfinite(t) for t in starts)
        or starts[0] < 0
        or starts != sorted(starts)
    ):
        raise ValueError("Check subtitle order and empty speech segments")
    if any(not math.isfinite(d) for d in deadlines):
        raise ValueError("Invalid subtitle deadlines")
    if not (0 < minimum <= maximum < math.inf and math.isfinite(preferred)):
        raise ValueError("Invalid speed limits")
    preferred = min(maximum, max(minimum, preferred))
    shortest = [math.ceil(n / maximum) for n in sizes]
    if sum(shortest) > horizon:
        raise ValueError("Complete speech cannot fit the video at maximum speed. Shorten the translation or raise speed_factor.max.")

    def reserve(slack):
        # Walk backwards so spending a pause never loses the last word of a reply.
        limit = horizon
        stops = [0] * len(sizes)
        for i in reversed(range(len(sizes))):
            stops[i] = min(limit, deadlines[i] + slack)
            limit = min(starts[i] + slack, stops[i] - shortest[i])
            if limit < max(0, starts[i] - slack):
                return None
        return stops

    low = frames(.2)
    stops = reserve(low)
    if stops is None:
        high = max(horizon, starts[-1], low)
        stops = reserve(high)
        if stops is None:
            raise ValueError("Invalid subtitle deadlines")
        while high - low > 1:
            mid = (low + high) // 2
            candidate = reserve(mid)
            if candidate is None:
                low = mid
            else:
                high, stops = mid, candidate

    result = []
    cursor = 0
    for i, size in enumerate(sizes):
        # Keep the wider window local to the burst that actually needs it.
        target = min(stops[i], deadlines[i] + frames(.2))
        natural = math.ceil(size / preferred)
        early = max(starts[i] - frames(.2), target - natural)
        onset = max(cursor, min(starts[i], early, stops[i] - shortest[i]))
        room = min(stops[i] - onset, max(target - onset, shortest[i]))
        speed = min(maximum, max(minimum, size / room))
        result.append((onset, speed))
        cursor = onset + min(room, math.ceil(size / speed))
    return result
