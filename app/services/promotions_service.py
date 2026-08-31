"""app/services/promotions_service.py

Admin-controlled Promotions & Special Offers text configuration.

Architecture:
  - PromotionsSettings table stores a single row (id=1 — singleton pattern).
  - When the row exists with non-empty text, get_text() returns this custom content.
  - When no row exists (default / after reset), get_text() returns the canonical
    DEFAULT_PROMOTIONS_TEXT.
  - Every update and reset records an AuditLog entry for security and traceability.

Invariants:
  - Input text must not be empty or whitespace-only.
  - Input text must not exceed MAX_PROMOTIONS_TEXT_LENGTH (3500 chars).
  - Failed persistence does not emit an AuditLog entry.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from ..models import AuditLog, PromotionsSettings

DEFAULT_PROMOTIONS_TEXT = (
    "🏷️ Special Offers & Promotions\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "✨ Best Deals available today in SubZone:\n\n"
    "• Magic Pattern Starter 1 Year\n"
    "• Warp Build & Mobbin Team 1 Year\n"
    "• CapCut Pro & Gemini Pro\n\n"
    "Browse our catalog for competitive pricing and instant delivery!"
)

MAX_PROMOTIONS_TEXT_LENGTH = 3500


class PromotionsService:
    """Read/write global admin promotions configuration."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_text(self) -> str:
        """Return the active promotions text (custom if configured, else canonical default)."""
        row = self.db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
        if row is not None and row.text and row.text.strip():
            return row.text
        return DEFAULT_PROMOTIONS_TEXT

    def is_customized(self) -> bool:
        """Return True if a custom override exists, False if using canonical default."""
        row = self.db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
        return bool(row is not None and row.text and row.text.strip())

    def update_text(self, text: str, admin_user_id: int | None = None) -> str:
        """Validate and persist the custom promotions text, recording an AuditLog entry."""
        clean = text.strip()
        if not clean:
            raise ValueError("Promotions text cannot be empty or whitespace only.")
        if len(clean) > MAX_PROMOTIONS_TEXT_LENGTH:
            raise ValueError(f"Promotions text exceeds maximum length of {MAX_PROMOTIONS_TEXT_LENGTH} characters.")

        admin_str = str(admin_user_id) if admin_user_id is not None else "system"
        now = datetime.now(UTC)

        row = self.db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
        old_state = f"len:{len(row.text)}" if (row and row.text) else "default"

        if row is None:
            row = PromotionsSettings(
                id=PromotionsSettings.SINGLETON_ID,
                text=clean,
                updated_at=now,
                updated_by=admin_str,
            )
            self.db.add(row)
        else:
            row.text = clean
            row.updated_at = now
            row.updated_by = admin_str

        self.db.add(
            AuditLog(
                order_id=None,
                actor_type="admin",
                actor_id=admin_str,
                event_type="PROMOTIONS_TEXT_UPDATED",
                from_state=old_state,
                to_state=f"len:{len(clean)}",
                details={"text_length": len(clean), "customized": True},
            )
        )
        self.db.commit()
        return clean

    def reset_text(self, admin_user_id: int | None = None) -> None:
        """Remove custom override and revert to canonical default, recording an AuditLog entry."""
        admin_str = str(admin_user_id) if admin_user_id is not None else "system"
        row = self.db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
        if row is not None:
            old_len = len(row.text) if row.text else 0
            self.db.add(
                AuditLog(
                    order_id=None,
                    actor_type="admin",
                    actor_id=admin_str,
                    event_type="PROMOTIONS_TEXT_RESET",
                    from_state=f"len:{old_len}",
                    to_state="default",
                    details={"action": "reset_to_default"},
                )
            )
            self.db.delete(row)
            self.db.commit()
