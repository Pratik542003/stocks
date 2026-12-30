"""Run sentiment analysis from the command line.

Examples (run from the backend directory):
    python -m scripts.analyze_sentiment --text "TCS reports record profit" --text "Sensex plunges 800 points"
    python -m scripts.analyze_sentiment --text "Infosys wins large deal" --explain
    python -m scripts.analyze_sentiment                  # analyse stored articles lacking sentiment
    python -m scripts.analyze_sentiment --limit 50
    python -m scripts.analyze_sentiment --rescore        # recompute scores (recency decays); no model needed

Set SENTIMENT_BACKEND=lexicon to skip FinBERT (the baseline is much less accurate).
"""

import argparse
import asyncio
import json
from dataclasses import asdict

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.sentiment.engine import SentimentEngine
from app.services.sentiment.scoring import ScoreConfig
from app.services.sentiment.service import SentimentService


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--text", action="append", help="classify this text (repeatable); no database")
    parser.add_argument("--explain", action="store_true", help="with --text: show influential words")
    parser.add_argument("--limit", type=int, help="max stored articles to analyse")
    parser.add_argument("--rescore", action="store_true", help="recompute scores for stored results")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings.log_level, json_logs=False)
    engine = SentimentEngine(settings)

    if args.text:
        descriptor = await engine.describe()
        print(f"model: {descriptor.name} ({descriptor.version}) backend={descriptor.backend}")
        for text, pred in zip(
            args.text, await engine.predict(args.text, explain=args.explain), strict=True
        ):
            print(json.dumps({"text": text, **{k: v for k, v in asdict(pred).items()
                                                 if k != "top_words"},
                              "top_words": [asdict(w) for w in pred.top_words]}, indent=2,
                             default=str))  # fmt: skip
        return

    db = create_engine(settings)
    service = SentimentService(settings, engine, ScoreConfig.from_overrides(settings.score_config))
    try:
        async for session in session_scope(create_session_factory(db)):
            if args.rescore:
                print("rescored:", await service.rescore(session, limit=args.limit))
            else:
                print(json.dumps(asdict(await service.analyze_pending(session, limit=args.limit)),
                                 indent=2))  # fmt: skip
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
