"""Statistics for the backtest. Pure functions, no database access."""

import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(slots=True)
class Observation:
    """One (article, target, horizon) measurement. Returns are in percent."""

    article_id: int
    target: str  # ticker or sector slug
    horizon: str
    basis: str  # next_open | session_close | intraday
    ret: float
    benchmark: float
    sigma: float | None  # typical size (percent) of a move over this horizon, from data BEFORE entry
    direction: int  # +1 bullish, -1 bearish, 0 neutral/mixed
    direction_label: str
    level: str
    level_rank: int
    relation: str
    event_type: str | None
    tone: str | None  # sentiment label of the article, if scored
    headline: str = ""
    news_day: str = ""  # IST date of publication; stocks reacting on the same day are not independent

    @property
    def abnormal(self) -> float:
        return self.ret - self.benchmark


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion; sane for small n and extreme rates."""
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def binomial_two_sided_p(successes: int, n: int) -> float:
    """Exact two-sided p-value for 'the hit rate is really 50%' (a coin flip)."""
    if n <= 0:
        return 1.0

    def log_pmf(i: int) -> float:
        return math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + n * math.log(0.5)

    target = log_pmf(successes)
    total = sum(math.exp(lp) for i in range(n + 1) if (lp := log_pmf(i)) <= target + 1e-9)
    return min(1.0, total)


def _mean(values: Sequence[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def _median(values: Sequence[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def summarise(
    obs: Sequence[Observation],
    *,
    sign_of: Callable[[Observation], int],
    sigma_multiple: float,
    flag_min_rank: int,
    min_sample: int,
    baseline_move_rate: float | None = None,
) -> dict:  # type: ignore[type-arg]
    """Aggregate statistics for one group at one horizon.

    Directional accuracy compares the sign of the ABNORMAL return (stock minus benchmark) with
    the predicted sign; exact zeros are not scored. The headline accuracy, interval and p-value
    count each NEWS DAY once (the average hit rate of everything published that day), because
    stocks reacting to the same news, or to the same market day, are not independent evidence.
    `reliability` also counts news days.
    """
    n = len(obs)
    articles = {o.article_id for o in obs}
    days = {o.news_day or str(o.article_id) for o in obs}
    ar = [o.abnormal for o in obs]
    out: dict = {  # type: ignore[type-arg]
        "observations": n,
        "articles": len(articles),
        "news_days": len(days),
        "avg_return_pct": _mean([o.ret for o in obs]),
        "median_return_pct": _median([o.ret for o in obs]),
        "avg_benchmark_return_pct": _mean([o.benchmark for o in obs]),
        "avg_abnormal_return_pct": _mean(ar),
        "median_abnormal_return_pct": _median(ar),
        "share_positive_abnormal": round(sum(1 for x in ar if x > 0) / n, 4) if n else None,
        "reliability": "sufficient" if len(days) >= min_sample else "insufficient",
        "min_sample": min_sample,
    }

    scored = [(o, sign_of(o)) for o in obs if sign_of(o) != 0 and o.abnormal != 0]
    out["directional_scored"] = len(scored)
    out["directional_hits"] = sum(1 for o, s in scored if _sign(o.abnormal) == s)
    out["directional_accuracy"] = None
    out["accuracy_ci95"] = None
    out["accuracy_p_value"] = None
    out["accuracy_basis"] = "news_days"
    out["avg_signed_abnormal_pct"] = _mean([s * o.abnormal for o, s in scored])
    if scored:
        out["directional_accuracy_observations"] = round(out["directional_hits"] / len(scored), 4)
        per_day: dict[str, list[int]] = defaultdict(list)
        for o, s in scored:
            per_day[o.news_day or str(o.article_id)].append(1 if _sign(o.abnormal) == s else 0)
        n_d = len(per_day)
        rate = statistics.fmean(statistics.fmean(v) for v in per_day.values())
        k_eff = round(rate * n_d)
        lo, hi = wilson_interval(k_eff, n_d)
        out["directional_accuracy"] = round(rate, 4)
        out["accuracy_ci95"] = [round(lo, 4), round(hi, 4)]
        out["accuracy_p_value"] = round(binomial_two_sided_p(k_eff, n_d), 4)
        out["scored_news_days"] = n_d

    # Flagged = a directional call at or above the chosen impact level, with a usable volatility.
    flagged = [
        (o, o.direction) for o in obs
        if o.direction != 0 and o.level_rank >= flag_min_rank and o.sigma  # fmt: skip
    ]
    out["flagged"] = len(flagged)
    out["false_positive_rate"] = None
    if flagged:
        hit = opposite = quiet = 0
        for o, s in flagged:
            threshold = sigma_multiple * (o.sigma or 0.0)
            if abs(o.abnormal) < threshold:
                quiet += 1
            elif _sign(o.abnormal) == s:
                hit += 1
            else:
                opposite += 1
        out["flagged_outcomes"] = {
            "predicted_direction_move": hit,
            "opposite_move": opposite,
            "no_meaningful_move": quiet,
        }
        out["false_positive_rate"] = round((opposite + quiet) / len(flagged), 4)
        if baseline_move_rate is not None:
            # If direction were a coin flip, half of the meaningful moves would go the predicted way.
            out["chance_false_positive_rate"] = round(1 - baseline_move_rate / 2, 4)
    return out


def meaningful_move_rate(obs: Sequence[Observation], sigma_multiple: float) -> float | None:
    """Share of ALL observations (any direction, any level) whose abnormal move is meaningful."""
    judged = [o for o in obs if o.sigma]
    if not judged:
        return None
    return sum(1 for o in judged if abs(o.abnormal) >= sigma_multiple * (o.sigma or 0.0)) / len(judged)
