"""Meta WhatsApp Cloud API (Graph API v21.0+) adapter."""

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
from omni_care_notify.core.phone import to_meta_whatsapp_number

logger = logging.getLogger(__name__)


class WhatsAppCloudAdapter(NotificationChannel):
    """Production Meta WhatsApp Cloud API adapter supporting Utility templates & 24h replies."""

    channel_name = "whatsapp"

    def __init__(
        self,
        phone_number_id: str,
        access_token: str,
        api_version: str = "v21.0",
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.phone_number_id = phone_number_id
        self.access_token = access_token
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    @property
    def endpoint_url(self) -> str:
        return f"https://graph.facebook.com/{self.api_version}/{self.phone_number_id}/messages"

    @staticmethod
    def build_template_payload(message: TemplateMessage) -> dict[str, Any]:
        """Build a Graph API v21.0+ compliant Utility Template JSON body."""
        components: list[dict[str, Any]] = []
        if message.body_params:
            components.append(
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": str(param)} for param in message.body_params
                    ],
                }
            )
        for button in message.quick_reply_buttons:
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": str(button.index),
                    "parameters": [{"type": "payload", "payload": button.payload}],
                }
            )

        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_meta_whatsapp_number(message.to_phone_e164),
            "type": "template",
            "template": {
                "name": message.template_name,
                "language": {"code": message.language_code},
                "components": components,
            },
        }

    @staticmethod
    def build_text_payload(message: TextMessage) -> dict[str, Any]:
        """Build a Graph API v21.0+ free-form text payload (24h customer service window)."""
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_meta_whatsapp_number(message.to_phone_e164),
            "type": "text",
            "text": {
                "preview_url": False,
                "body": message.body,
            },
        }

    async def _post_payload(
        self,
        payload: dict[str, Any],
        rendered_preview: str,
    ) -> ChannelSendResult:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    self.endpoint_url, json=payload, headers=headers
                )
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(
                        self.endpoint_url, json=payload, headers=headers
                    )
        except httpx.HTTPError as exc:
            logger.warning("Meta Cloud API network error: %s", exc)
            return ChannelSendResult(
                success=False,
                channel=self.channel_name,
                provider_message_id=None,
                delivery_status="FAILED",
                error_detail=f"Network error calling Meta Cloud API: {exc}",
                rendered_preview=rendered_preview,
            )

        if 200 <= response.status_code < 300:
            data = response.json()
            messages = data.get("messages", [])
            provider_id = messages[0].get("id") if messages else None
            return ChannelSendResult(
                success=True,
                channel=self.channel_name,
                provider_message_id=provider_id,
                delivery_status="SENT",
                rendered_preview=rendered_preview,
            )

        error_text = response.text[:500]
        logger.error(
            "Meta Cloud API returned HTTP %s: %s",
            response.status_code,
            error_text,
        )
        return ChannelSendResult(
            success=False,
            channel=self.channel_name,
            provider_message_id=None,
            delivery_status="FAILED",
            error_detail=f"Meta HTTP {response.status_code}: {error_text}",
            rendered_preview=rendered_preview,
        )

    async def send_template(self, message: TemplateMessage) -> ChannelSendResult:
        payload = self.build_template_payload(message)
        return await self._post_payload(payload, rendered_preview=message.fallback_text)

    async def send_text(self, message: TextMessage) -> ChannelSendResult:
        payload = self.build_text_payload(message)
        return await self._post_payload(payload, rendered_preview=message.body)
