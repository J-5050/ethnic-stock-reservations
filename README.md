# stockres — Stock Reservation Module for a D2C Ethnic-Wear Brand

Reserve stock against orders, **never oversell under concurrent requests**, and **automatically
release expired holds**. Pure Python 3.10+ standard library — no dependencies, no services to start.

![Passing test report](docs/test-report.png)

## Features

| Requirement | Where |
|---|---|
| Concurrency-safe reservation (optimistic atomic guard + DB write-lock + `CHECK` constraint) | `stockres/service.py`, `stockres/db.py` |
| Background job releasing stale reservations | `stockres/janitor.py` (`ExpiryJanitor`) |
| Tests simulating parallel orders (threads **and** OS processes) | `tests/test_concurrency.py` |
| India locale: ₹ with lakh/crore grouping, IST, `DD/MM/YYYY` | `stockres/locale_in.py` |
| Design note (data model, algorithms, edge cases) | [`docs/DESIGN.md`](docs/DESIGN.md) |

## Setup

```bash
git clone <your-repo-url> ethnic-stock-reservations
cd ethnic-stock-reservations
python3 --version        # needs 3.10+
# (optional) python3 -m venv .venv && source .venv/bin/activate
```
There is nothing to `pip install`.

## Run the tests

```bash
python3 -m unittest discover -v          # 37 tests, ~2 s
python3 run_report.py                    # pretty report -> test-report.txt + docs/test-report.png
# pytest users: `pip install pytest && pytest -v` also works (tests are plain unittest classes)
```

## Run the demo

```bash
python3 demo.py
```
Ten customers race for 3 bridal lehengas → exactly 3 win; after 16 simulated minutes the janitor
returns the abandoned stock. Output is formatted the Indian way (`₹12,50,000.00`, `14/12/2026 07:50:10 PM IST`).

## Usage

```python
from stockres import Database, ReservationService, ReservationItem, ExpiryJanitor, InsufficientStockError
from stockres.locale_in import format_inr

svc = ReservationService(Database("stock.db"), ttl_seconds=15 * 60)
svc.upsert_product("SAREE-001", "Banarasi Silk Saree", price_paise=18_50_000, on_hand=25)   # ₹18,500.00

ExpiryJanitor(svc, interval_seconds=30).start()          # background sweeper (daemon thread)

try:
    svc.reserve("ORD-1001", [ReservationItem("SAREE-001", 2)])   # idempotent per order_ref
except InsufficientStockError as e:
    print(e)                                                      # "... requested 2, available 0"

svc.confirm("ORD-1001")     # payment succeeded -> permanent deduction
svc.release("ORD-1002")     # payment failed / cart abandoned -> stock returned
```

Money is **integer paise** everywhere (`format_inr(1850000) -> '₹18,500.00'`); never pass floats.

## Project layout

```
stockres/
  service.py    reserve / confirm / release / release_expired (core logic)
  db.py         SQLite schema + per-thread connections + BEGIN IMMEDIATE transactions
  janitor.py    background expiry thread
  locale_in.py  ₹ / lakh-crore / IST / DD-MM-YYYY helpers
  errors.py     typed domain errors
tests/          concurrency, expiry, service-behaviour and locale tests
docs/DESIGN.md  design note
demo.py         30-second walkthrough
run_report.py   test report + screenshot generator
```

## How "no overselling" is guaranteed

1. **Atomic guard:** `UPDATE stock SET reserved = reserved + q WHERE sku=? AND on_hand - reserved >= q` —
   check-and-take is one indivisible statement (no read-then-write race).
2. **Serialised writers:** `BEGIN IMMEDIATE` transactions; multi-SKU orders lock in sorted SKU order (no deadlocks).
3. **DB constraint:** `CHECK (reserved <= on_hand)` rejects an oversell even if application code regresses.

I verified the tests have teeth: removing layers 1–2 (check-then-act without a lock) makes
`test_200_buyers_race_for_25_pieces` fail, with the layer-3 `CHECK` constraint firing.

## Configuration

| Option | Default | Meaning |
|---|---|---|
| `ReservationService(ttl_seconds=…)` | 900 (15 min) | How long a hold lasts |
| `ExpiryJanitor(interval_seconds=…)` | 30 | Sweep frequency |
| `release_expired(batch_size=…)` | 500 | Max holds released per sweep |
| `Database(path, busy_timeout_ms=…)` | 30000 | Wait for a write lock before erroring |

## Production notes

SQLite keeps this runnable anywhere; for multi-server deployments port the same SQL to PostgreSQL
(see "Trade-offs" in the design note).
