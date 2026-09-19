"""Add ProdSeller supplier provider (Provider C).

Revision ID: 0041_add_prodseller_provider
Revises: 0040_checkout_session_expires_at
Create Date: 2026-09-19

Seeds the ProdSeller provider row into ``supplier_providers`` with:
  id = 3
  slug = 'prodseller'
  name = 'ProdSeller'
  is_active = true

Migration safety:
- Compatible with both SQLite and PostgreSQL.
- Safely idempotent: checks for existing row before inserting.
- Explicit collision detection: raises RuntimeError if id=3 exists with a conflicting slug.
- Reversible: downgrade removes only the ProdSeller row (id=3, slug='prodseller').
"""
from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0041_add_prodseller_provider"
down_revision = "0040_checkout_session_expires_at"
branch_labels = None
depends_on = None

_TABLE = "supplier_providers"
_PRODSELLER_ID = 3
_PRODSELLER_SLUG = "prodseller"
_PRODSELLER_NAME = "ProdSeller"


def upgrade() -> None:
    conn = op.get_bind()

    # Check for existing records to ensure safe idempotency and conflict detection
    existing_by_id = conn.execute(
        sa.text(f"SELECT id, slug, name FROM {_TABLE} WHERE id = :id"),
        {"id": _PRODSELLER_ID},
    ).fetchone()

    existing_by_slug = conn.execute(
        sa.text(f"SELECT id, slug, name FROM {_TABLE} WHERE slug = :slug"),
        {"slug": _PRODSELLER_SLUG},
    ).fetchone()

    if existing_by_id:
        existing_slug = existing_by_id[1]
        if existing_slug != _PRODSELLER_SLUG:
            raise RuntimeError(
                f"Conflict in {_TABLE}: row id={_PRODSELLER_ID} already exists with conflicting slug {existing_slug!r}. "
                f"Cannot seed {_PRODSELLER_SLUG!r} at id={_PRODSELLER_ID}."
            )
        # Row already exists with expected slug and id — idempotent no-op
        return

    if existing_by_slug:
        existing_id = existing_by_slug[0]
        if existing_id != _PRODSELLER_ID:
            raise RuntimeError(
                f"Conflict in {_TABLE}: slug {_PRODSELLER_SLUG!r} already exists with unexpected id={existing_id}. "
                f"Expected id={_PRODSELLER_ID}."
            )
        return

    now = datetime.now(UTC).isoformat()
    conn.execute(
        sa.text(
            f"INSERT INTO {_TABLE} (id, slug, name, is_active, created_at) "
            "VALUES (:id, :slug, :name, true, :created_at)"
        ),
        {
            "id": _PRODSELLER_ID,
            "slug": _PRODSELLER_SLUG,
            "name": _PRODSELLER_NAME,
            "created_at": now,
        },
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(f"DELETE FROM {_TABLE} WHERE id = :id AND slug = :slug"),
        {"id": _PRODSELLER_ID, "slug": _PRODSELLER_SLUG},
    )
