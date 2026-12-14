"""Channel resolution factory supporting live Meta Cloud API, mock mode, and fallbacks."""

from __future__ import annotations

from omni_care_notify.channels.base import NotificationChannel
from omni_care_notify.channels.mock import MockChannelAdapter
from omni_care_notify.channels.sms_stub import SmsStubAdapter
from omni_care_notify.channels.telegram_fallback import TelegramFallbackAdapter
from omni_care_notify.channels.whatsapp_cloud import WhatsAppCloudAdapter
from omni_care_notify.config import Settings
from omni_care_notify.core.security import SecretBox
from omni_care_notify.db.models import ChannelType, PatientContact, Tenant


class ChannelFactory:
    """Build ordered primary + fallback NotificationChannel chains per tenant & contact."""

    def __init__(self, settings: Settings, secret_box: SecretBox) -> None:
        self.settings = settings
        self.secret_box = secret_box

    def build_chain(
        self,
        tenant: Tenant,
        contact: PatientContact,
        *,
        allow_fallback: bool = True,
    ) -> list[NotificationChannel]:
        """Return ordered channels to attempt for outbound delivery."""
        preferred = contact.preferred_channel or ChannelType.WHATSAPP.value

        if self.settings.channel_mode == "mock":
            return [MockChannelAdapter(channel_name=preferred)]

        channels: list[NotificationChannel] = []
        wa_adapter = self._build_whatsapp_live(tenant)
        tg_adapter = TelegramFallbackAdapter(bot_token=self.settings.telegram_bot_token)
        sms_adapter = SmsStubAdapter()

        if preferred == ChannelType.WHATSAPP.value:
            if wa_adapter is not None:
                channels.append(wa_adapter)
        elif preferred == ChannelType.TELEGRAM.value:
            channels.append(tg_adapter)
        elif preferred == ChannelType.SMS.value:
            channels.append(sms_adapter)

        if allow_fallback and self.settings.enable_fallback_channels:
            if (
                preferred != ChannelType.TELEGRAM.value
                and self.settings.telegram_bot_token
                and contact.telegram_chat_id
            ):
                channels.append(tg_adapter)
            if preferred != ChannelType.SMS.value:
                channels.append(sms_adapter)

        if not channels:
            channels.append(sms_adapter)
        return channels

    def _build_whatsapp_live(self, tenant: Tenant) -> WhatsAppCloudAdapter | None:
        if not tenant.whatsapp_phone_number_id or not tenant.whatsapp_access_token_encrypted:
            return None
        access_token = self.secret_box.decrypt(tenant.whatsapp_access_token_encrypted)
        return WhatsAppCloudAdapter(
            phone_number_id=tenant.whatsapp_phone_number_id,
            access_token=access_token,
            api_version=self.settings.meta_graph_api_version,
        )
