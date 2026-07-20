"""Viterbi DP over the canton candidate graph.

State: candidate index chosen for canton i. Layer i has k_i states. Transition
cost from state (i, a) to (i+1, b) is the cached brouter cost of routing
between candidate a of canton i and candidate b of canton i+1.
"""
from __future__ import annotations

import math


def solve(cantons: list[dict], legs: list[dict]) -> tuple[list[int], list[list[float]]]:
    """Returns (path, dp) where path[i] is the chosen candidate index for cantons[i]."""
    n = len(cantons)
    assert len(legs) == n - 1

    INF = math.inf
    dp = [[INF] * len(c["candidates"]) for c in cantons]
    back = [[-1] * len(c["candidates"]) for c in cantons]
    for a in range(len(cantons[0]["candidates"])):
        dp[0][a] = 0

    for i, leg in enumerate(legs):
        matrix = leg["matrix"]
        for b in range(len(matrix[0])):
            best, best_a = INF, -1
            for a in range(len(matrix)):
                cell = matrix[a][b]
                if "cost" not in cell or dp[i][a] == INF:
                    continue
                total = dp[i][a] + cell["cost"]
                if total < best:
                    best, best_a = total, a
            dp[i + 1][b] = best
            back[i + 1][b] = best_a

    last = min(range(len(dp[-1])), key=lambda b: dp[-1][b])
    path = [last]
    for i in range(n - 1, 0, -1):
        path.append(back[i][path[-1]])
    path.reverse()
    return path, dp
