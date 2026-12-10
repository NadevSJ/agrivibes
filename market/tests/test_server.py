"""The MCP surface and the answers, in memory: no network, no port."""

from datetime import date

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from market_mcp.server import create_server, week_of

# A Wednesday. Last week ran from Monday 30 November to Sunday 6 December 2026.
TODAY = date(2026, 12, 9)
mcp = create_server(today=lambda: TODAY)


async def call(tool: str, **arguments) -> dict:
    async with Client(mcp) as client:
        result = await client.call_tool(tool, arguments)
    assert isinstance(result.structured_content, dict)
    return result.structured_content


async def test_the_server_offers_two_read_only_tools_and_says_the_prices_are_made_up():
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        instructions = client.instructions or ""

    assert list(tools) == ["get_price", "get_guaranteed_price"]
    assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools.values())
    weeks = tools["get_price"].input_schema["properties"]["weeks_ago"]
    assert (weeks["minimum"], weeks["maximum"], weeks["default"]) == (1, 6, 1)
    assert "Made-up practice prices" in instructions


async def test_last_weeks_price_comes_with_its_unit_and_its_week():
    price = await call("get_price", variety="Nadu")

    assert price == {
        "variety": "Nadu",
        "weeks_ago": 1,
        "week_start": "2026-11-30",
        "week_end": "2026-12-06",
        "price_rs_per_kg": 112.0,
        "unit": "rupees per kg",
        "made_up": True,
    }


async def test_an_older_week_and_another_variety():
    price = await call("get_price", variety="Samba", weeks_ago=6)

    assert price["price_rs_per_kg"] == 131.0
    assert (price["week_start"], price["week_end"]) == ("2026-10-26", "2026-11-01")


async def test_capitals_and_the_word_rice_do_not_matter():
    price = await call("get_price", variety=" nadu RICE ", weeks_ago=2)

    assert (price["variety"], price["price_rs_per_kg"]) == ("Nadu", 109.0)


async def test_the_guaranteed_price():
    assert await call("get_guaranteed_price", variety="Samba") == {
        "variety": "Samba",
        "guaranteed_rs_per_kg": 125.0,
        "unit": "rupees per kg",
        "made_up": True,
    }


async def test_an_unknown_variety_is_an_error_that_names_the_known_ones_never_a_guess():
    known = r"No prices for 'Keeri Samba'\. Known varieties: Nadu, Samba\."
    with pytest.raises(ToolError, match=known):
        await call("get_price", variety="Keeri Samba")
    with pytest.raises(ToolError, match="Known varieties"):
        await call("get_guaranteed_price", variety="Basmati")


@pytest.mark.parametrize("weeks_ago", [0, 7])
async def test_a_week_outside_the_six_is_refused(weeks_ago):
    with pytest.raises(ToolError, match="weeks_ago"):
        await call("get_price", variety="Nadu", weeks_ago=weeks_ago)


def test_last_week_is_monday_to_sunday_whatever_the_day():
    for day in range(7, 14):  # every day of the week starting Monday 7 December 2026
        assert week_of(1, date(2026, 12, day)) == (date(2026, 11, 30), date(2026, 12, 6))
