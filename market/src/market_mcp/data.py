"""The price file, prices.json: each variety's price for 6 weeks, and its guaranteed price.

Every number in it is made up for practice, and the file says so in its note.
"""

import json
from dataclasses import dataclass
from importlib.resources import files


@dataclass(frozen=True)
class PriceBook:
    """Everything in the price file, checked once when the server starts."""

    note: str  # says that the prices are made up
    unit: str  # "rupees per kg"
    weekly: dict[tuple[str, int], float]  # (variety, weeks_ago) -> the price that week
    guaranteed: dict[str, float]  # variety -> the guaranteed price

    @property
    def varieties(self) -> list[str]:
        """The varieties, in alphabetical order: Nadu and Samba."""
        return sorted(self.guaranteed)

    @property
    def weeks(self) -> int:
        """How many weeks the file covers: 6."""
        return max(weeks_ago for _, weeks_ago in self.weekly)


def load_prices(text: str | None = None) -> PriceBook:
    """Reads prices.json, or JSON text a test passes, and checks that no week is missing.

    Raises:
        ValueError: If a variety lacks a week's price, or a row is there twice.
    """
    if text is None:
        text = files("market_mcp").joinpath("prices.json").read_text(encoding="utf-8")
    raw = json.loads(text)
    weekly = {(r["variety"], int(r["weeks_ago"])): float(r["rs_per_kg"]) for r in raw["weekly"]}
    guaranteed = {variety: float(price) for variety, price in raw["guaranteed"].items()}
    book = PriceBook(note=raw["note"], unit=raw["unit"], weekly=weekly, guaranteed=guaranteed)
    weeks = range(1, book.weeks + 1)
    gaps = [(v, w) for v in book.varieties for w in weeks if (v, w) not in weekly]
    if gaps or len(weekly) != len(raw["weekly"]):
        problem = gaps or "a row is there twice"
        raise ValueError(f"prices.json needs exactly one price per variety and week: {problem}")
    return book
