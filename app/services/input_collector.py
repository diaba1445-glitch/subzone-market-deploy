"""Input collection service for team_invite products (Phase 4).

Responsible for:
  - Reading the product input schema from Product.product_metadata
  - Determining which fields are required and their types
  - Local validation of customer-supplied values
  - Tracking collection progress (which field is next)
  - Producing a validated inputs dict ready for supplier submission

This module is deliberately framework-agnostic. It has no dependency on
Telegram, httpx, or any I/O.  All Telegram-specific UX lives in telegram.py.

Security rules (MUST be respected throughout):
  - NEVER log customer input values.
  - NEVER include customer input values in error messages returned to callers.
  - Validation errors describe the FORMAT requirement, not the submitted value.
  - Unknown field types are rejected safely rather than silently passed through.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Known input types
# ---------------------------------------------------------------------------

_TYPE_EMAIL = "email"
_TYPE_STRING = "string"
_KNOWN_TYPES = {_TYPE_EMAIL, _TYPE_STRING}

# Basic email regex: local@domain.tld — not RFC-complete but catches most typos.
_EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Public data structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InputField:
    """A single input field from the provider product schema."""
    name: str
    type: str            # "email" | "string" | future types
    required: bool = True

    def __repr__(self) -> str:
        # Deliberately excludes no value information.
        return f"InputField(name={self.name!r}, type={self.type!r}, required={self.required})"


@dataclass
class ValidationResult:
    ok: bool
    normalized_value: str | None = None
    # Human-readable error describing the FORMAT requirement (never echoes the value).
    error_message: str | None = None


@dataclass
class CollectionProgress:
    """Snapshot of collection state for a given checkout session."""
    # Fields whose values have already been collected and validated.
    collected: dict[str, str] = field(default_factory=dict)
    # The field currently awaiting customer input. None = all done or not started.
    pending_field: InputField | None = None
    # Ordered list of all required fields for the product.
    required_fields: list[InputField] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        """True when all required fields have been collected."""
        return all(f.name in self.collected for f in self.required_fields)

    @property
    def next_field(self) -> InputField | None:
        """Return the next required field that has not yet been collected."""
        for f in self.required_fields:
            if f.name not in self.collected:
                return f
        return None


# ---------------------------------------------------------------------------
# InputCollectorService
# ---------------------------------------------------------------------------

class InputSchemaError(ValueError):
    """Raised when the product input schema is malformed or contains an unknown type.

    This is a configuration/catalog error, not a customer input error.
    Log the schema problem; do not expose raw schema details to the customer.
    """


class InputCollectorService:
    """Service for collecting and validating buyer inputs for team_invite products.

    Usage (in telegram.py):
        svc = InputCollectorService(product)
        schema = svc.get_required_fields()
        if schema:
            # sequential collection loop
            progress = svc.resume_progress(session.collected_inputs, session.pending_input_field)
            field = progress.next_field
            # present prompt to customer ...
            result = svc.validate(field, customer_text)
            if result.ok:
                session.collected_inputs[field.name] = result.normalized_value
                session.pending_input_field = next_field.name if next_field else None
    """

    def __init__(self, product_metadata: dict[str, Any] | None) -> None:
        self._metadata = product_metadata or {}

    # ------------------------------------------------------------------
    # Schema reading
    # ------------------------------------------------------------------

    def get_input_schema(self) -> list[InputField]:
        """Parse and return the full input schema from the product metadata.

        Returns an empty list for CDK products (no inputs required).

        Raises:
            InputSchemaError: if a field has an unknown type or malformed schema.
        """
        supplier_raw: dict[str, Any] = self._metadata.get("supplier_raw") or {}
        raw_inputs: list[Any] = supplier_raw.get("reseller_inputs") or []
        if not isinstance(raw_inputs, list):
            logger.warning(
                "input_collector_bad_schema: reseller_inputs is not a list (type=%s)",
                type(raw_inputs).__name__,
            )
            return []

        result: list[InputField] = []
        for item in raw_inputs:
            if not isinstance(item, dict):
                raise InputSchemaError(
                    f"reseller_inputs entry is not a dict: {type(item).__name__}"
                )
            name = item.get("name")
            if not name or not isinstance(name, str):
                raise InputSchemaError(
                    "reseller_inputs entry missing valid 'name' field"
                )
            field_type = str(item.get("type") or _TYPE_STRING).lower()
            if field_type not in _KNOWN_TYPES:
                raise InputSchemaError(
                    f"Unknown input field type {field_type!r} for field {name!r}. "
                    "Update InputCollectorService to handle this type before enabling "
                    "this product."
                )
            required = bool(item.get("required", True))
            result.append(InputField(name=name, type=field_type, required=required))

        # Log schema structure only (field names, types) — never customer values.
        if result:
            logger.debug(
                "input_collector_schema: fields=%s",
                [(f.name, f.type, f.required) for f in result],
            )
        return result

    def get_required_fields(self) -> list[InputField]:
        """Return only the required input fields."""
        return [f for f in self.get_input_schema() if f.required]

    def is_team_invite(self) -> bool:
        """True if the product requires buyer inputs (team_invite product type)."""
        supplier_raw = self._metadata.get("supplier_raw") or {}
        return str(supplier_raw.get("reseller_product_type") or "").lower() == "team_invite"

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(self, field: InputField, raw_value: str) -> ValidationResult:
        """Validate and normalise a single customer-supplied input value.

        Returns ValidationResult with ok=True and the normalized value on success.
        On failure, returns ok=False with an error_message describing the FORMAT
        requirement — never echoing the submitted value.

        Security: raw_value is NEVER logged or included in error messages.
        """
        # Basic normalization: strip surrounding whitespace only.
        value = raw_value.strip() if raw_value else ""

        if field.type == _TYPE_EMAIL:
            return self._validate_email(value)
        elif field.type == _TYPE_STRING:
            return self._validate_string(value, field.name)
        else:
            # Should have been caught at schema-read time, but guard defensively.
            logger.warning(
                "input_collector_validate_unknown_type: field=%r type=%r",
                field.name, field.type,
            )
            return ValidationResult(
                ok=False,
                error_message=(
                    f"This field type is not currently supported. "
                    f"Please contact support."
                ),
            )

    def _validate_email(self, value: str) -> ValidationResult:
        if not value:
            return ValidationResult(
                ok=False,
                error_message="Please enter an email address (e.g. someone@example.com).",
            )
        if not _EMAIL_RE.match(value):
            return ValidationResult(
                ok=False,
                error_message=(
                    "\u26a0\ufe0f Please enter a valid email address "
                    "(e.g. someone@example.com):"
                ),
            )
        # Normalize: lowercase the domain part; preserve local part case.
        local, _, domain = value.partition("@")
        normalized = f"{local}@{domain.lower()}"
        return ValidationResult(ok=True, normalized_value=normalized)

    def _validate_string(self, value: str, field_name: str) -> ValidationResult:
        if not value:
            return ValidationResult(
                ok=False,
                error_message=f"\u26a0\ufe0f {field_name} cannot be empty. Please enter a valid value:",
            )
        return ValidationResult(ok=True, normalized_value=value)

    # ------------------------------------------------------------------
    # Progress tracking
    # ------------------------------------------------------------------

    def resume_progress(
        self,
        collected_inputs: dict[str, Any],
        pending_input_field: str | None,
    ) -> CollectionProgress:
        """Reconstruct collection progress from persisted session state.

        Used after bot restart to continue where the customer left off.
        """
        required = self.get_required_fields()
        collected: dict[str, str] = {}
        for f in required:
            val = collected_inputs.get(f.name)
            if val is not None:
                collected[f.name] = str(val)

        pending: InputField | None = None
        if pending_input_field:
            for f in required:
                if f.name == pending_input_field:
                    pending = f
                    break

        progress = CollectionProgress(
            collected=collected,
            pending_field=pending,
            required_fields=required,
        )
        return progress

    # ------------------------------------------------------------------
    # Prompt text helpers
    # ------------------------------------------------------------------

    @staticmethod
    def prompt_for_field(field: InputField, product_name: str) -> str:
        """Build the bot prompt text for a single input field.

        Returns plain text for telegram.py to send.
        Prompt describes what is needed; NEVER echoes or displays any value.
        """
        divider = "\u2501" * 20
        if field.type == _TYPE_EMAIL:
            label = "Email Address"
            hint = "e.g. someone@example.com"
        elif field.type == _TYPE_STRING:
            label = field.name.replace("_", " ").title()
            hint = f"Enter your {field.name.replace('_', ' ')}"
        else:
            label = field.name.replace("_", " ").title()
            hint = f"Enter your {field.name.replace('_', ' ')}"

        return (
            f"{divider}\n"
            f"\ud83d\udcdd {label} Required\n"
            f"{divider}\n\n"
            f"To complete your purchase of {product_name}, "
            f"please enter your {label.lower()}.\n\n"
            f"\ud83d\udca1 {hint}\n"
            f"{divider}"
        )

    @staticmethod
    def confirmation_text(collected: dict[str, str], product_name: str) -> str:
        """Build the confirmation screen text.

        Displays field names and collected values for the customer to verify.
        This is intentionally user-facing \u2014 the customer must see what they entered
        to confirm it is correct.
        """
        divider = "\u2501" * 20
        lines = [f"{divider}", f"\u2705 Please Confirm Your Information", f"{divider}", ""]
        for name, value in collected.items():
            label = name.replace("_", " ").title()
            lines.append(f"{label}:\n{value}\n")
        lines.append(f"Is this correct?\n{divider}")
        return "\n".join(lines)
