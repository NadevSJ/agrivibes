"""Case 1: the Market Agent, the fifth specialist. It reads paddy prices from the market-mcp server."""

from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langgraph.runtime import Runtime
from pydantic import BaseModel

from agrivibe.agents.market.prompts import SYSTEM_PROMPT
from agrivibe.core.mcp import McpServer, pick_tools


class MarketReport(BaseModel):
    """The Market Agent's answer, found under `structured_response`."""

    summary: str  # the agent's last message, in its own words
    prices: list[dict[str, Any]]  # every reply the market server sent, exactly as sent. Empty if none.


class MarketPrices(AgentMiddleware):
    """Builds the MarketReport once the agent has finished, from the server's own replies.

    Like FieldSatReport: the numbers in the finding come from the server, never from the model.
    """

    def after_agent(self, state: AgentState, runtime: Runtime) -> dict:
        prices = [
            m.artifact["structured_content"]
            for m in state["messages"]
            if isinstance(m, ToolMessage) and m.status != "error" and m.artifact
        ]
        return {"structured_response": MarketReport(summary=state["messages"][-1].text, prices=prices)}


def build_market_agent(model: BaseChatModel, market: McpServer, guardrails=(), cache=None):
    """Builds the Market Agent: a week's paddy price and the guaranteed price, from market-mcp.

    Args:
        model: The chat model that reads the prices and writes the summary.
        market: The market server's tools and instructions. Its prompt ends with the instructions.
        guardrails: Middleware around the tool calls (Lesson 3), such as the tool-output fence.
        cache: Case 2. A ToolCache, or None. Prices are read-only, so a stored price is safe to reuse.

    Returns:
        A compiled agent graph. Run it with `ainvoke`; MCP tools are async. The result holds
        a `MarketReport` under `structured_response`.
    """
    return create_agent(
        model,
        tools=pick_tools(market.tools, "get_price", "get_guaranteed_price"),
        system_prompt=market.prompt(SYSTEM_PROMPT),
        # Both cases together: the shared cache sits closest to the tool, as in the FieldSat agents.
        middleware=[*guardrails, MarketPrices(), *([cache] if cache else [])],
        name="market_agent",
    )
