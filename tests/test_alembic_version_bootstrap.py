"""tests/test_alembic_version_bootstrap.py

Tests for scripts/widen_alembic_version.py â€” the pre-migration bootstrap that
widens alembic_version.version_num to VARCHAR(255) so revision IDs longer than
32 characters can be stored.

Test structure
--------------
SQLite tests (always run):
  - Smoke tests and logic correctness using SQLite.
  - SQLite does not enforce VARCHAR(32) length, so these tests verify the
    bootstrap logic (fresh table creation, idempotency, migration chain
    execution, no business-table side effects) but do NOT reproduce the exact
    PostgreSQL overflow error.

PostgreSQL tests (skipped when no local PostgreSQL is available):
  - Reproduce the exact Railway production crash scenario:
      alembic_version.version_num VARCHAR(32) â†’ bootstrap â†’ VARCHAR(255) â†’
      alembic upgrade head â†’ 0016 â†’ 0017 â†’ HEAD
  - These ARE required evidence that the Railway fix is correct.
  - Run by setting PG_TEST_URL environment variable, e.g.:
      PG_TEST_URL=postgresql://postgres:postgres@localhost/subzone_test pytest ...

Note on Alembic version_num_col_type
-------------------------------------
Alembic 1.18.4 does NOT support a version_num_col_type option in
context.configure().  The version_table_impl method in DefaultImpl hardcodes
String(32).  The bootstrap pre-creates the table with VARCHAR(255) before
alembic upgrade head runs, so Alembic's checkfirst=True skips its own DDL.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Generator

import pytest
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.pool import StaticPool

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent

from alembic.config import Config as _AlembicConfig
from alembic.script import ScriptDirectory as _ScriptDirectory

HEAD_REVISION = _ScriptDirectory.from_config(
    _AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
).get_current_head()
BOOTSTRAP_MODULE = PROJECT_ROOT / "scripts" / "widen_alembic_version.py"


def _import_bootstrap():
    """Import the bootstrap module dynamically so we can call its functions."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "widen_alembic_version", BOOTSTRAP_MODULE
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bootstrap = _import_bootstrap()


def _make_sqlite_engine():
    return sa.create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _table_exists(conn: sa.Connection, table_name: str) -> bool:
    inspector = sa_inspect(conn)
    return table_name in inspector.get_table_names()


def _get_version_num_column_len(conn: sa.Connection, dialect_name: str) -> int | None:
    """Read the declared VARCHAR length for version_num via information_schema (PG only)."""
    if dialect_name != "postgresql":
        return None
    row = conn.execute(
        text(
            """
            SELECT character_maximum_length
            FROM information_schema.columns
            WHERE table_name = 'alembic_version'
              AND column_name = 'version_num'
              AND table_schema = current_schema()
            """
        )
    ).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# PostgreSQL availability
# ---------------------------------------------------------------------------

PG_TEST_URL = os.environ.get("PG_TEST_URL", "").strip()


