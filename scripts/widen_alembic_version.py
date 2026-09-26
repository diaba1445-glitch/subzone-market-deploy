"""scripts/widen_alembic_version.py

Pre-migration bootstrap script.

PURPOSE
-------
Alembic 1.18.x hardcodes alembic_version.version_num as VARCHAR(32) in its
internal DDL (DefaultImpl.version_table_impl).  Revision IDs longer than 32
characters cause:

    UPDATE alembic_version SET version_num='<long-id>' WHERE ...
    → value too long for type character varying(32)

This script is executed BEFORE `alembic upgrade head` in the Railway Dockerfile
CMD.  It ensures the column can hold revision IDs of at least VARCHAR(255).

BEHAVIOUR
---------
Case A — table does NOT yet exist (fresh database):
    Create alembic_version with version_num VARCHAR(255) explicitly.
    Alembic then finds the table via checkfirst=True and skips its own
    VARCHAR(32) DDL, using the already-created wider column.

Case B — table exists and version_num is VARCHAR(32) or shorter:
    ALTER the column to VARCHAR(255) in-place.
    PostgreSQL: ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(255)
    SQLite:     No-op — SQLite does not enforce VARCHAR length limits and
                the production crash is specific to PostgreSQL.

Case C — table exists and version_num is already VARCHAR(255) or wider:
    No-op.  Safe to run repeatedly.

FAILURE SEMANTICS
-----------------
Any genuine database connectivity or authentication failure raises and exits
non-zero, failing the deployment before `alembic upgrade head` runs.
This is intentional: a partially-prepared database is a safer failure mode
than a misleading "migrations ran" success.

SAFETY INVARIANTS
-----------------
- ONLY touches alembic_version.version_num.
- Never touches application or business tables.
- Never calls alembic stamp.
- Never manually updates version_num rows.
- Never skips or downgrades migrations.
- Idempotent: safe to run on every container start.
"""
from __future__ import annotations

import os
import sys

import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect, text


ALEMBIC_VERSION_TABLE = "alembic_version"
TARGET_LENGTH = 255


def _inspect_driver(url: str) -> str:
    """Extract drivername/scheme safely without credentials, host, or database name."""
    clean = url.strip().strip("\"'").strip()
    if not clean:
        return "<empty>"
    try:
        return sa.make_url(clean).drivername
    except Exception:
        if "://" in clean:
            return clean.split("://", 1)[0]
        return clean.split(":", 1)[0]


def _normalize_database_url(url: str) -> str:
    """Normalize database URL schemes to the project's supported driver (psycopg2).

    If DATABASE_URL specifies 'postgresql+psycopg://' or any psycopg (v3) variant,
    normalize it to 'postgresql+psycopg2://' so that the existing psycopg2-binary
    driver is used instead of failing on the uninstalled psycopg (psycopg 3) driver.
    Also normalizes legacy 'postgres://' to 'postgresql://' and strips outer quotes.
    """
    clean = url.strip().strip("\"'").strip()
    if not clean:
        return clean

    # First attempt: parse via SQLAlchemy's make_url
    try:
        url_obj = sa.make_url(clean)
        driver = url_obj.drivername.lower()
        # Any PostgreSQL driver variant (postgresql, postgres, postgresql+psycopg, etc.)
        # that is not already explicitly postgresql+psycopg2 must be normalized to
        # postgresql+psycopg2 so SQLAlchemy never attempts to use the uninstalled psycopg (v3).
        if driver in (
            "postgresql",
            "postgres",
            "postgresql+psycopg",
            "postgresql+psycopg_async",
            "postgres+psycopg",
            "postgres+psycopg_async",
        ) or ("psycopg" in driver and "psycopg2" not in driver):
            url_obj = url_obj.set(drivername="postgresql+psycopg2")
            return url_obj.render_as_string(hide_password=False)
        return url_obj.render_as_string(hide_password=False)
    except Exception:
        pass

    # Second attempt: string/regex prefix matching
    lower = clean.lower()
    for prefix in (
        "postgresql+psycopg_async://",
        "postgresql+psycopg://",
        "postgres+psycopg_async://",
        "postgres+psycopg://",
        "postgresql://",
        "postgres://",
    ):
        if lower.startswith(prefix):
            return "postgresql+psycopg2://" + clean[len(prefix):]

    return clean


