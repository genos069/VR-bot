"""Pure-math human-like mouse trajectory generation (Fitts's Law + Minimum Jerk + Cubic Bezier)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random

import numpy as np


@dataclass(frozen=True)
class Point2D:
    """2D screen coordinate."""

    x: float
    y: float


@dataclass(frozen=True)
class SampledPoint:
    """Timestamped 2D waypoint along a mouse trajectory."""

    x: float
    y: float
    t: float


def fitts_duration(
    distance: float,
    target_width: float = 60.0,
    a: float = 0.08,
    b: float = 0.065,
) -> float:
    """Compute movement time via Fitts's Law, clamped to ``[0.10, 0.55]`` seconds."""
    dist = max(0.0, float(distance))
    width = max(float(target_width), 1.0)
    mt = a + b * math.log2(1.0 + dist / width)
    return max(0.10, min(0.55, mt))


def minimum_jerk(tau: float) -> float:
    """Evaluate the 5th-order minimum-jerk time-warping polynomial on ``[0, 1]``."""
    t = max(0.0, min(1.0, float(tau)))
    return (t**3) * (10.0 - 15.0 * t + 6.0 * (t**2))


def generate_human_trajectory(
    start: Point2D,
    end: Point2D,
    target_width: float = 60.0,
    frequency_hz: float = 120.0,
    rng: random.Random | None = None,
) -> list[SampledPoint]:
    """Generate a smooth, vibration-free Cubic Bezier trajectory with minimum-jerk timing."""
    dx = float(end.x) - float(start.x)
    dy = float(end.y) - float(start.y)
    distance = math.hypot(dx, dy)

    if distance < 1.0:
        return [SampledPoint(float(end.x), float(end.y), 0.0)]

    rand = rng if rng is not None else random.Random()
    duration = fitts_duration(distance, target_width=target_width)

    # Unit tangent (ux, uy) and unit normal (nx, ny) for smooth lateral arc.
    ux = dx / distance
    uy = dy / distance
    nx = -uy
    ny = ux

    side = rand.choice((-1.0, 1.0))
    max_offset = min(distance * 0.18, 85.0)

    # Two asymmetric control points along the chord on the same arc side.
    t1 = rand.uniform(0.20, 0.40)
    t2 = rand.uniform(0.60, 0.85)
    offset1 = side * rand.uniform(0.35, 1.00) * max_offset
    offset2 = side * rand.uniform(0.15, 0.75) * max_offset

    p1 = Point2D(
        start.x + dx * t1 + nx * offset1,
        start.y + dy * t1 + ny * offset1,
    )
    p2 = Point2D(
        start.x + dx * t2 + nx * offset2,
        start.y + dy * t2 + ny * offset2,
    )

    freq = max(1.0, float(frequency_hz))
    steps = max(2, int(math.ceil(duration * freq)))
    timestamps = np.linspace(0.0, duration, steps + 1)

    points: list[SampledPoint] = []
    for raw_t in timestamps[:-1]:
        t = float(raw_t)
        u = minimum_jerk(t / duration)
        m = 1.0 - u
        m2 = m * m
        u2 = u * u

        bx = (m2 * m) * start.x + 3.0 * m2 * u * p1.x + 3.0 * m * u2 * p2.x + (u2 * u) * end.x
        by = (m2 * m) * start.y + 3.0 * m2 * u * p1.y + 3.0 * m * u2 * p2.y + (u2 * u) * end.y
        points.append(SampledPoint(bx, by, t))

    points.append(SampledPoint(float(end.x), float(end.y), float(duration)))
    return points
