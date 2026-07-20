"""Farthest-first sampling used to pick well-distributed candidate waypoints."""
from __future__ import annotations

from .common import haversine_km


def farthest_first(seed: tuple[float, float], pool: list[tuple], k: int) -> list[int]:
    """Indices of k items from pool (lon, lat, ...), spread out from `seed` and each other."""
    chosen: list[int] = []
    min_d = [haversine_km(seed, p[:2]) for p in pool]
    for _ in range(k):
        if not min_d:
            break
        i = max(range(len(pool)), key=lambda i: min_d[i] if i not in chosen else -1)
        chosen.append(i)
        for j, q in enumerate(pool):
            d = haversine_km(pool[i][:2], q[:2])
            if d < min_d[j]:
                min_d[j] = d
    return chosen


def min_haversine_to_track(p: tuple[float, float], track: list) -> float:
    """Min km from p to any coord in track. Brute force; cheap for ~30k coords."""
    return min(haversine_km(p, (c[0], c[1])) for c in track)
