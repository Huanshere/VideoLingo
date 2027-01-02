"""Pure unit tests for core.utils.dub_schedule without audio/FFmpeg dependencies."""

import math
import random

import pytest

from core.utils.dub_schedule import RATE, frames, schedule


def test_schedule_accepts_tuple_sequences_matching_list_result():
    starts = (0, 3200, 160000, 176000)
    deadlines = (3200, 48000, 176000, 240000)
    sizes = (30000, 8000, 20500, 23000)

    expected = schedule(list(starts), list(deadlines), list(sizes), 240000, 1, 1.2, 1.4)
    actual = schedule(starts, deadlines, sizes, 240000, 1, 1.2, 1.4)

    assert actual == expected


def test_schedule_still_rejects_unsorted_tuple_starts():
    with pytest.raises(ValueError, match="subtitle order"):
        schedule((16000, 0), (32000, 48000), (8000, 8000), 48000, 1, 1.2, 1.4)


@pytest.mark.parametrize("bad_horizon", [math.inf, -math.inf, math.nan, 0, -1])
def test_schedule_rejects_non_finite_or_non_positive_horizon(bad_horizon):
    with pytest.raises(ValueError, match="Invalid dubbing timeline"):
        schedule([0, 3200], [3200, 48000], [30000, 8000], bad_horizon, 1, 1.2, 1.4)


@pytest.mark.parametrize("bad_deadline", [math.inf, -math.inf, math.nan])
def test_schedule_rejects_non_finite_deadlines(bad_deadline):
    with pytest.raises(ValueError, match="Invalid subtitle deadlines"):
        schedule([0, 16000], [bad_deadline, 32000], [8000, 8000], 32000, 1, 1.2, 1.4)


@pytest.mark.parametrize("bad_size", [math.inf, -math.inf, math.nan, 0, -10])
def test_schedule_rejects_non_finite_or_non_positive_sizes(bad_size):
    with pytest.raises(ValueError, match="empty speech segments"):
        schedule([0], [16000], [bad_size], 16000, 1, 1.2, 1.4)


@pytest.mark.parametrize("bad_start", [math.inf, -math.inf, math.nan, -1])
def test_schedule_rejects_non_finite_or_negative_starts(bad_start):
    with pytest.raises(ValueError, match="subtitle order"):
        schedule([bad_start], [16000], [8000], 16000, 1, 1.2, 1.4)


def test_frames_rejects_non_finite():
    assert frames(1.5) == 24000
    with pytest.raises(ValueError, match="Non-finite"):
        frames(math.inf)


def test_exact_sample_placement_with_tuples_never_loses_a_line():
    rng = random.Random(801)
    for _ in range(100):
        sizes = tuple(rng.randrange(100, 32000) for _ in range(rng.randrange(1, 30)))
        horizon = sum(sizes) + rng.randrange(0, RATE)
        starts = tuple(sorted(rng.sample(range(horizon), len(sizes))))
        deadlines = starts[1:] + (horizon,)
        cursor = 0
        for (start, speed), size in zip(schedule(starts, deadlines, sizes, horizon, 1, 1, 1), sizes):
            assert speed == 1 and start >= cursor
            cursor = start + size
        assert cursor <= horizon
