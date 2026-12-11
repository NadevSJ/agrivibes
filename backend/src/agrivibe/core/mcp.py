"""The MCP servers' tools, loaded as LangChain tools, and their instructions for using them.

FieldSat (built in Level 6 Lesson 3) runs as its own process. This app never imports
its code: it asks the server which tools it has, over MCP, when the app starts.

How to use the tools (which one to call first, what each argument means) is the server's
business, because only the server knows when its tools change. So the agents' own prompts
never describe the tools: each tool's description and argument schema come from the server,
and the server's instructions are added to the prompt of every agent that uses FieldSat.

Case 1 adds a second server, market-mcp, loaded the same way. AgriVibe starts without it if
it is not running: the Market Agent then reports prices as unavailable.
"""

import logging
import warnings
from dataclasses import dataclass
from typing import cast

from fastmcp import Client, FastMCP
from langchain.tools import BaseTool

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # langchain.mcp is marked beta; the warning is expected
    from langchain.mcp import MCPAdapter

logger = logging.getLogger(__name__)

START_FIELDSAT = "uv run fieldsat --demo --transport http --port 8001"
START_MARKET = "uv run market-mcp --port 8002"


@dataclass
class McpServer:
    """What an MCP server sent when the app connected: FieldSat's, or the market server's (Case 1)."""

    tools: list[BaseTool]  # one LangChain tool per server tool, with the server's descriptions
    instructions: str  # the server's own guidance on its tools. Empty if it sent none.
    name: str = "FieldSat"  # how the prompt names the server

    def prompt(self, system_prompt: str) -> str:
        """Returns an agent's system prompt with the server's instructions after it."""
        if not self.instructions:
            return system_prompt
        return (
            f"{system_prompt}\n\n"
            f"The {self.name} server's instructions for its tools (you may have only some of them):\n"
            f"{self.instructions}"
        )


# The original name: FieldSat was the only server, and the rest of the app still calls it that.
FieldSat = McpServer


async def load_server(url: str | FastMCP, name: str, how_to_start: str) -> McpServer:
    """Connects to an MCP server and reads its tools and its instructions.

    Raises:
        RuntimeError: If the server cannot be reached. The message says how to start it.
    """
    try:
        async with MCPAdapter(url) as adapter:
            tools = await adapter.list_tools()
            # Sent once, when the session starts, so it is read while still connected.
            client = cast(Client, adapter.client)  # one server gives one client, never a ClientGroup
            return McpServer(tools=tools, instructions=client.instructions or "", name=name)
    except Exception as error:
        raise RuntimeError(f"Could not reach the {name} MCP server at {url}. {how_to_start}") from error


async def load_fieldsat(url: str | FastMCP) -> FieldSat:
    """Connects to the FieldSat MCP server and reads its tools and its instructions.

    The tools remember where the server is, so they still work after this function
    returns: each call opens a session, runs the tool on the server and closes it.

    Args:
        url: The server's Streamable HTTP endpoint, for example http://127.0.0.1:8001/mcp.
            Tests pass a FastMCP server instead, which is reached in memory.

    Returns:
        The server's tools (list_fields, get_satellite_analysis and get_weather_context)
        and the instructions it sent when the session started.

    Raises:
        RuntimeError: If the server cannot be reached.
    """
    return await load_server(url, "FieldSat", f"Start it from your Level 6 Lesson 3 repo with: {START_FIELDSAT}")


async def load_market(url: str | FastMCP) -> McpServer:
    """Case 1: connects to the market server the same way, for get_price and get_guaranteed_price.

    Raises:
        RuntimeError: If the server cannot be reached.
    """
    return await load_server(url, "market", f"Start it from the market folder with: {START_MARKET}")


async def load_market_if_running(url: str | FastMCP) -> McpServer | None:
    """Case 1: the market server, or None if it is not running, so AgriVibe still starts without it."""
    try:
        return await load_market(url)
    except RuntimeError as error:
        logger.warning(
            "Without the market server, prices are unavailable until AgriVibe restarts with it running. %s", error
        )
        return None


def pick_tools(tools: list[BaseTool], *names: str) -> list[BaseTool]:
    """Returns the tools with these names, in that order.

    Each agent gets only the tools it needs. A name the server does not offer raises
    a KeyError, so a renamed tool fails at startup rather than in the middle of a chat.

    Args:
        tools: Every tool the server offers.
        names: The tools to keep.

    Returns:
        The named tools.
    """
    by_name = {tool.name: tool for tool in tools}
    return [by_name[name] for name in names]
