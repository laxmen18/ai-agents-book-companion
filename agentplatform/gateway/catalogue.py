"""catalogue.py: the models the gateway may call, and what they cost (97.2.1, 97.6).

Agents name models by platform name ("provider_a/large"); the catalogue maps
each to one pinned provider snapshot. Prices are versioned tables with
effective dates, and a call is priced by the table in force when it
completed. A record's cost is computed once, at write time, and never again.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from agentplatform.gateway.errors import Unsupported
from agentplatform.types import ModelRequest, Usage

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class PriceRef:
    table: str                    # a price table, e.g. "provider_a"
    sku: str                      # the line in it, e.g. "large"


@dataclass(frozen=True)
class ModelEntry:
    id: str                       # platform name: "provider_a/large"
    provider: str
    provider_model: str           # the pinned provider identifier, with snapshot date
    context_window: int
    max_output: int
    supports: frozenset[str]      # {"tools", "parallel_tools", "json_schema",
                                  #  "reasoning", "vision", "streaming"}
    cache: Literal["automatic", "explicit", "none"]
    cache_min_prefix: int         # tokens below which no caching happens
    price: PriceRef               # versioned price table entry (§97.6)
    deprecated_after: date | None # §76.6: known retirement date
    family: str                   # for prompt-compatibility and fallback rules


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens, under one version of one table."""
    version: str
    effective: datetime
    input: Decimal
    cached_input: Decimal
    output: Decimal

    def cost(self, usage: Usage) -> Decimal:
        uncached = usage.input_tokens - usage.cached_input_tokens
        usd = (uncached * self.input + usage.cached_input_tokens * self.cached_input
               + (usage.output_tokens + usage.reasoning_tokens) * self.output) / MILLION
        return usd.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)


class Catalogue:
    def __init__(self, entries: list[ModelEntry], prices: dict[str, list[Price]]):
        self.entries = {e.id: e for e in entries}
        # table/sku -> versions, oldest first
        self.prices = {k: sorted(v, key=lambda p: p.effective) for k, v in prices.items()}
        for e in entries:
            if self._key(e.price) not in self.prices:
                raise ValueError(f"{e.id}: no price table {e.price}")

    @staticmethod
    def _key(ref: PriceRef) -> str:
        return f"{ref.table}/{ref.sku}"

    def __getitem__(self, model_id: str) -> ModelEntry:
        return self.entries[model_id]

    def __contains__(self, model_id: str) -> bool:
        return model_id in self.entries

    def price(self, entry: ModelEntry, *, at: datetime) -> Price:
        """The version in force at `at`: the latest whose effective date is not after it."""
        in_force = [p for p in self.prices[self._key(entry.price)] if p.effective <= at]
        if not in_force:
            raise LookupError(f"no price for {entry.id} at {at.isoformat()}")
        return in_force[-1]

    def add_price(self, ref: PriceRef, price: Price) -> None:
        """A provider changed prices: a new version from its effective date.
        Earlier records keep the cost they were written with."""
        versions = self.prices.setdefault(self._key(ref), [])
        if any(p.version == price.version for p in versions):
            raise ValueError(f"price version {price.version} already exists")
        versions.append(price)
        versions.sort(key=lambda p: p.effective)

    def deprecated_soon(self, today: date, within_days: int = 60) -> list[ModelEntry]:
        return [e for e in self.entries.values() if e.deprecated_after
                and (e.deprecated_after - today).days <= within_days]


def check_supported(req: ModelRequest, entry: ModelEntry) -> None:
    missing = set(req.needs()) - set(entry.supports)
    if missing:
        raise Unsupported(entry.id, missing)


def entry(id: str, *, provider_model: str, window: int = 200_000, max_output: int = 8192,
          supports=("tools", "parallel_tools", "json_schema", "streaming"),
          cache: str = "automatic", cache_min_prefix: int = 1024, family: str | None = None,
          deprecated_after: date | None = None) -> ModelEntry:
    """A catalogue entry with the usual defaults, for configuration and tests."""
    provider, _, sku = id.partition("/")
    return ModelEntry(id=id, provider=provider, provider_model=provider_model,
                      context_window=window, max_output=max_output,
                      supports=frozenset(supports), cache=cache,
                      cache_min_prefix=cache_min_prefix, price=PriceRef(provider, sku),
                      deprecated_after=deprecated_after, family=family or provider)


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def price(version: str, input: str, cached: str, output: str,
          effective: datetime = EPOCH) -> Price:
    return Price(version, effective, Decimal(input), Decimal(cached), Decimal(output))
