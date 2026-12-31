"""Classify events and assess impact from the command line.

    python -m scripts.assess_impact --title "RBI announces repo rate reduction of 25 bps"
    python -m scripts.assess_impact --title "Brent crude surges 4%" --summary "Supply fears mount." --source rss-markets
    python -m scripts.assess_impact                # stored articles: classify events, then assess impact

Set ENTITY_SEMANTIC_BACKEND=none for rules-only event classification (fast, no model download).
"""

import argparse
import asyncio
import json
from dataclasses import asdict

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.entity_detection.service import EntityService
from app.services.impact.engine import ImpactConfig
from app.services.impact.service import EventService, ImpactService
from app.services.sentiment.engine import SentimentEngine


def _plain(value):  # enums -> values for readable JSON
    return getattr(value, "value", value)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--title", help="analyse this headline instead of stored articles")
    parser.add_argument("--summary")
    parser.add_argument("--source", help="source slug, e.g. rbi, sebi, fed")
    parser.add_argument("--credibility", type=float, default=0.7)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--redo", action="store_true", help="re-assess recent articles already assessed (after sentiment/entities changed)")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    engine = create_engine(settings)
    entities = EntityService(settings)
    events = EventService(settings, entities.embedder)
    impact = ImpactService(settings, ImpactConfig.from_overrides(settings.impact_config),
                           events=events, entities=entities, sentiment=SentimentEngine(settings))  # fmt: skip
    try:
        async for session in session_scope(create_session_factory(engine)):
            if args.title:
                found, _, analysis, tone = await impact.analyze_text(
                    session, args.title, args.summary, args.source, args.credibility
                )
                print("tone:", tone[0].value if tone[0] else None, tone[1])
                print("events:", json.dumps([asdict(f) for f in found], indent=1, default=_plain))
                print("overall:", analysis.overall_level.value, "| notes:", analysis.notes)
                print("tone note:", analysis.tone_note)
                for a in analysis.assessments[:15]:
                    print(f"  {a.ticker or a.sector:22} {a.direction.value:8} {a.level.value:10} sev={a.severity:.2f} "
                          f"conf={a.confidence} {a.horizon.value:10} [{a.relation}]  {a.reasoning[:90]}")  # fmt: skip
            else:
                print(json.dumps(asdict(await events.analyze_pending(session, limit=args.limit)), indent=2))
                print(json.dumps(asdict(await impact.analyze_pending(session, limit=args.limit, redo=args.redo)), indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
