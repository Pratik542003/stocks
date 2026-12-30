"""Seed sectors, indices, news sources and starter companies (idempotent).

Run from the backend directory after `alembic upgrade head`:
    python -m scripts.seed_reference_data
"""

import asyncio

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.seed import seed_reference_data
from app.database.session import create_engine, create_session_factory, session_scope


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=False)
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async for session in session_scope(factory):
            created = await seed_reference_data(session)
        print("Seed complete:", created)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