def _get_database_url() -> str:
    """Resolve DATABASE_URL using the same priority as Alembic env.py."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        # Fall back to checking .env via python-dotenv if available
        try:
            from dotenv import dotenv_values
            env = dotenv_values(".env")
            url = env.get("DATABASE_URL", "").strip()
        except ImportError:
            pass
    if not url:
        print(
            "ERROR: DATABASE_URL is not set. "
            "Cannot prepare the database for migration.",
            file=sys.stderr,
        )
        sys.exit(1)

    driver_before = _inspect_driver(url)
    normalized = _normalize_database_url(url)
    driver_after = _inspect_driver(normalized)
    print(f"[bootstrap] Database URL driver before normalization: {driver_before}")
    print(f"[bootstrap] Database URL driver after normalization: {driver_after}")
    return normalized




def _current_column_length(conn: sa.Connection, dialect_name: str) -> int | None:
    """
    Return the current character_maximum_length of version_num, or None if
    the table does not exist.

    Returns TARGET_LENGTH for dialects (like SQLite) that don't enforce length.
    """
    if dialect_name == "sqlite":
        # SQLite does not enforce VARCHAR width; the column is effectively
        # unlimited.  Treat it as already wide enough.
        inspector = sa_inspect(conn)
        if ALEMBIC_VERSION_TABLE in inspector.get_table_names():
            return TARGET_LENGTH  # Signal: table exists, no widening needed
        return None  # Table does not exist

    if dialect_name == "postgresql":
        row = conn.execute(
            text(
                """
                SELECT character_maximum_length
                FROM information_schema.columns
                WHERE table_name = :tbl
                  AND column_name = 'version_num'
                  AND table_schema = current_schema()
                """
            ),
            {"tbl": ALEMBIC_VERSION_TABLE},
        ).fetchone()
        if row is None:
            return None  # Table (or column) does not exist
        return row[0]  # May be None for TEXT types (already unlimited)

    # For other dialects (MySQL etc.): best-effort introspection
    inspector = sa_inspect(conn)
    table_names = inspector.get_table_names()
    if ALEMBIC_VERSION_TABLE not in table_names:
        return None
    for col in inspector.get_columns(ALEMBIC_VERSION_TABLE):
        if col["name"] == "version_num":
            col_type = col["type"]
            if hasattr(col_type, "length") and col_type.length:
                return col_type.length
            return TARGET_LENGTH  # Unlimited or unknown — treat as OK
    return None


def _ensure_version_table_wide(conn: sa.Connection, dialect_name: str) -> None:
    """Core logic: widen or pre-create alembic_version.version_num."""
    current_len = _current_column_length(conn, dialect_name)

    if current_len is None:
        # Table does not exist.  Pre-create it with VARCHAR(255) so Alembic
        # skips its own VARCHAR(32) DDL (checkfirst=True).
        print(
            f"[bootstrap] alembic_version does not exist yet. "
            f"Pre-creating with version_num VARCHAR({TARGET_LENGTH})."
        )
        conn.execute(
            text(
                f"""
                CREATE TABLE {ALEMBIC_VERSION_TABLE} (
                    version_num VARCHAR({TARGET_LENGTH}) NOT NULL,
                    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                )
                """
            )
        )
        conn.commit()
        print("[bootstrap] alembic_version created. Alembic will use this table as-is.")
        return

    if current_len is not None and current_len >= TARGET_LENGTH:
        print(
            f"[bootstrap] alembic_version.version_num is already VARCHAR({current_len}) "
            f"(>= {TARGET_LENGTH}). No action needed."
        )
        return

    # Current length is less than TARGET_LENGTH — widen it.
    print(
        f"[bootstrap] alembic_version.version_num is VARCHAR({current_len}). "
        f"Widening to VARCHAR({TARGET_LENGTH})..."
    )

    if dialect_name == "postgresql":
        conn.execute(
            text(
                f"ALTER TABLE {ALEMBIC_VERSION_TABLE} "
                f"ALTER COLUMN version_num TYPE VARCHAR({TARGET_LENGTH})"
            )
        )
        conn.commit()
    elif dialect_name == "mysql":
        conn.execute(
            text(
                f"ALTER TABLE {ALEMBIC_VERSION_TABLE} "
                f"MODIFY COLUMN version_num VARCHAR({TARGET_LENGTH}) NOT NULL"
            )
        )
        conn.commit()
    else:
        # Unknown dialect — attempt generic ALTER and let the DB raise if unsupported.
        conn.execute(
            text(
                f"ALTER TABLE {ALEMBIC_VERSION_TABLE} "
                f"ALTER COLUMN version_num TYPE VARCHAR({TARGET_LENGTH})"
            )
        )
        conn.commit()

    print(
        f"[bootstrap] alembic_version.version_num successfully widened "
        f"to VARCHAR({TARGET_LENGTH})."
    )


def main() -> None:
    url = _get_database_url()
    engine = sa.create_engine(url)

    try:
        with engine.connect() as conn:
            dialect_name = engine.dialect.name
            print(f"[bootstrap] Connected to database (dialect: {dialect_name}).")
            _ensure_version_table_wide(conn, dialect_name)
    except Exception as exc:
        print(
            f"ERROR: Failed to prepare alembic_version column: {exc}",
            file=sys.stderr,
        )
        sys.exit(1)
    finally:
        engine.dispose()

    print("[bootstrap] Database ready for alembic upgrade head.")


if __name__ == "__main__":
    main()
