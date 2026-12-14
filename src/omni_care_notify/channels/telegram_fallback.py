"""Pluggable Telegram Bot API fallback adapter."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from omni_care_notify.channels.base import (
    ChannelSendResult,
    NotificationChannel,
    TemplateMessage,
    TextMessage,
)

logger = logging.getLogger(__name__)


class TelegramFallbackAdapter(NotificationChannel):
    """Telegram Bot API adapter usable as preferred channel or WhatsApp fallback."""

    channel_name = "telegram"

    def __init__(
        self,
        bot_token: str | None,
        timeout_seconds: float = 8.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.bot_token = bot_token
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    async def _send_telegram(
        self,
        chat_id: str | None,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        if not self.bot_token or not chat_id:
            return ChannelSendResult(
                success=False,
                channel=self.channel_name,
                provider_message_id=None,
                delivery_status="UNCONFIGURED",
                error_detail="Telegram bot token or contact telegram_chat_id is not configured.",
                rendered_preview=text,
            )

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            if self._http_client is not None:
                response = await self._http_client.post(url, json=payload)
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(url, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("Telegram fallback network error: %s", exc)
            return ChannelSendResult(
                success=False,
                channel=self.channel_name,
                provider_message_id=None,
                delivery_status="FAILED",
                error_detail=f"Telegram HTTP error: {exc}",
                rendered_preview=text,
            )

        if 200 <= response.status_code < 300:
            body = response.json()
            msg_id = str(body.get("result", {}).get("message_id", ""))
            return ChannelSendResult(
                success=True,
                channel=self.channel_name,
                provider_message_id=f"tg.{msg_id}" if msg_id else None,
                delivery_status="SENT",
                rendered_preview=text,
            )

        return ChannelSendResult(
            success=False,
            channel=self.channel_name,
            provider_message_id=None,
            delivery_status="FAILED",
            error_detail=f"Telegram HTTP {response.status_code}: {response.text[:300]}",
            rendered_preview=text,
        )

    async def send_template(self, message: TemplateMessage) -> ChannelSendResult:
        markup: dict[str, Any] | None = None
        if message.quick_reply_buttons:
            markup = {
                "inline_keyboard": [
                    [
                        {"text": btn.label, "callback_data": btn.payload}
                        for btn in message.quick_reply_buttons
                    ]
                ]
            }
        return await self._send_telegram(
            chat_id=message.telegram_chat_id,
            text=message.fallback_text,
            reply_markup=markup,
        )

    async def send_text(self, message: TextMessage) -> ChannelSendResult:
        return await self._send_telegram(chat_id=message.telegram_chat_id, text=message.body)
