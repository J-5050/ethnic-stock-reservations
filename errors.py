"""Domain errors. Every failure the caller can act on has its own type."""
from .locale_in import format_number


class StockResError(Exception):
    """Base class for all module errors."""


class InvalidQuantityError(StockResError):
    """Quantity is not a positive whole number."""


class UnknownSkuError(StockResError):
    def __init__(self, sku: str):
        super().__init__(f"Unknown SKU: {sku!r}")
        self.sku = sku


class InsufficientStockError(StockResError):
    def __init__(self, sku: str, requested: int, available: int):
        super().__init__(
            f"Insufficient stock for {sku}: requested {format_number(requested)}, "
            f"available {format_number(available)}"
        )
        self.sku, self.requested, self.available = sku, requested, available


class ReservationStateError(StockResError):
    """Illegal transition, e.g. confirming an expired reservation."""
