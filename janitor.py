"""Background job that periodically releases stale (expired) reservations."""
from __future__ import annotations

import logging
import threading

from .locale_in import format_datetime, format_number
from .service import ReservationService

log = logging.getLogger("stockres.janitor")


class ExpiryJanitor:
    """Daemon thread that calls ReservationService.release_expired() every
    `interval_seconds`. Failures are logged and retried on the next tick; the
    loop never dies. `stop()` is prompt because it waits on an Event, not sleep().
    """

    def __init__(self, service: ReservationService, interval_seconds: float = 30.0):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self._service = service
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.total_released_units = 0

    def run_once(self) -> int:
        released = self._service.release_expired()
        if released:
            self.total_released_units += released
            log.info(
                "Released %s unit(s) of expired stock at %s",
                format_number(released),
                format_datetime(self._service._clock()),
            )
        return released

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 - keep the sweeper alive
                log.exception("Expiry sweep failed; will retry")
            self._stop.wait(self._interval)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="expiry-janitor", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
