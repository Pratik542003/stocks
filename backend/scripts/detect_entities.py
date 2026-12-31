"""Detect tracked companies and sectors, from the command line.

    python -m scripts.detect_entities --title "Larsen & Toubro secures new orders"
    python -m scripts.detect_entities --title "Lt Governor inaugurates metro line"   # shows the rejection
    python -m scripts.detect_entities                  # stored articles not yet analysed
    python -m scripts.detect_entities --limit 100

Set ENTITY_NER_BACKEND=none and ENTITY_SEMANTIC_BACKEND=none for fast dictionary-only detection.
"""

import argparse
import asyncio
import json
from dataclasses import asdict

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.entity_detection.service import EntityService


def _plain(value):  # enums -> their values, for readable JSON
    return getattr(value, "value", value)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--title", help="analyse this text instead of stored articles")
    parser.add_argument("--summary", help="optional summary for --title")
    parser.add_argument("--limit", type=int, help="max stored articles to analyse")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    engine = create_engine(settings)
    service = EntityService(settings)
    try:
        async for session in session_scope(create_session_factory(engine)):
            if args.title:
                result, detector = await service.detect_text(session, args.title, args.summary)
                print("detector:", detector.version)
                print(json.dumps(asdict(result), indent=2, default=_plain))
            else:
                print(json.dumps(asdict(await service.analyze_pending(session, limit=args.limit)), indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