def _check_pg_available() -> bool:
    if not PG_TEST_URL:
        return False
    try:
        engine = sa.create_engine(PG_TEST_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


PG_AVAILABLE = _check_pg_available()
pg_required = pytest.mark.skipif(
    not PG_AVAILABLE,
    reason=(
        "PostgreSQL not available. Set PG_TEST_URL=postgresql://user:pass@host/dbname "
        "to run these tests. They are required to verify the Railway production fix."
    ),
)

# ---------------------------------------------------------------------------
# SQLite-based tests (always run)
# ---------------------------------------------------------------------------


class TestBootstrapSQLiteSmoke:
    """
    Smoke-test suite using SQLite.

    SQLite does not enforce VARCHAR(32) length limits, so these tests verify
    the bootstrap LOGIC (fresh DB path, idempotency, correct scope) rather
    than the exact PostgreSQL overflow scenario.
    """

    def test_1_fresh_db_pre_creates_version_table(self):
        """Bootstrap creates alembic_version with a wide column on a fresh DB."""
        engine = _make_sqlite_engine()
        with engine.connect() as conn:
            # Table must not exist initially
            assert not _table_exists(conn, "alembic_version")
            bootstrap._ensure_version_table_wide(conn, "sqlite")
            # After bootstrap, table must exist
            assert _table_exists(conn, "alembic_version")
        engine.dispose()

    def test_2_idempotent_on_existing_table_sqlite(self):
        """Running bootstrap twice on SQLite is safe and does not raise."""
        engine = _make_sqlite_engine()
        with engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "sqlite")
            # Second call must be a no-op without error
            bootstrap._ensure_version_table_wide(conn, "sqlite")
            assert _table_exists(conn, "alembic_version")
        engine.dispose()

    def test_3_bootstrap_does_not_touch_business_tables(self):
        """Bootstrap must not create, drop, or alter any non-alembic_version table."""
        from app.db import Base
        engine = _make_sqlite_engine()
        Base.metadata.create_all(engine)

        with engine.connect() as conn:
            inspector = sa_inspect(conn)
            business_tables_before = set(inspector.get_table_names()) - {"alembic_version"}

            bootstrap._ensure_version_table_wide(conn, "sqlite")

            inspector2 = sa_inspect(conn)
            business_tables_after = set(inspector2.get_table_names()) - {"alembic_version"}

        assert business_tables_before == business_tables_after, (
            "Bootstrap must not add or remove any business tables. "
            f"Before: {business_tables_before}, After: {business_tables_after}"
        )
        engine.dispose()

    def test_4_migration_chain_reaches_head_on_fresh_sqlite(self, tmp_path):
        """
        Simulates the full Railway startup sequence on SQLite:
        bootstrap â†’ alembic upgrade head â†’ reaches HEAD.

        SQLite does not reproduce the VARCHAR overflow, but verifies that the
        migration chain is structurally complete and all migrations are runnable.
        """
        db_path = tmp_path / "test_chain.db"
        db_url = f"sqlite:///{db_path}"

        env = {**os.environ, "DATABASE_URL": db_url}

        # Step 1: bootstrap
        result = subprocess.run(
            [sys.executable, str(BOOTSTRAP_MODULE)],
            capture_output=True, text=True, env=env, cwd=str(PROJECT_ROOT),
        )
        assert result.returncode == 0, (
            f"Bootstrap failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
        )

        # Step 2: alembic upgrade head
        result2 = subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True, text=True, env=env, cwd=str(PROJECT_ROOT),
        )
        assert result2.returncode == 0, (
            f"alembic upgrade head failed:\nSTDOUT: {result2.stdout}\nSTDERR: {result2.stderr}"
        )

        # Step 3: verify current revision is HEAD
        result3 = subprocess.run(
            ["alembic", "current"],
            capture_output=True, text=True, env=env, cwd=str(PROJECT_ROOT),
        )
        assert result3.returncode == 0
        output = result3.stdout + result3.stderr
        assert HEAD_REVISION in output, (
            f"Expected HEAD ({HEAD_REVISION}) in alembic current output:\n{output}"
        )

    def test_5_alembic_current_and_heads_are_consistent(self, tmp_path):
        """alembic heads must report the expected single HEAD."""
        db_path = tmp_path / "test_heads.db"
        db_url = f"sqlite:///{db_path}"
        env = {**os.environ, "DATABASE_URL": db_url}

        subprocess.run(
            [sys.executable, str(BOOTSTRAP_MODULE)],
            capture_output=True, env=env, cwd=str(PROJECT_ROOT), check=True,
        )
        subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True, env=env, cwd=str(PROJECT_ROOT), check=True,
        )

        result = subprocess.run(
            ["alembic", "heads"],
            capture_output=True, text=True, env=env, cwd=str(PROJECT_ROOT),
        )
        assert result.returncode == 0
        output = result.stdout + result.stderr
        assert HEAD_REVISION in output, (
            f"Expected single HEAD {HEAD_REVISION}:\n{output}"
        )


    def test_6_no_business_table_modification_after_full_chain(self, tmp_path):
        """Bootstrap step must not modify any application business table row counts."""
        from app.db import Base
        from app.models import Order, User

        db_path = tmp_path / "test_biz.db"
        db_url = f"sqlite:///{db_path}"
        env = {**os.environ, "DATABASE_URL": db_url}

        subprocess.run(
            [sys.executable, str(BOOTSTRAP_MODULE)],
            capture_output=True, env=env, cwd=str(PROJECT_ROOT), check=True,
        )
        subprocess.run(
            ["alembic", "upgrade", "head"],
            capture_output=True, env=env, cwd=str(PROJECT_ROOT), check=True,
        )

        engine = sa.create_engine(db_url)
        with engine.connect() as conn:
            user_count = conn.execute(text("SELECT COUNT(*) FROM users")).scalar()
            order_count = conn.execute(text("SELECT COUNT(*) FROM orders")).scalar()
        engine.dispose()

        assert user_count == 0, "Bootstrap must not insert any rows into users"
        assert order_count == 0, "Bootstrap must not insert any rows into orders"

    def test_7_existing_migrations_remain_intact_after_bootstrap(self):
        """
        Verifies that migration revision metadata (down_revision chain) has not been
        altered by inspecting the 0015 â†’ 0016 â†’ 0017 revision chain.
        """
        from importlib import import_module
        import importlib.util

        def load_migration(filename):
            path = PROJECT_ROOT / "migrations" / "versions" / filename
            spec = importlib.util.spec_from_file_location(filename.stem, path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        m0015 = load_migration(Path("0015_giveaway_system.py"))
        m0016 = load_migration(Path("0016_notification_delivery_message_id.py"))
        m0017 = load_migration(Path("0017_giveaway_notification_deliveries.py"))

        assert m0015.revision == "0015_giveaway_system"
        assert m0016.revision == "0016_notification_delivery_message_id"
        assert m0016.down_revision == "0015_giveaway_system"
        assert m0017.revision == "0017_giveaway_notification_deliveries"
        assert m0017.down_revision == "0016_notification_delivery_message_id"

    def test_8_bootstrap_exits_nonzero_without_database_url(self, monkeypatch):
        """Bootstrap must exit non-zero when DATABASE_URL is missing."""
        # Temporarily unset DATABASE_URL
        monkeypatch.delenv("DATABASE_URL", raising=False)
        env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
        # Also remove any .env override by running from a temp dir
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            result = subprocess.run(
                [sys.executable, str(BOOTSTRAP_MODULE)],
                capture_output=True, text=True, env=env, cwd=tmpdir,
            )
        assert result.returncode != 0, (
            "Bootstrap must exit non-zero when DATABASE_URL is not set"
        )
        assert "DATABASE_URL" in result.stderr or "DATABASE_URL" in result.stdout

    def test_9_normalize_database_url_postgresql_psycopg(self):
        """postgresql+psycopg:// must be normalized to postgresql+psycopg2://."""
        raw = "postgresql+psycopg://user:secret@db.railway.internal:5432/railway"
        normalized = bootstrap._normalize_database_url(raw)
        assert normalized == "postgresql+psycopg2://user:secret@db.railway.internal:5432/railway"

    def test_10_normalize_database_url_postgres(self):
        """Legacy postgres:// must be normalized to postgresql+psycopg2://."""
        raw = "postgres://user:secret@db.railway.internal:5432/railway"
        normalized = bootstrap._normalize_database_url(raw)
        assert normalized == "postgresql+psycopg2://user:secret@db.railway.internal:5432/railway"

    def test_11_normalize_database_url_preserves_sqlite_and_normalizes_postgresql(self):
        """SQLite URLs must remain untouched and postgresql:// must be normalized to postgresql+psycopg2://."""
        assert bootstrap._normalize_database_url("sqlite:///./subzone.db") == "sqlite:///./subzone.db"
        assert bootstrap._normalize_database_url("sqlite://") == "sqlite://"
        assert bootstrap._normalize_database_url("postgresql://u:p@h/d") == "postgresql+psycopg2://u:p@h/d"
        assert bootstrap._normalize_database_url("postgresql+psycopg2://u:p@h/d") == "postgresql+psycopg2://u:p@h/d"

    def test_12_create_engine_with_postgresql_psycopg_url_resolves_to_psycopg2(self, monkeypatch):
        """When DATABASE_URL is postgresql+psycopg://, create_engine must resolve to psycopg2

        without raising ModuleNotFoundError: No module named 'psycopg'.
        """
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:secret@localhost:5432/subzone")
        resolved_url = bootstrap._get_database_url()
        assert resolved_url.startswith("postgresql+psycopg2://")
        engine = sa.create_engine(resolved_url)
        try:
            assert engine.dialect.name == "postgresql"
            assert engine.dialect.driver == "psycopg2"
        finally:
            engine.dispose()

    def test_13_settings_normalizes_postgresql_psycopg_to_psycopg2(self):
        """app.config.Settings must normalize postgresql+psycopg:// to postgresql+psycopg2://."""
        from app.config import Settings
        s = Settings(database_url="postgresql+psycopg://user:secret@localhost:5432/subzone")
        assert s.database_url == "postgresql+psycopg2://user:secret@localhost:5432/subzone"

    def test_14_normalize_database_url_strips_quotes(self):
        """URLs wrapped in double or single quotes must have quotes stripped and scheme normalized."""
        quoted_double = '"postgresql+psycopg://user:secret@db.railway.internal:5432/railway"'
        quoted_single = "'postgresql+psycopg://user:secret@db.railway.internal:5432/railway'"
        assert bootstrap._normalize_database_url(quoted_double) == "postgresql+psycopg2://user:secret@db.railway.internal:5432/railway"
        assert bootstrap._normalize_database_url(quoted_single) == "postgresql+psycopg2://user:secret@db.railway.internal:5432/railway"

    def test_15_normalize_database_url_handles_async_psycopg(self):
        """postgresql+psycopg_async:// must be normalized to synchronous postgresql+psycopg2://."""
        raw = "postgresql+psycopg_async://user:secret@db.railway.internal:5432/railway"
        assert bootstrap._normalize_database_url(raw) == "postgresql+psycopg2://user:secret@db.railway.internal:5432/railway"

    def test_16_settings_normalizes_quoted_and_async_urls(self):
        """Settings must strip quotes and normalize async psycopg schemes."""
        from app.config import Settings
        s1 = Settings(database_url='"postgresql+psycopg://user:secret@localhost:5432/subzone"')
        assert s1.database_url == "postgresql+psycopg2://user:secret@localhost:5432/subzone"
        s2 = Settings(database_url="postgresql+psycopg_async://user:secret@localhost:5432/subzone")
        assert s2.database_url == "postgresql+psycopg2://user:secret@localhost:5432/subzone"
        s3 = Settings(database_url="postgresql://user:secret@localhost:5432/subzone")
        assert s3.database_url == "postgresql+psycopg2://user:secret@localhost:5432/subzone"

    def test_17_get_database_url_main_path_with_quoted_psycopg(self, monkeypatch, capsys):
        """The exact URL path used by main() must handle quoted postgresql+psycopg:// and log driver names."""
        monkeypatch.setenv("DATABASE_URL", '"postgresql+psycopg://user:secret@localhost:5432/subzone"')
        resolved_url = bootstrap._get_database_url()
        captured = capsys.readouterr()
        assert "[bootstrap] Database URL driver before normalization: postgresql+psycopg" in captured.out
        assert "[bootstrap] Database URL driver after normalization: postgresql+psycopg2" in captured.out
        # Must create engine with psycopg2 without ModuleNotFoundError
        engine = sa.create_engine(resolved_url)
        try:
            assert engine.dialect.name == "postgresql"
            assert engine.dialect.driver == "psycopg2"
        finally:
            engine.dispose()

    def test_18_get_database_url_production_postgresql_scheme(self, monkeypatch, capsys):
        """When DATABASE_URL is standard postgresql:// (exact production log scenario),

        bootstrap must normalize it to postgresql+psycopg2:// and create engine with psycopg2.
        """
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost:5432/subzone")
        resolved_url = bootstrap._get_database_url()
        captured = capsys.readouterr()
        assert "[bootstrap] Database URL driver before normalization: postgresql" in captured.out
        assert "[bootstrap] Database URL driver after normalization: postgresql+psycopg2" in captured.out
        assert resolved_url.startswith("postgresql+psycopg2://")
        engine = sa.create_engine(resolved_url)
        try:
            assert engine.dialect.name == "postgresql"
            assert engine.dialect.driver == "psycopg2"
        finally:
            engine.dispose()




# ---------------------------------------------------------------------------

# PostgreSQL-specific tests (skipped when no local PG)
# ---------------------------------------------------------------------------


class TestBootstrapPostgreSQL:
    """
    These tests reproduce the exact Railway production scenario:

        alembic_version.version_num VARCHAR(32)
            â†“ bootstrap
        VARCHAR(255)
            â†“ alembic upgrade head
        0016 (38-char revision ID)
            â†“
        0017 (37-char revision ID)
            â†“
        HEAD

    They are skipped when PG_TEST_URL is not set.
    Set PG_TEST_URL=postgresql://user:pass@localhost/subzone_test to run them.
    """

    @pytest.fixture(autouse=True)
    def pg_engine(self):
        """Provide a clean PostgreSQL test database for each test."""
        # Use a dedicated test database â€” never touch the main DB
        test_db_url = PG_TEST_URL
        engine = sa.create_engine(test_db_url)
        with engine.connect() as conn:
            # Drop alembic_version from a previous run if it exists
            conn.execute(text("DROP TABLE IF EXISTS alembic_version CASCADE"))
            conn.commit()
        yield engine
        with engine.connect() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version CASCADE"))
            conn.commit()
        engine.dispose()

    @pg_required
    def test_pg_9_fresh_db_pre_created_with_varchar255(self, pg_engine):
        """Fresh PostgreSQL DB: bootstrap creates alembic_version with VARCHAR(255)."""
        with pg_engine.connect() as conn:
            assert not _table_exists(conn, "alembic_version")
            bootstrap._ensure_version_table_wide(conn, "postgresql")
            assert _table_exists(conn, "alembic_version")
            length = _get_version_num_column_len(conn, "postgresql")
        assert length == 255, f"Expected VARCHAR(255), got VARCHAR({length})"

    @pg_required
    def test_pg_10_existing_varchar32_widened_to_255(self, pg_engine):
        """PostgreSQL: bootstrap widens VARCHAR(32) to VARCHAR(255) safely."""
        with pg_engine.connect() as conn:
            # Create the exact same narrow table Alembic would create on a fresh DB
            conn.execute(
                text(
                    """
                    CREATE TABLE alembic_version (
                        version_num VARCHAR(32) NOT NULL,
                        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                    )
                    """
                )
            )
            conn.execute(
                text("INSERT INTO alembic_version VALUES ('0015_giveaway_system')")
            )
            conn.commit()

            # Confirm it's VARCHAR(32) before bootstrap
            length_before = _get_version_num_column_len(conn, "postgresql")
            assert length_before == 32, f"Prerequisite failed: expected VARCHAR(32), got {length_before}"

        # Run bootstrap
        with pg_engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "postgresql")

        # Verify widened
        with pg_engine.connect() as conn:
            length_after = _get_version_num_column_len(conn, "postgresql")
        assert length_after == 255, f"Expected VARCHAR(255) after bootstrap, got {length_after}"

    @pg_required
    def test_pg_11_existing_0015_value_preserved_after_widening(self, pg_engine):
        """Bootstrap must NOT modify any version_num rows."""
        with pg_engine.connect() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE alembic_version (
                        version_num VARCHAR(32) NOT NULL,
                        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                    )
                    """
                )
            )
            conn.execute(
                text("INSERT INTO alembic_version VALUES ('0015_giveaway_system')")
            )
            conn.commit()

        with pg_engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "postgresql")

        with pg_engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).fetchone()
        assert row is not None
        assert row[0] == "0015_giveaway_system", (
            f"version_num row was modified by bootstrap: got {row[0]!r}"
        )

    @pg_required
    def test_pg_12_idempotent_on_varchar255(self, pg_engine):
        """Bootstrap on already-wide column is a no-op and does not raise."""
        with pg_engine.connect() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE alembic_version (
                        version_num VARCHAR(255) NOT NULL,
                        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                    )
                    """
                )
            )
            conn.commit()

        # Must not raise
        with pg_engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "postgresql")

        with pg_engine.connect() as conn:
            length = _get_version_num_column_len(conn, "postgresql")
        assert length == 255

    @pg_required
    def test_pg_13_varchar32_accepts_0016_revision_after_widening(self, pg_engine):
        """
        The exact Railway crash scenario:
        A 38-character revision ID fails on VARCHAR(32) but succeeds after widening.
        """
        long_revision = "0016_notification_delivery_message_id"  # 38 chars
        assert len(long_revision) == 38

        with pg_engine.connect() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE alembic_version (
                        version_num VARCHAR(32) NOT NULL,
                        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                    )
                    """
                )
            )
            conn.execute(
                text("INSERT INTO alembic_version VALUES ('0015_giveaway_system')")
            )
            conn.commit()

        # Confirm VARCHAR(32) rejects the long revision ID
        from sqlalchemy.exc import DataError
        with pg_engine.connect() as conn:
            with pytest.raises(DataError):
                conn.execute(
                    text("UPDATE alembic_version SET version_num = :rev"),
                    {"rev": long_revision},
                )
            conn.rollback()

        # Run bootstrap
        with pg_engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "postgresql")

        # Confirm the update now succeeds
        with pg_engine.connect() as conn:
            conn.execute(
                text("UPDATE alembic_version SET version_num = :rev"),
                {"rev": long_revision},
            )
            conn.commit()
            row = conn.execute(text("SELECT version_num FROM alembic_version")).fetchone()
        assert row[0] == long_revision

    @pg_required
    def test_pg_14_bootstrap_does_not_touch_business_tables_pg(self, pg_engine):
        """Bootstrap must not affect any table other than alembic_version on PostgreSQL."""
        with pg_engine.connect() as conn:
            # Create a mock business table
            conn.execute(text("CREATE TABLE test_orders (id SERIAL PRIMARY KEY, amount INTEGER)"))
            conn.execute(text("INSERT INTO test_orders (amount) VALUES (100)"))
            conn.commit()

        with pg_engine.connect() as conn:
            bootstrap._ensure_version_table_wide(conn, "postgresql")

        with pg_engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM test_orders")).scalar()
            row = conn.execute(text("SELECT amount FROM test_orders")).fetchone()
            # Clean up
            conn.execute(text("DROP TABLE test_orders"))
            conn.commit()

        assert count == 1
        assert row[0] == 100

