"""Parallel-order simulations that prove no overselling."""
import multiprocessing as mp
import random
import threading
import unittest

from stockres import (
    Database,
    InsufficientStockError,
    ReservationItem,
    ReservationService,
    StockResError,
)
from tests.helpers import ServiceTestCase


def _run_parallel(n, target):
    """Start n threads behind a barrier so they hit the DB at the same instant."""
    barrier = threading.Barrier(n)
    results = [None] * n

    def wrapper(i):
        barrier.wait()
        try:
            results[i] = ("ok", target(i))
        except StockResError as exc:
            results[i] = ("err", exc)
        except Exception as exc:  # unexpected -> surface in the test
            results[i] = ("crash", exc)

    threads = [threading.Thread(target=wrapper, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return results


class TestNoOverselling(ServiceTestCase):
    def test_200_buyers_race_for_25_pieces(self):
        self.svc.upsert_product("SAREE-001", "Banarasi Silk Saree", 1_850_000, on_hand=25)

        def buy(i):
            # each thread uses its own connection via the thread-local Database
            return self.svc.reserve(f"ORD-{i}", [ReservationItem("SAREE-001", 1)])

        results = _run_parallel(200, buy)

        crashes = [r[1] for r in results if r[0] == "crash"]
        self.assertEqual(crashes, [], f"unexpected exceptions: {crashes[:3]}")
        wins = [r for r in results if r[0] == "ok"]
        losses = [r for r in results if r[0] == "err"]
        self.assertEqual(len(wins), 25, "exactly the available stock must be sold")
        self.assertEqual(len(losses), 175)
        self.assertTrue(all(isinstance(r[1], InsufficientStockError) for r in losses))
        a = self.assertInvariants("SAREE-001", expected_reserved=25)
        self.assertEqual(a["available"], 0)

    def test_random_quantities_never_exceed_stock(self):
        self.svc.upsert_product("LEHENGA-01", "Bridal Lehenga", 12_50_000_00, on_hand=100)
        rng = random.Random(42)
        qty = [rng.randint(1, 5) for _ in range(120)]

        def buy(i):
            return self.svc.reserve(f"ORD-{i}", [ReservationItem("LEHENGA-01", qty[i])])

        results = _run_parallel(120, buy)
        self.assertFalse([r for r in results if r[0] == "crash"])
        sold = sum(qty[i] for i, r in enumerate(results) if r[0] == "ok")
        self.assertLessEqual(sold, 100)
        self.assertInvariants("LEHENGA-01", expected_reserved=sold)
        self.assertGreaterEqual(sold, 95, "stock should be nearly exhausted")

    def test_multi_line_orders_are_atomic_and_deadlock_free(self):
        self.svc.upsert_product("DUPATTA-A", "Phulkari Dupatta", 89_900, on_hand=30)
        self.svc.upsert_product("JUTTI-B", "Kolhapuri Jutti", 129_900, on_hand=12)

        def buy(i):
            # alternate line order on purpose: sorting inside reserve() prevents deadlock
            items = [ReservationItem("DUPATTA-A", 2), ReservationItem("JUTTI-B", 1)]
            if i % 2:
                items.reverse()
            return self.svc.reserve(f"MULTI-{i}", items)

        results = _run_parallel(60, buy)
        self.assertFalse([r for r in results if r[0] == "crash"])
        wins = sum(1 for r in results if r[0] == "ok")
        self.assertEqual(wins, 12, "JUTTI-B (12 pcs) is the bottleneck")
        # all-or-nothing: no dupatta stock leaked by orders that failed on the jutti line
        self.assertInvariants("JUTTI-B", expected_reserved=12)
        self.assertInvariants("DUPATTA-A", expected_reserved=24)

    def test_same_order_replayed_concurrently_reserves_once(self):
        def buy(i):
            return self.svc.reserve("ORD-DUP", [ReservationItem("KURTA-RED-M", 3)])

        results = _run_parallel(20, buy)
        self.assertTrue(all(r[0] == "ok" for r in results))
        self.assertInvariants("KURTA-RED-M", expected_reserved=3)
        self.assertEqual(len(self.svc.get_order("ORD-DUP")), 1)

    def test_reserve_vs_release_expired_race_keeps_books_balanced(self):
        self.svc.upsert_product("SHERWANI-1", "Ivory Sherwani", 8_99_900, on_hand=40)
        for i in range(20):
            self.svc.reserve(f"OLD-{i}", [ReservationItem("SHERWANI-1", 1)])
        self.clock.advance(self.ttl + 1)  # all 20 are now stale

        def work(i):
            if i % 3 == 0:
                return self.svc.release_expired()
            return self.svc.reserve(f"NEW-{i}", [ReservationItem("SHERWANI-1", 1)])

        results = _run_parallel(30, work)
        self.assertFalse([r for r in results if r[0] == "crash"])
        # whatever the interleaving: stale stock freed exactly once, no negatives
        a = self.assertInvariants("SHERWANI-1")
        active = self.db.conn.execute(
            "SELECT COALESCE(SUM(quantity),0) FROM reservation "
            "WHERE sku='SHERWANI-1' AND status='ACTIVE'"
        ).fetchone()[0]
        self.assertEqual(a["reserved"], active, "stock.reserved must equal sum of ACTIVE holds")


def _proc_worker(db_path, sku, start_id, count, out):
    db = Database(db_path)
    svc = ReservationService(db, ttl_seconds=900)
    wins = 0
    for i in range(count):
        try:
            svc.reserve(f"P-{start_id}-{i}", [ReservationItem(sku, 1)])
            wins += 1
        except InsufficientStockError:
            pass
    out.put(wins)


class TestMultiProcess(ServiceTestCase):
    def test_four_processes_share_one_database_without_overselling(self):
        self.svc.upsert_product("ANARKALI-9", "Anarkali Suit", 3_49_900, on_hand=50)
        ctx = mp.get_context("spawn")
        out = ctx.Queue()
        procs = [
            ctx.Process(target=_proc_worker, args=(self.db_path, "ANARKALI-9", p, 40, out))
            for p in range(4)
        ]
        [p.start() for p in procs]
        wins = sum(out.get(timeout=120) for _ in procs)
        [p.join() for p in procs]
        self.assertEqual(wins, 50)
        self.assertInvariants("ANARKALI-9", expected_reserved=50)


if __name__ == "__main__":
    unittest.main()
