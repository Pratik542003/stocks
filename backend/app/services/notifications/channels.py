"""Delivery channels. Each returns a DeliveryResult instead of raising, so one broken channel can
never stop the others; unconfigured channels report `skipped` with the reason."""

import asyncio
import html
import logging
import smtplib
import ssl
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import httpx

from app.core.config import Settings
from app.core.timeutils import to_utc_iso, utc_now
from app.models.enums import AlertChannel, DeliveryStatus
from app.services.notifications.hub import MarketHub
from app.services.notifications.types import DeliveryResult, Notification

logger = logging.getLogger(__name__)

TELEGRAM_LIMIT = 4000  # the API allows 4096 characters
RETRY_AFTER_CAP_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class Recipient:
    user_id: int
    email: str
    telegram_chat_id: str | None


class Channel(Protocol):
    name: str

    async def send(self, to: Recipient, notification: Notification) -> DeliveryResult: ...


def _one_line(text: str, limit: int = 200) -> str:
    """Header values must not contain line breaks (header injection)."""
    return " ".join(text.split())[:limit]


class TelegramChannel:
    name = AlertChannel.TELEGRAM.value

    def __init__(
        self,
        token: str | None,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
        retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.token = token
        self.client = client
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep

    def _text(self, n: Notification) -> str:
        parts = [
            f"<b>{html.escape(n.title[:300], quote=False)}</b>",
            html.escape(n.body, quote=False),
        ]
        if n.url:
            parts.append(html.escape(n.url, quote=False))
        text = "\n\n".join(parts)[:TELEGRAM_LIMIT]
        # Avoid ending a truncated message in the middle of an HTML entity.
        return text[: text.rfind("&")] if text.rfind("&") > text.rfind(";") else text

    async def send(self, to: Recipient, notification: Notification) -> DeliveryResult:
        if not self.token:
            return DeliveryResult(
                self.name, DeliveryStatus.SKIPPED, "TELEGRAM_BOT_TOKEN is not configured", 0
            )
        if not to.telegram_chat_id:
            return DeliveryResult(
                self.name, DeliveryStatus.SKIPPED, "no Telegram chat id saved on the account", 0
            )
        body = {
            "chat_id": to.telegram_chat_id, "text": self._text(notification), "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }  # fmt: skip
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        owns = self.client is None
        client = self.client or httpx.AsyncClient(timeout=self.timeout)
        last = "unknown error"
        attempts = 0
        try:
            for attempts in range(1, self.retries + 2):
                try:
                    resp = await client.post(url, json=body, timeout=self.timeout)
                except httpx.HTTPError as exc:
                    last = f"network error ({type(exc).__name__})"  # never include the URL: it holds the token
                else:
                    if resp.status_code == 200:
                        try:
                            if resp.json().get("ok") is True:
                                return DeliveryResult(
                                    self.name, DeliveryStatus.SENT, None, attempts
                                )
                        except (AttributeError, ValueError):
                            pass
                    error = self._error(resp).replace(self.token, "[redacted]")
                    last = f"Telegram HTTP {resp.status_code}: {error}"
                    if resp.status_code == 429:
                        delay = self._retry_after(resp)
                        if attempts > self.retries or not 0 <= delay <= RETRY_AFTER_CAP_SECONDS:
                            break
                        await self.sleep(delay)
                        continue
                    if resp.status_code < 500:
                        break  # bad chat id, blocked bot, malformed request: retrying cannot help
                if attempts <= self.retries:
                    await self.sleep(min(2.0**attempts, RETRY_AFTER_CAP_SECONDS))
        finally:
            if owns:
                await client.aclose()
        return DeliveryResult(self.name, DeliveryStatus.FAILED, last[:290], attempts)

    @staticmethod
    def _error(resp: httpx.Response) -> str:
        try:
            return str(resp.json().get("description", ""))
        except (ValueError, AttributeError):
            return ""

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float:
        try:
            return float(resp.json().get("parameters", {}).get("retry_after", 1))
        except (ValueError, TypeError, AttributeError):
            return 1.0


class EmailChannel:
    name = AlertChannel.EMAIL.value

    def __init__(
        self, settings: Settings, *, smtp_factory: Callable[[], smtplib.SMTP] | None = None
    ) -> None:
        self.settings = settings
        self._smtp_factory = smtp_factory

    def _message(self, to: Recipient, n: Notification) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = _one_line(f"[Stock Intel] {n.title}")
        msg["From"] = _one_line(self.settings.smtp_from or "")
        msg["To"] = _one_line(to.email, 320)
        body = n.body + (f"\n\n{n.url}" if n.url else "")
        msg.set_content(body + "\n\n--\nYou receive this because of an alert rule you created.")
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self.settings
        smtp = self._smtp_factory() if self._smtp_factory else smtplib.SMTP(
            s.smtp_host, s.smtp_port, timeout=s.notification_timeout_seconds
        )  # fmt: skip
        with smtp:
            if s.smtp_starttls and not self._smtp_factory:
                smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password)
            smtp.send_message(msg)

    async def send(self, to: Recipient, notification: Notification) -> DeliveryResult:
        s = self.settings
        if not (s.smtp_host and s.smtp_from) and not self._smtp_factory:
            return DeliveryResult(
                self.name, DeliveryStatus.SKIPPED, "SMTP_HOST / SMTP_FROM are not configured", 0
            )
        msg = self._message(to, notification)
        last = ""
        for attempt in (1, 2):
            try:
                await asyncio.to_thread(self._send_sync, msg)
                return DeliveryResult(self.name, DeliveryStatus.SENT, None, attempt)
            except smtplib.SMTPRecipientsRefused:
                return DeliveryResult(
                    self.name, DeliveryStatus.FAILED, "recipient address refused", attempt
                )
            except (smtplib.SMTPException, OSError) as exc:
                last = type(
                    exc
                ).__name__  # provider responses can contain private connection details
        return DeliveryResult(self.name, DeliveryStatus.FAILED, last, 2)


class WebSocketChannel:
    name = AlertChannel.WEBSOCKET.value

    def __init__(self, hub: MarketHub) -> None:
        self.hub = hub

    async def send(self, to: Recipient, notification: Notification) -> DeliveryResult:
        message = {
            "type": "alert", "title": notification.title, "body": notification.body,
            "severity": notification.severity, "url": notification.url, "sent_at": to_utc_iso(utc_now()),
            **notification.payload,
        }  # fmt: skip
        reached, relayed = await self.hub.send_to_user(to.user_id, message)
        if reached:
            return DeliveryResult(self.name, DeliveryStatus.SENT, f"{reached} connection(s)")
        if relayed:
            return DeliveryResult(
                self.name, DeliveryStatus.SENT, "relayed to other workers (not confirmed)"
            )
        return DeliveryResult(
            self.name, DeliveryStatus.SKIPPED,
            "no connected client" if notification.payload.get("trigger") == "test"
            else "no connected client; the alert is saved and shown when you connect",
            0,
        )  # fmt: skip
