from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import PaymentMethodsSettings


@dataclass(frozen=True)
class EffectivePaymentMethodsSettings:
    sha7nawy_enabled: bool
    cryptobot_enabled: bool
    sha7nawy_configured: bool
    cryptobot_configured: bool
    cryptobot_master_enabled: bool

    @property
    def sha7nawy_active(self) -> bool:
        return self.sha7nawy_enabled and self.sha7nawy_configured

    @property
    def cryptobot_active(self) -> bool:
        return self.cryptobot_enabled and self.cryptobot_master_enabled and self.cryptobot_configured


class PaymentMethodsSettingsService:
    """Read and update the singleton runtime payment-provider switches."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_singleton(self) -> PaymentMethodsSettings | None:
        return self.db.scalar(
            select(PaymentMethodsSettings).where(
                PaymentMethodsSettings.id == PaymentMethodsSettings.SINGLETON_ID
            )
        )

    def get_effective(self, settings: Settings) -> EffectivePaymentMethodsSettings:
        row = self.get_singleton()
        return EffectivePaymentMethodsSettings(
            sha7nawy_enabled=row.sha7nawy_enabled if row else True,
            # CRYPTOBOT_ENABLED remains a deployment-level master switch.
            cryptobot_enabled=row.cryptobot_enabled if row else settings.cryptobot_enabled,
            sha7nawy_configured=settings.payment_is_configured(),
            cryptobot_configured=settings.cryptobot_is_configured(),
            cryptobot_master_enabled=settings.cryptobot_enabled,
        )

    def is_enabled(self, method: str, settings: Settings) -> bool:
        effective = self.get_effective(settings)
        if method == "cryptobot":
            return effective.cryptobot_active
        if method in {"vf_cash", "or_cash", "et_cash"}:
            return effective.sha7nawy_enabled
        return True

    def update(
        self,
        *,
        settings: Settings,
        updated_by: str,
        sha7nawy_enabled: bool | None = None,
        cryptobot_enabled: bool | None = None,
    ) -> PaymentMethodsSettings:
        row = self.get_singleton()
        if row is None:
            effective = self.get_effective(settings)
            row = PaymentMethodsSettings(
                id=PaymentMethodsSettings.SINGLETON_ID,
                sha7nawy_enabled=effective.sha7nawy_enabled,
                cryptobot_enabled=effective.cryptobot_enabled,
                updated_by=updated_by,
            )
            self.db.add(row)

        if sha7nawy_enabled is not None:
            row.sha7nawy_enabled = sha7nawy_enabled
        if cryptobot_enabled is not None:
            row.cryptobot_enabled = cryptobot_enabled
        row.updated_by = updated_by
        row.updated_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(row)
        return row
