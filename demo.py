"""Run:  python demo.py   — a 30-second tour with India-formatted output."""
import tempfile, os, threading, time

from stockres import (Database, ExpiryJanitor, InsufficientStockError,
                      ReservationItem, ReservationService)
from stockres.locale_in import format_datetime, format_inr, format_inr_words, format_number

tmp = tempfile.mkdtemp()
clock = [time.time()]
svc = ReservationService(Database(os.path.join(tmp, "demo.db")), ttl_seconds=900, clock=lambda: clock[0])
svc.upsert_product("LEHENGA-BRIDAL-01", "Zari Bridal Lehenga", 12_50_000_00, on_hand=3)
svc.upsert_product("KURTA-CHANDERI-M", "Chanderi Kurta (M)", 2_499_00, on_hand=1_20_000)

print(f"Now: {format_datetime(clock[0])}")
print(f"Lehenga price: {format_inr(12_50_000_00)}  ({format_inr_words(12_50_000_00)})")
print(f"Kurta stock: {format_number(svc.availability('KURTA-CHANDERI-M')['on_hand'])} pcs\n")

print("10 customers race for 3 lehengas...")
outcome = []
def buyer(i):
    try:
        svc.reserve(f"DEMO-{i}", [ReservationItem("LEHENGA-BRIDAL-01", 1)])
        outcome.append("reserved")
    except InsufficientStockError:
        outcome.append("sold out")
ts = [threading.Thread(target=buyer, args=(i,)) for i in range(10)]
[t.start() for t in ts]; [t.join() for t in ts]
print(f"  reserved={outcome.count('reserved')}  sold out={outcome.count('sold out')}")
print(f"  availability: {svc.availability('LEHENGA-BRIDAL-01')}\n")

print("Customers abandon checkout; 16 minutes pass; janitor sweeps...")
clock[0] += 16 * 60
j = ExpiryJanitor(svc, interval_seconds=0.1); j.start(); time.sleep(0.4); j.stop()
print(f"  released {j.total_released_units} unit(s) at {format_datetime(clock[0])}")
print(f"  availability: {svc.availability('LEHENGA-BRIDAL-01')}")
