"""Reservation service: reserve -> confirm | release | expire.

Concurrency strategy (optimistic, guarded conditional UPDATE)
-------------------------------------------------------------
Never read-then-write. Reserving is a single statement:

    UPDATE stock SET reserved = reserved + :q, version = version + 1
     WHERE sku = :sku AND on_hand - reserved >= :q

The availability test and the decrement happen atomically inside the database,
so two concurrent buyers of the last piece cannot both win: the loser's UPDATE
matches 0 rows and we raise InsufficientStockError. A CHECK (reserved <= on_hand)
constraint is a second, independent safety net. Writers additionally run in
BEGIN IMMEDIATE transactions, and multi-line orders touch SKUs in sorted order,
so there is no lock-ordering deadlock and an order is all-or-nothing.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from .db import Database
from .errors import (
    InsufficientStockError,
    InvalidQuantityError,
    ReservationStateError,
    UnknownSkuError,
)

DEFAULT_TTL_SECONDS = 15 * 60  # hold stock for 15 minutes during checkout

ACTIVE, CONFIRMED, RELEASED, EXPIRED = "ACTIVE", "CONFIRMED", "RELEASED", "EXPIRED"


@dataclass(frozen=True)
class ReservationItem:
    sku: str
    quantity: int


@dataclass(frozen=True)
class Reservation:
    id: int
    order_ref: str
    sku: str
    quantity: int
    status: str
    created_at: int
    expires_at: int


def _validate(items: Sequence[ReservationItem]) -> list[ReservationItem]:
    if not items:
        raise InvalidQuantityError("An order needs at least one line item")
    merged: dict[str, int] = {}
    for item in items:
        if isinstance(item.quantity, bool) or not isinstance(item.quantity, int) or item.quantity <= 0:
            raise InvalidQuantityError(
                f"Quantity for {item.sku!r} must be a positive whole number, got {item.quantity!r}"
            )
        merged[item.sku] = merged.get(item.sku, 0) + item.quantity
    # sorted -> consistent lock order across concurrent orders
    return [ReservationItem(s, q) for s, q in sorted(merged.items())]


class ReservationService:
    def __init__(
        self,
        db: Database,
        *,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.db, self.ttl_seconds, self._clock = db, ttl_seconds, clock

    def _now(self) -> int:
        return int(self._clock())

    # ------------------------------------------------------------ catalogue
    def upsert_product(self, sku: str, name: str, price_paise: int, on_hand: int) -> None:
        if on_hand < 0 or price_paise < 0:
            raise InvalidQuantityError("on_hand and price_paise cannot be negative")
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO product(sku,name,price_paise) VALUES(?,?,?) "
                "ON CONFLICT(sku) DO UPDATE SET name=excluded.name, price_paise=excluded.price_paise",
                (sku, name, price_paise),
            )
            c.execute(
                "INSERT INTO stock(sku,on_hand) VALUES(?,?) "
                "ON CONFLICT(sku) DO UPDATE SET on_hand=excluded.on_hand, version=version+1",
                (sku, on_hand),
            )

    def restock(self, sku: str, quantity: int) -> None:
        if quantity <= 0:
            raise InvalidQuantityError("Restock quantity must be positive")
        with self.db.transaction() as c:
            cur = c.execute(
                "UPDATE stock SET on_hand = on_hand + ?, version = version + 1 WHERE sku = ?",
                (quantity, sku),
            )
            if cur.rowcount == 0:
                raise UnknownSkuError(sku)

    # --------------------------------------------------------------- queries
    def availability(self, sku: str) -> dict:
        row = self.db.conn.execute(
            "SELECT on_hand, reserved, version FROM stock WHERE sku=?", (sku,)
        ).fetchone()
        if row is None:
            raise UnknownSkuError(sku)
        return {
            "sku": sku,
            "on_hand": row["on_hand"],
            "reserved": row["reserved"],
            "available": row["on_hand"] - row["reserved"],
            "version": row["version"],
        }

    def get_order(self, order_ref: str) -> list[Reservation]:
        rows = self.db.conn.execute(
            "SELECT * FROM reservation WHERE order_ref=? ORDER BY sku", (order_ref,)
        ).fetchall()
        return [Reservation(**dict(r)) for r in rows]

    # ----------------------------------------------------------------- reserve
    def reserve(self, order_ref: str, items: Iterable[ReservationItem]) -> list[Reservation]:
        """Atomically reserve every line of an order (all-or-nothing).

        Idempotent: replaying the same order_ref returns the existing hold
        instead of double-reserving (safe for client/webhook retries).
        """
        if not order_ref:
            raise ValueError("order_ref is required")
        lines = _validate(list(items))
        now = self._now()
        expires = now + self.ttl_seconds

        with self.db.transaction() as c:
            existing = c.execute(
                "SELECT * FROM reservation WHERE order_ref=? ORDER BY sku", (order_ref,)
            ).fetchall()
            if existing:
                if all(r["status"] in (ACTIVE, CONFIRMED) for r in existing):
                    return [Reservation(**dict(r)) for r in existing]
                raise ReservationStateError(
                    f"Order {order_ref!r} already finished as released/expired; use a new order reference"
                )

            for line in lines:
                cur = c.execute(
                    "UPDATE stock SET reserved = reserved + :q, version = version + 1 "
                    "WHERE sku = :sku AND on_hand - reserved >= :q",
                    {"q": line.quantity, "sku": line.sku},
                )
                if cur.rowcount == 0:  # either unknown SKU or not enough stock
                    row = c.execute(
                        "SELECT on_hand - reserved AS avail FROM stock WHERE sku=?", (line.sku,)
                    ).fetchone()
                    if row is None:
                        raise UnknownSkuError(line.sku)  # txn rolls back earlier lines
                    raise InsufficientStockError(line.sku, line.quantity, row["avail"])
                c.execute(
                    "INSERT INTO reservation(order_ref,sku,quantity,status,created_at,expires_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (order_ref, line.sku, line.quantity, ACTIVE, now, expires),
                )
            rows = c.execute(
                "SELECT * FROM reservation WHERE order_ref=? ORDER BY sku", (order_ref,)
            ).fetchall()
        return [Reservation(**dict(r)) for r in rows]

    # ----------------------------------------------------------------- confirm
    def confirm(self, order_ref: str) -> list[Reservation]:
        """Payment succeeded: convert the hold into a permanent stock deduction."""
        now = self._now()
        too_late = False
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT * FROM reservation WHERE order_ref=? ORDER BY sku", (order_ref,)
            ).fetchall()
            if not rows:
                raise ReservationStateError(f"No reservation found for order {order_ref!r}")
            if all(r["status"] == CONFIRMED for r in rows):
                return [Reservation(**dict(r)) for r in rows]  # idempotent
            if any(r["status"] != ACTIVE for r in rows):
                raise ReservationStateError(
                    f"Order {order_ref!r} cannot be confirmed (status: "
                    f"{sorted({r['status'] for r in rows})})"
                )
            if any(r["expires_at"] <= now for r in rows):
                self._release_rows(c, rows, EXPIRED)  # lazily expire; commit below
                too_late = True
            else:
                for r in rows:
                    cur = c.execute(
                        "UPDATE reservation SET status=? WHERE id=? AND status=?",
                        (CONFIRMED, r["id"], ACTIVE),
                    )
                    if cur.rowcount != 1:
                        raise ReservationStateError("Reservation changed concurrently; retry")
                    c.execute(
                        "UPDATE stock SET on_hand = on_hand - :q, reserved = reserved - :q, "
                        "version = version + 1 WHERE sku = :sku",
                        {"q": r["quantity"], "sku": r["sku"]},
                    )
        if too_late:
            raise ReservationStateError(f"Reservation for order {order_ref!r} has expired")
        return self.get_order(order_ref)

    # ----------------------------------------------------------------- release
    def release(self, order_ref: str) -> int:
        """Customer abandoned checkout / payment failed. Returns units returned to stock."""
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT * FROM reservation WHERE order_ref=? AND status=?", (order_ref, ACTIVE)
            ).fetchall()
            return self._release_rows(c, rows, RELEASED)

    # ------------------------------------------------------------------ expiry
    def release_expired(self, batch_size: int = 500) -> int:
        """Release every ACTIVE reservation whose TTL has passed.

        Safe to run from many workers at once: the status flip is a guarded
        UPDATE (WHERE status='ACTIVE'), so a hold is returned to stock exactly once.
        """
        now = self._now()
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT * FROM reservation WHERE status=? AND expires_at<=? "
                "ORDER BY expires_at LIMIT ?",
                (ACTIVE, now, batch_size),
            ).fetchall()
            return self._release_rows(c, rows, EXPIRED)

    @staticmethod
    def _release_rows(c, rows, new_status: str) -> int:
        units = 0
        for r in rows:
            cur = c.execute(
                "UPDATE reservation SET status=? WHERE id=? AND status=?",
                (new_status, r["id"], ACTIVE),
            )
            if cur.rowcount == 1:  # only the winner of the race returns the stock
                c.execute(
                    "UPDATE stock SET reserved = reserved - ?, version = version + 1 WHERE sku = ?",
                    (r["quantity"], r["sku"]),
                )
                units += r["quantity"]
        return units
