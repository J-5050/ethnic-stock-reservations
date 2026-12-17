import os
import tempfile
import unittest

from stockres import Database, ReservationService


class FakeClock:
    """Deterministic, manually advanced clock (epoch seconds)."""

    def __init__(self, start: float = 1_797_000_000):  # mid Dec 2026
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ServiceTestCase(unittest.TestCase):
    ttl = 900

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "stock.db")
        self.clock = FakeClock()
        self.db = Database(self.db_path)
        self.svc = ReservationService(self.db, ttl_seconds=self.ttl, clock=self.clock)
        self.svc.upsert_product("KURTA-RED-M", "Red Chanderi Kurta (M)", 249900, on_hand=10)

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def assertInvariants(self, sku, expected_reserved=None):
        a = self.svc.availability(sku)
        self.assertGreaterEqual(a["available"], 0, "OVERSOLD: available went negative")
        self.assertLessEqual(a["reserved"], a["on_hand"], "OVERSOLD: reserved > on_hand")
        if expected_reserved is not None:
            self.assertEqual(a["reserved"], expected_reserved)
        return a
