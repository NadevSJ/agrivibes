"""Build the MCP server: one FastMCP object with two read-only price tools."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from market_mcp import __version__
from market_mcp.data import PriceBook, load_prices

INSTRUCTIONS = (
    "Made-up practice prices for two paddy varieties, Nadu and Samba, in rupees per kg. "
    "get_price gives one week's price, where weeks_ago=1 is last week, up to 6. "
    "get_guaranteed_price gives the government's guaranteed price. Always state the unit and the "
    "week, and that the prices are practice data. Never give a price that a tool did not return."
)

# Hints for the client and the model: these tools only read. They enforce nothing.
READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

Variety = Annotated[
    str, Field(min_length=1, max_length=40, description="The paddy variety: Nadu or Samba")
]
WeeksAgo = Annotated[
    int, Field(ge=1, le=6, description="Which week: 1 is last week, 2 the week before, up to 6")
]


def colombo_today() -> date:
    """Today's date in Sri Lanka, whatever time zone the server runs in."""
    return datetime.now(ZoneInfo("Asia/Colombo")).date()


def week_of(weeks_ago: int, today: date) -> tuple[date, date]:
    """The Monday and the Sunday of the week `weeks_ago` weeks before this one. 1 is last week."""
    monday = today - timedelta(days=today.weekday(), weeks=weeks_ago)
    return monday, monday + timedelta(days=6)


def create_server(
    prices: PriceBook | None = None, today: Callable[[], date] = colombo_today
) -> FastMCP:
    """Builds the server. Tests pass their own clock, so "last week" never moves under them."""
    book = prices or load_prices()
    mcp = FastMCP(
        name="AgriVibe Market (practice data)",
        instructions=INSTRUCTIONS,
        version=__version__,
        # An unexpected error reaches the client as a short message. ToolError messages go in full.
        mask_error_details=True,
    )

    def known(variety: str) -> str:
        """The variety as the price file writes it, whatever the capitals or a trailing "rice"."""
        wanted = variety.strip().lower().removesuffix(" rice")
        for name in book.varieties:
            if wanted == name.lower():
                return name
        raise ToolError(f"No prices for {variety!r}. Known varieties: {', '.join(book.varieties)}.")

    @mcp.tool(name="get_price", title="Get a week's price", annotations=READ_ONLY)
    def get_price(variety: Variety, weeks_ago: WeeksAgo = 1) -> dict:
        """The average price paid for one paddy variety in one week, in rupees per kg.

        Practice data, made up: not a real market price.
        """
        name = known(variety)
        start, end = week_of(weeks_ago, today())
        return {
            "variety": name,
            "weeks_ago": weeks_ago,
            "week_start": start.isoformat(),
            "week_end": end.isoformat(),
            "price_rs_per_kg": book.weekly[(name, weeks_ago)],
            "unit": book.unit,
            "made_up": True,
        }

    @mcp.tool(name="get_guaranteed_price", title="Get the guaranteed price", annotations=READ_ONLY)
    def get_guaranteed_price(variety: Variety) -> dict:
        """The government's guaranteed purchase price for one paddy variety, in rupees per kg.

        Practice data, made up: not the real guaranteed price.
        """
        name = known(variety)
        return {
            "variety": name,
            "guaranteed_rs_per_kg": book.guaranteed[name],
            "unit": book.unit,
            "made_up": True,
        }

    return mcp
