"""Deterministic zero-cost MockChannelAdapter for local dev and automated CI."""

from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass

from omni_care_notify.channels.base import (
    ChannelSendResult,
    NotificationChannel,
    TemplateMessage,
    TextMessage,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MockOutboxEntry:
    """In-memory record of a message dispatched by MockChannelAdapter."""

    provider_message_id: str
    channel: str
    to_phone_e164: str
    kind: str
    template_name: str | None
    body_params: list[str]
    quick_reply_payloads: list[str]
    rendered_text: str


class MockOutboxStore:
    """Thread-safe in-memory ledger of mock notifications."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[MockOutboxEntry] = []
        self._counter = 0

    def record(
        self,
        *,
        channel: str,
        to_phone_e164: str,
        kind: str,
        template_name: str | None,
        body_params: list[str],
        quick_reply_payloads: list[str],
        rendered_text: str,
    ) -> MockOutboxEntry:
        with self._lock:
            self._counter += 1
            seed = f"{self._counter}:{to_phone_e164}:{template_name}:{rendered_text}"
            digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
            entry = MockOutboxEntry(
                provider_message_id=f"wamid.mock.{digest}",
                channel=channel,
                to_phone_e164=to_phone_e164,
                kind=kind,
                template_name=template_name,
                body_params=list(body_params),
                quick_reply_payloads=list(quick_reply_payloads),
                rendered_text=rendered_text,
            )
            self._entries.append(entry)
            return entry

    def list_entries(self) -> list[MockOutboxEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._counter = 0


mock_outbox = MockOutboxStore()


class MockChannelAdapter(NotificationChannel):
    """Deterministic zero-cost channel adapter logging to console and in-memory outbox."""

    def __init__(
        self,
        channel_name: str = "whatsapp",
        store: MockOutboxStore | None = None,
    ) -> None:
        self.channel_name = channel_name
        self._store = store or mock_outbox

    async def send_template(self, message: TemplateMessage) -> ChannelSendResult:
        entry = self._store.record(
            channel=self.channel_name,
            to_phone_e164=message.to_phone_e164,
            kind="template",
            template_name=message.template_name,
            body_params=message.body_params,
            quick_reply_payloads=[btn.payload for btn in message.quick_reply_buttons],
            rendered_text=message.fallback_text,
        )
        logger.info(
            "[MOCK %s] template=%s to=%s id=%s buttons=%s text=%s",
            self.channel_name.upper(),
            message.template_name,
            message.to_phone_e164,
            entry.provider_message_id,
            entry.quick_reply_payloads,
            message.fallback_text,
        )
        return ChannelSendResult(
            success=True,
            channel=self.channel_name,
            provider_message_id=entry.provider_message_id,
            delivery_status="SENT_MOCK",
            rendered_preview=message.fallback_text,
        )

    async def send_text(self, message: TextMessage) -> ChannelSendResult:
        entry = self._store.record(
            channel=self.channel_name,
            to_phone_e164=message.to_phone_e164,
            kind="text",
            template_name=None,
            body_params=[],
            quick_reply_payloads=[],
            rendered_text=message.body,
        )
        logger.info(
            "[MOCK %s] text to=%s id=%s body=%s",
            self.channel_name.upper(),
            message.to_phone_e164,
            entry.provider_message_id,
            message.body,
        )
        return ChannelSendResult(
            success=True,
            channel=self.channel_name,
            provider_message_id=entry.provider_message_id,
            delivery_status="SENT_MOCK",
            rendered_preview=message.body,
        )
