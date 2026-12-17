"""SQLite access layer.

SQLite is used so the module is runnable with zero setup while still giving
real, cross-thread and cross-process transactional guarantees (WAL mode +
BEGIN IMMEDIATE). The SQL is deliberately portable to PostgreSQL.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS product (
    sku          TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    price_paise  INTEGER NOT NULL CHECK (price_paise >= 0)
);

CREATE TABLE IF NOT EXISTS stock (
    sku       TEXT PRIMARY KEY REFERENCES product(sku),
    on_hand   INTEGER NOT NULL CHECK (on_hand >= 0),
    reserved  INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    version   INTEGER NOT NULL DEFAULT 0,
    -- last line of defence: the DB itself refuses to oversell
    CHECK (reserved <= on_hand)
);

CREATE TABLE IF NOT EXISTS reservation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_ref   TEXT NOT NULL,
    sku         TEXT NOT NULL REFERENCES product(sku),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    status      TEXT NOT NULL CHECK (status IN ('ACTIVE','CONFIRMED','RELEASED','EXPIRED')),
    created_at  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,
    UNIQUE (order_ref, sku)            -- idempotency: one line per order+sku
);

CREATE INDEX IF NOT EXISTS idx_reservation_expiry
    ON reservation (status, expires_at);
"""


class Database:
    """Hands out one connection per thread (sqlite3 connections are not shareable)."""

    def __init__(self, path: str, busy_timeout_ms: int = 30_000):
        self.path = path
        self._busy_timeout_ms = busy_timeout_ms
        self._local = threading.local()
        # executescript() manages its own commit, so run it outside transaction()
        self.conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None)  # manual txns
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            self._local.conn = self._connect()
        return self._local.conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """BEGIN IMMEDIATE takes the write lock up-front -> writers serialise
        cleanly instead of failing on lock-upgrade deadlocks."""
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def close(self) -> None:
        if hasattr(self._local, "conn"):
            self._local.conn.close()
            del self._local.conn
