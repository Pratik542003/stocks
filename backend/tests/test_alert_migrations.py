"""Verify real upgrades as well as the create_all schema used by API tests."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.core import config
from tests.conftest import make_settings


def test_upgrade_populated_database_and_preserve_watchlist(tmp_path, monkeypatch):
    db = tmp_path / "upgrade.db"
    settings = make_settings(database_url=f"sqlite+aiosqlite:///{db.as_posix()}")
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    command.upgrade(cfg, "0002")
    with closing(sqlite3.connect(db)) as conn:
        # Reproduce the identical constraint names accepted by older SQLite installs.
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'watchlist_items'"
        ).fetchone()[0]
        conn.execute("DROP TABLE watchlist_items")
        conn.execute(
            ddl.replace("uq_watchlist_items_watchlist_sector", "uq_watchlist_items_watchlist_id")
        )
        for column in ("watchlist_id", "company_id", "sector_id"):
            conn.execute(f"CREATE INDEX ix_watchlist_items_{column} ON watchlist_items ({column})")
        conn.executescript("""
            INSERT INTO companies(ticker,name,is_active,created_at,updated_at)
            VALUES ('TCS','Test',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO users(email,hashed_password,is_active,is_superuser,created_at,updated_at)
            VALUES ('test@example.com','disabled',0,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO watchlists(user_id,name,created_at,updated_at)
            VALUES (1,'Core',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO watchlist_items(watchlist_id,company_id,created_at,updated_at)
            VALUES (1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO alerts(user_id,watchlist_id,name,trigger_type,channels,is_active,created_at,updated_at)
            VALUES (1,1,'Results','watchlist_news','["websocket"]',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
        """)
    command.upgrade(cfg, "head")
    command.check(cfg)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT cooldown_minutes FROM alerts").fetchall() == [(0,)]
        assert conn.execute("SELECT company_id FROM watchlist_items").fetchall() == [(1,)]
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(
                "INSERT INTO watchlist_items(watchlist_id,company_id,created_at,updated_at) "
                "VALUES (1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
