"""轻量统计工具：McNemar 与 bootstrap，不引入 SciPy 依赖。"""

from __future__ import annotations

import math
import random


def mcnemar_test(pairs: list[tuple[bool, bool]]) -> dict:
    """配对二值 McNemar 检验；discordant <= 25 时使用精确二项检验。"""
    first_only = sum(1 for first, second in pairs if first and not second)
    second_only = sum(1 for first, second in pairs if second and not first)
    discordant = first_only + second_only
    if discordant == 0:
        return {
            "first_only": 0,
            "second_only": 0,
            "statistic": 0.0,
            "p_value": 1.0,
            "method": "none",
        }
    if discordant <= 25:
        tail = min(first_only, second_only)
        probability = sum(
            math.comb(discordant, index) for index in range(tail + 1)
        ) / (2**discordant)
        return {
            "first_only": first_only,
            "second_only": second_only,
            "statistic": None,
            "p_value": min(1.0, 2 * probability),
            "method": "exact_binomial",
        }

    statistic = ((abs(first_only - second_only) - 1) ** 2) / discordant
    p_value = math.erfc(math.sqrt(statistic / 2.0))
    return {
        "first_only": first_only,
        "second_only": second_only,
        "statistic": statistic,
        "p_value": p_value,
        "method": "chi_square_continuity",
    }


def bootstrap_mean_ci(
    values: list[float],
    *,
    iterations: int = 1000,
    confidence: float = 0.95,
    seed: int = 20261025,
) -> tuple[float | None, float | None]:
    """对均值做 percentile bootstrap，返回双侧置信区间。"""
    if not values:
        return None, None
    if len(values) == 1:
        return float(values[0]), float(values[0])
    rng = random.Random(seed)
    size = len(values)
    means = []
    for _ in range(iterations):
        sample = [values[rng.randrange(size)] for _ in range(size)]
        means.append(sum(sample) / size)
    means.sort()
    alpha = (1 - confidence) / 2
    lower_index = max(0, min(len(means) - 1, int(alpha * len(means))))
    upper_index = max(
        0, min(len(means) - 1, int((1 - alpha) * len(means)) - 1)
    )
    return means[lower_index], means[upper_index]
