from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from app.core.timeutils import to_ist
from app.models.enums import SentimentLabel
from app.schemas.entities import DailySentiment, SentimentTimeline

Row = tuple[datetime, float, SentimentLabel, float, float | None]  # published, weight, label, confidence, score


def build_timeline(
    rows: Sequence[Row], *, subject_type: str, subject: str, window_days: int, min_relevance: float
) -> SentimentTimeline:
    """Relevance-weighted sentiment summary. Describes what the news said, not what prices did."""
    weight_sum = score_sum = 0.0
    conf_sum = 0.0
    labels = {label: 0 for label in SentimentLabel}
    per_day: dict[str, list[tuple[float, float]]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    scored = 0
    for published, weight, label, confidence, score in rows:
        day = to_ist(published).date().isoformat()
        counts[day] += 1
        labels[label] += 1
        conf_sum += confidence
        if score is not None:
            scored += 1
            weight_sum += weight
            score_sum += weight * score
            per_day[day].append((weight, score))

    def day_avg(items: list[tuple[float, float]]) -> float | None:
        total = sum(w for w, _ in items)
        return round(sum(w * s for w, s in items) / total, 1) if total else None

    published_times = [r[0] for r in rows]
    return SentimentTimeline(
        subject_type=subject_type,  # type: ignore[arg-type]
        subject=subject,
        window_days=window_days,
        min_relevance=min_relevance,
        article_count=len(rows),
        scored_article_count=scored,
        weighted_avg_sentiment_score=round(score_sum / weight_sum, 1) if weight_sum else None,
        avg_confidence=round(conf_sum / len(rows), 3) if rows else None,
        label_counts=labels,
        daily=[DailySentiment(date=d, article_count=counts[d], avg_sentiment_score=day_avg(per_day.get(d, [])))
               for d in sorted(counts)],
        first_article_at=min(published_times) if published_times else None,
        last_article_at=max(published_times) if published_times else None,
    )
