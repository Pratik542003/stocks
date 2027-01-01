"""Evaluate alert rules once, from the command line.

    python -m scripts.run_alerts

Creates events for news that matches active rules and delivers them (Telegram, email, WebSocket).
Safe to repeat: the same news never notifies the same rule twice. Needs analysed news
(scripts.assess_impact). Telegram and email are skipped, with a reason, when not configured.
"""

import asyncio
import json
from dataclasses import asdict

import httpx

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.redis import create_redis
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.notifications.channels import EmailChannel, TelegramChannel, WebSocketChannel
from app.services.notifications.hub import MarketHub
from app.services.notifications.service import AlertService


async def main() -> None:
    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    engine = create_engine(settings)
    redis = await create_redis(settings)
    hub = MarketHub(settings.ws_max_connections, redis)  # publish only, no local subscribers
    async with httpx.AsyncClient(timeout=settings.notification_timeout_seconds) as http:
        service = AlertService(
            settings,
            hub,
            {
                "telegram": TelegramChannel(
                    settings.telegram_bot_token,
                    client=http,
                    timeout=settings.notification_timeout_seconds,
                ),  # fmt: skip
                "email": EmailChannel(settings),
                "websocket": WebSocketChannel(hub),
            },
        )
        try:
            async for session in session_scope(create_session_factory(engine)):
                print(json.dumps(asdict(await service.analyze_pending(session)), indent=2))
        finally:
            if redis is not None:
                await redis.aclose()
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
