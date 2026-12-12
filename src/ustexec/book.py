"""Order-by-order (L3) book for one CME instrument, rebuilt from Databento MBO records.

Prices are int64 in units of 1e-9 (Databento fixed precision). Book changes come only from
Add, Cancel, Modify and Clear records; Trade and Fill records are informational (on CME every
fill is followed by a Cancel or Modify of the resting order).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

UNDEF_PRICE = np.iinfo(np.int64).max
F_LAST = 128
F_SNAPSHOT = 32


@dataclass(slots=True)
class Level:
    orders: dict[int, int] = field(default_factory=dict)  # order_id -> size, in time priority
    qty: int = 0


@dataclass(slots=True)
class Book:
    bids: dict[int, Level] = field(default_factory=dict)
    asks: dict[int, Level] = field(default_factory=dict)
    where: dict[int, tuple[bool, int]] = field(default_factory=dict)  # order_id -> (is_bid, price)
    best_bid: int = 0
    best_ask: int = 0  # 0 = empty side

    def clear(self) -> None:
        self.bids.clear()
        self.asks.clear()
        self.where.clear()
        self.best_bid = 0
        self.best_ask = 0

    def _side(self, is_bid: bool) -> dict[int, Level]:
        return self.bids if is_bid else self.asks

    def _refresh_best(self, is_bid: bool) -> None:
        if is_bid:
            self.best_bid = max(self.bids) if self.bids else 0
        else:
            self.best_ask = min(self.asks) if self.asks else 0

    def order_size(self, oid: int) -> int:
        loc = self.where.get(oid)
        if loc is None:
            return 0
        return self._side(loc[0])[loc[1]].orders[oid]

    def add(self, oid: int, is_bid: bool, price: int, size: int) -> None:
        if price == UNDEF_PRICE or size <= 0:
            return
        side = self._side(is_bid)
        lvl = side.get(price)
        if lvl is None:
            lvl = Level()
            side[price] = lvl
            if is_bid and price > self.best_bid:
                self.best_bid = price
            elif not is_bid and (self.best_ask == 0 or price < self.best_ask):
                self.best_ask = price
        lvl.orders[oid] = size
        lvl.qty += size
        self.where[oid] = (is_bid, price)

    def remove(self, oid: int, size: int | None = None) -> None:
        """Cancel ``size`` (all if None or >= resting size) of an order."""
        loc = self.where.get(oid)
        if loc is None:
            return
        is_bid, price = loc
        side = self._side(is_bid)
        lvl = side[price]
        cur = lvl.orders[oid]
        cut = cur if size is None or size >= cur else size
        lvl.qty -= cut
        if cut == cur:
            del lvl.orders[oid]
            del self.where[oid]
            if not lvl.orders:
                del side[price]
                if price in (self.best_bid, self.best_ask):
                    self._refresh_best(is_bid)
        else:
            lvl.orders[oid] = cur - cut

    def modify(self, oid: int, is_bid: bool, price: int, size: int) -> None:
        """CME priority: a price change or a size increase sends the order to the back."""
        loc = self.where.get(oid)
        if loc is None:
            self.add(oid, is_bid, price, size)
            return
        _, old_price = loc
        lvl = self._side(loc[0])[old_price]
        cur = lvl.orders[oid]
        if price == old_price and size <= cur:
            lvl.orders[oid] = size
            lvl.qty -= cur - size
            if size == 0:
                self.remove(oid)
            return
        self.remove(oid)
        self.add(oid, is_bid, price, size)

    def level_qty(self, is_bid: bool, price: int) -> int:
        lvl = self._side(is_bid).get(price)
        return lvl.qty if lvl is not None else 0

    def prices(self, is_bid: bool) -> list[int]:
        """Prices from the best outward."""
        return sorted(self._side(is_bid), reverse=is_bid)
