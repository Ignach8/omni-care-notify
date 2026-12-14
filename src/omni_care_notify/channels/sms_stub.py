"""Pluggable SMS fallback adapter stub (ready for Twilio / AWS SNS integration)."""

from __future__ import annotations

import hashlib
import logging

from omni_care_notify.channels.base import (
    ChannelSendResult,
    NotificationChannel,
    TemplateMessage,
    TextMessage,
)

logger = logging.getLogger(__name__)


class SmsStubAdapter(NotificationChannel):
    """Stub SMS fallback adapter for urgent home-visit notifications if WhatsApp fails.

    Replace `_dispatch_sms` with Twilio Messages API or AWS SNS Publish when enabling live SMS.
    """

    channel_name = "sms"

    def __init__(self, provider_label: str = "sms_stub") -> None:
        self.provider_label = provider_label

    async def _dispatch_sms(self, phone_e164: str, text: str) -> ChannelSendResult:
        digest = hashlib.sha256(f"{phone_e164}:{text}".encode()).hexdigest()[:14]
        provider_id = f"sms.stub.{digest}"
        logger.info(
            "[SMS STUB:%s] to=%s id=%s text=%s",
            self.provider_label,
            phone_e164,
            provider_id,
            text,
        )
        return ChannelSendResult(
            success=True,
            channel=self.channel_name,
            provider_message_id=provider_id,
            delivery_status="QUEUED_SMS_STUB",
            rendered_preview=text,
        )

    async def send_template(self, message: TemplateMessage) -> ChannelSendResult:
        return await self._dispatch_sms(message.to_phone_e164, message.fallback_text)

    async def send_text(self, message: TextMessage) -> ChannelSendResult:
        return await self._dispatch_sms(message.to_phone_e164, message.body)
