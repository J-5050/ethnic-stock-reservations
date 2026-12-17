import unittest

from stockres import (
    InsufficientStockError,
    InvalidQuantityError,
    ReservationItem,
    ReservationStateError,
    UnknownSkuError,
)
from tests.helpers import ServiceTestCase


class TestReserveConfirmRelease(ServiceTestCase):
    def test_reserve_holds_stock_without_deducting_on_hand(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        a = self.svc.availability("KURTA-RED-M")
        self.assertEqual((a["on_hand"], a["reserved"], a["available"]), (10, 4, 6))

    def test_insufficient_stock_raises_with_details(self):
        with self.assertRaises(InsufficientStockError) as ctx:
            self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 11)])
        self.assertEqual(ctx.exception.available, 10)
        self.assertEqual(self.svc.get_order("O1"), [])

    def test_unknown_sku(self):
        with self.assertRaises(UnknownSkuError):
            self.svc.reserve("O1", [ReservationItem("NOPE", 1)])

    def test_invalid_quantities_rejected(self):
        for bad in (0, -3, 1.5, True):
            with self.assertRaises(InvalidQuantityError):
                self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", bad)])
        with self.assertRaises(InvalidQuantityError):
            self.svc.reserve("O1", [])

    def test_failed_line_rolls_back_whole_order(self):
        self.svc.upsert_product("JUTTI-B", "Jutti", 99_900, on_hand=1)
        with self.assertRaises(InsufficientStockError):
            self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 2), ReservationItem("JUTTI-B", 5)])
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 0)

    def test_duplicate_lines_for_same_sku_are_merged(self):
        res = self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 2), ReservationItem("KURTA-RED-M", 3)])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].quantity, 5)

    def test_reserve_is_idempotent(self):
        first = self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 2)])
        again = self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 2)])
        self.assertEqual([r.id for r in first], [r.id for r in again])
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 2)

    def test_confirm_deducts_on_hand_permanently(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 3)])
        self.svc.confirm("O1")
        a = self.svc.availability("KURTA-RED-M")
        self.assertEqual((a["on_hand"], a["reserved"], a["available"]), (7, 0, 7))
        self.svc.confirm("O1")  # idempotent
        self.assertEqual(self.svc.availability("KURTA-RED-M")["on_hand"], 7)

    def test_release_returns_stock_once(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 3)])
        self.assertEqual(self.svc.release("O1"), 3)
        self.assertEqual(self.svc.release("O1"), 0)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["available"], 10)

    def test_cannot_confirm_released_order(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 1)])
        self.svc.release("O1")
        with self.assertRaises(ReservationStateError):
            self.svc.confirm("O1")

    def test_cannot_reuse_ref_of_released_order(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 1)])
        self.svc.release("O1")
        with self.assertRaises(ReservationStateError):
            self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 1)])

    def test_restock_adds_sellable_units(self):
        self.svc.restock("KURTA-RED-M", 5)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["available"], 15)
        with self.assertRaises(UnknownSkuError):
            self.svc.restock("NOPE", 1)


if __name__ == "__main__":
    unittest.main()
