# Design Note — Stock Reservation Module

**Problem.** A D2C ethnic-wear store sells limited pieces (a bridal lehenga may have 3 units).
During a festive sale (Diwali, wedding season) hundreds of checkouts race for the same SKU.
We must (1) hold stock while the customer pays, (2) never sell a unit twice, and (3) give
abandoned holds back automatically.

## 1. Data model

| Table | Key columns | Purpose |
|---|---|---|
| `product` | `sku` PK, `name`, `price_paise` | Catalogue. Money = **integer paise** (never floats). |
| `stock` | `sku` PK, `on_hand`, `reserved`, `version` | Counters. `available = on_hand − reserved`. `CHECK (reserved <= on_hand)`. |
| `reservation` | `id`, `order_ref`, `sku`, `quantity`, `status`, `created_at`, `expires_at`, `UNIQUE(order_ref, sku)` | One hold per order line. Times are **UTC epoch seconds**. |

Reservation lifecycle:

```
            reserve()                confirm() (before expires_at)
 (none) ───────────────► ACTIVE ───────────────────────────────► CONFIRMED   (on_hand −= q, reserved −= q)
                           │ release()  (payment failed / cart abandoned)
                           ├──────────────────────────────────► RELEASED     (reserved −= q)
                           │ expires_at <= now  (janitor or lazy check)
                           └──────────────────────────────────► EXPIRED      (reserved −= q)
```

Invariant (asserted in every concurrency test):
`stock.reserved == SUM(quantity) of ACTIVE reservations` and `0 ≤ reserved ≤ on_hand`.

## 2. Key algorithms

**Reserve (optimistic, atomic guard).** No read-then-write. One statement checks and takes stock:

```sql
UPDATE stock SET reserved = reserved + :q, version = version + 1
 WHERE sku = :sku AND on_hand - reserved >= :q;
```
`rowcount == 0` ⇒ unknown SKU or insufficient stock ⇒ raise. The check and the decrement are one
indivisible operation, so two buyers of the last piece cannot both succeed. The `version` column
is bumped on every change so callers/caches can detect staleness.

**Defence in depth (three independent layers).**
1. Guarded conditional `UPDATE` (the correctness core).
2. `BEGIN IMMEDIATE` write transactions — writers queue instead of deadlocking on lock upgrades.
3. `CHECK (reserved <= on_hand)` — the database itself refuses an oversell even if app code regresses.
   (The mutation test in the README shows layer 3 firing when layers 1–2 are removed.)

**Multi-item orders** are all-or-nothing: lines run in one transaction, SKUs are processed in
**sorted order** (consistent lock ordering ⇒ no deadlock), and any failing line rolls back the rest.

**Expiry.** `release_expired()` selects `ACTIVE` rows with `expires_at <= now` and flips each with
`UPDATE … SET status='EXPIRED' WHERE id=? AND status='ACTIVE'`. Only the caller whose UPDATE matches a
row returns the units to stock, so N concurrent sweepers release each hold **exactly once**.
`ExpiryJanitor` runs this on a daemon thread every `interval` seconds; errors are logged and retried,
and `stop()` is immediate (Event wait, not `sleep`).

**Confirm** is also guarded by status and by time: a hold past its TTL can't be confirmed even if the
janitor hasn't run yet (it is lazily expired, and the stock becomes sellable again).

## 3. Edge cases handled

* Oversell race on last unit (threads **and** separate OS processes) — tested.
* Retried/duplicated requests with the same `order_ref` → idempotent, reserves once.
* Re-using the ref of a released/expired order → `ReservationStateError` (forces a fresh ref).
* Same SKU repeated in one order → lines merged.
* Zero / negative / fractional / boolean quantities, empty orders, unknown SKUs → typed errors.
* Failure on line N of a multi-line order → earlier lines rolled back.
* Reserve racing with the sweeper; two sweepers racing each other → counters stay consistent.
* Boundary: a hold expires when `now >= expires_at`.
* Confirmed orders are never expired; `confirm`/`release` are idempotent.
* Janitor crash-resilience (exception in a sweep doesn't kill the loop).
* Clock is injectable ⇒ expiry tests are deterministic (no sleeping for 15 minutes).

## 4. India-locale rules (`stockres/locale_in.py`)

* **Money:** integer paise internally; rendered `₹12,34,567.50` (lakh/crore grouping), plus `₹2.50 Cr` / `₹12.35 Lakh` short forms. Passing a float raises `TypeError`.
* **Dates/times:** stored in UTC, displayed in **IST (UTC+05:30)** as `DD/MM/YYYY` and `DD/MM/YYYY hh:mm:ss AM/PM IST`; input parsing is day-first only. India has no DST, so a fixed offset is exact and avoids a tzdata dependency.
* **Numbers:** Indian digit grouping everywhere a count is shown (errors, logs, CLI).

## 5. Trade-offs / scaling notes

* SQLite is used for zero-setup reproducibility; it serialises writers per database. For production,
  the same SQL ports to PostgreSQL (`UPDATE … WHERE available >= q` is atomic under READ COMMITTED; replace
  `BEGIN IMMEDIATE` with a normal transaction and run the janitor with `FOR UPDATE SKIP LOCKED`).
* Per-SKU row contention is the only hotspot; hot SKUs can be sharded into buckets if ever needed.
* TTL is configurable (`ttl_seconds`, default 15 min).
