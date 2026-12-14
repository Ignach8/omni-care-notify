"""Abstract NotificationChannel interface and immutable message DTOs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class QuickReplyButton:
    """Quick Reply button payload attached to a Meta Utility template."""

    index: int
    payload: str
    label: str


@dataclass(frozen=True)
class TemplateMessage:
    """Structured template notification (WhatsApp Utility Template + plain-text fallback)."""

    to_phone_e164: str
    template_name: str
    language_code: str
    body_params: list[str]
    fallback_text: str
    quick_reply_buttons: list[QuickReplyButton] = field(default_factory=list)
    telegram_chat_id: str | None = None


@dataclass(frozen=True)
class TextMessage:
    """Free-form text message (e.g., inside Meta's 24-hour customer service window)."""

    to_phone_e164: str
    body: str
    telegram_chat_id: str | None = None


@dataclass(frozen=True)
class ChannelSendResult:
    """Normalized delivery outcome returned by every NotificationChannel."""

    success: bool
    channel: str
    provider_message_id: str | None
    delivery_status: str
    error_detail: str | None = None
    rendered_preview: str | None = None


class NotificationChannel(ABC):
    """Abstract contract for all outbound notification adapters."""

    channel_name: str = "abstract"

    @abstractmethod
    async def send_template(self, message: TemplateMessage) -> ChannelSendResult:
        """Send an approved structured template message."""

    @abstractmethod
    async def send_text(self, message: TextMessage) -> ChannelSendResult:
        """Send a free-form text message (within an active service window or fallback channel)."""
