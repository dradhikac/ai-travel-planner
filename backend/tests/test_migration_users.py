"""Integration tests for Alembic users table migration upgrade and downgrade."""

import os
import sqlite3
import tempfile
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command


@pytest.mark.integration
def test_alembic_users_migration_upgrade_and_downgrade() -> None:
    """Verify that migration 0002_users_table upgrades and downgrades cleanly."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini = backend_dir / "alembic.ini"
    alembic_dir = backend_dir / "alembic"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "test_migration.db"
        cfg = Config(str(alembic_ini))
        cfg.set_main_option("script_location", str(alembic_dir))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

        # 1. Upgrade to head (0002_users_table)
        command.upgrade(cfg, "head")

        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables = [
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            ]
            assert "users" in tables, f"Expected 'users' table in {tables}"

            indices = [
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            ]
            assert "ix_users_auth_subject" in indices

        # 2. Downgrade back to baseline (0001_baseline)
        command.downgrade(cfg, "0001_baseline")

        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables_after_downgrade = [
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            ]
            assert "users" not in tables_after_downgrade, (
                "'users' table should be dropped after downgrade, "
                f"found: {tables_after_downgrade}"
            )

        # 3. Re-upgrade to head to verify idempotent re-application
        command.upgrade(cfg, "head")

        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables_reup = [
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            ]
            assert "users" in tables_reup


@pytest.mark.integration
@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL environment variable is not set",
)
def test_alembic_users_migration_live_postgres() -> None:
    """Verify migration against live PostgreSQL if DATABASE_URL is configured."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini = backend_dir / "alembic.ini"
    alembic_dir = backend_dir / "alembic"

    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(alembic_dir))

    # Test upgrade and downgrade on configured live DB
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0001_baseline")
    command.upgrade(cfg, "head")
