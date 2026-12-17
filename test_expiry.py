import logging
import threading
import time
import unittest

from stockres import ExpiryJanitor, ReservationItem, ReservationService, ReservationStateError
from tests.helpers import ServiceTestCase


class TestExpiry(ServiceTestCase):
    def test_nothing_released_before_ttl(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        self.clock.advance(self.ttl - 1)
        self.assertEqual(self.svc.release_expired(), 0)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 4)

    def test_expired_reservations_return_to_stock(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        self.svc.reserve("O2", [ReservationItem("KURTA-RED-M", 3)])
        self.clock.advance(self.ttl)  # boundary: expires_at <= now counts as stale
        self.assertEqual(self.svc.release_expired(), 7)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["available"], 10)
        self.assertEqual({r.status for r in self.svc.get_order("O1")}, {"EXPIRED"})

    def test_sweep_is_idempotent(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        self.clock.advance(self.ttl + 5)
        self.assertEqual(self.svc.release_expired(), 4)
        self.assertEqual(self.svc.release_expired(), 0)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 0)

    def test_confirmed_orders_are_never_expired(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        self.svc.confirm("O1")
        self.clock.advance(self.ttl * 10)
        self.assertEqual(self.svc.release_expired(), 0)
        self.assertEqual(self.svc.availability("KURTA-RED-M")["on_hand"], 6)

    def test_confirm_after_ttl_fails_even_if_sweeper_has_not_run(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 4)])
        self.clock.advance(self.ttl + 1)
        with self.assertRaises(ReservationStateError):
            self.svc.confirm("O1")
        # the stale hold was released lazily, so stock is sellable again
        self.assertEqual(self.svc.availability("KURTA-RED-M")["available"], 10)

    def test_freed_stock_can_be_resold(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 10)])
        self.clock.advance(self.ttl + 1)
        self.svc.release_expired()
        self.svc.reserve("O2", [ReservationItem("KURTA-RED-M", 10)])
        self.assertEqual(self.svc.availability("KURTA-RED-M")["available"], 0)

    def test_batch_size_limits_one_sweep_but_all_eventually_released(self):
        for i in range(5):
            self.svc.reserve(f"O{i}", [ReservationItem("KURTA-RED-M", 1)])
        self.clock.advance(self.ttl + 1)
        self.assertEqual(self.svc.release_expired(batch_size=2), 2)
        self.assertEqual(self.svc.release_expired(batch_size=10), 3)

    def test_concurrent_sweepers_release_each_hold_exactly_once(self):
        for i in range(10):
            self.svc.reserve(f"O{i}", [ReservationItem("KURTA-RED-M", 1)])
        self.clock.advance(self.ttl + 1)
        totals, barrier = [], threading.Barrier(8)

        def sweep():
            barrier.wait()
            totals.append(self.svc.release_expired())

        ts = [threading.Thread(target=sweep) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(totals), 10, "each unit must be returned exactly once")
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 0)


class TestJanitorThread(ServiceTestCase):
    def test_background_thread_releases_stale_reservations(self):
        self.svc.reserve("O1", [ReservationItem("KURTA-RED-M", 6)])
        janitor = ExpiryJanitor(self.svc, interval_seconds=0.05)
        janitor.start()
        try:
            time.sleep(0.2)
            self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 6)  # not stale yet
            self.clock.advance(self.ttl + 1)
            deadline = time.time() + 5
            while time.time() < deadline and self.svc.availability("KURTA-RED-M")["reserved"]:
                time.sleep(0.05)
        finally:
            janitor.stop()
        self.assertEqual(self.svc.availability("KURTA-RED-M")["reserved"], 0)
        self.assertEqual(janitor.total_released_units, 6)

    def test_janitor_survives_errors_and_stops_promptly(self):
        calls = {"n": 0}

        class Flaky:
            _clock = staticmethod(lambda: 0)

            def release_expired(self):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("transient DB failure")
                return 0

        logging.disable(logging.CRITICAL)  # expected error, keep test output clean
        self.addCleanup(logging.disable, logging.NOTSET)
        j = ExpiryJanitor(Flaky(), interval_seconds=0.02)
        j.start()
        time.sleep(0.2)
        t0 = time.time()
        j.stop()
        self.assertLess(time.time() - t0, 1.0)
        self.assertGreater(calls["n"], 2, "loop must continue after an exception")


if __name__ == "__main__":
    unittest.main()
