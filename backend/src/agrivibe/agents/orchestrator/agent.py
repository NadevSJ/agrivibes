from langchain.agents import create_agent
from langchain.agents.middleware import ToolErrorMiddleware
from langchain_core.language_models import BaseChatModel
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer

from agrivibe.agents.orchestrator.memory import AgriVibeState, FarmerContext, remember_the_farm
from agrivibe.agents.orchestrator.prompts import SYSTEM_PROMPT
from agrivibe.agents.orchestrator.tools import make_specialist_tools, save_requirements
from agrivibe.core.guardrails import record
from agrivibe.core.mcp import FieldSat, pick_tools


def fieldsat_unavailable(error: Exception, request) -> str:
    """Case 2: FieldSat stopped before list_fields ran. The orchestrator reads this, so the turn does not fail."""
    record("tool_error", f"{request.tool_call['name']}: {type(error).__name__}")
    return "FieldSat could not be reached, so fields cannot be looked up right now. Tell the farmer."


def build_orchestrator(
    model: BaseChatModel,
    fieldsat: FieldSat,
    weather_agent,
    farm_context_agent,
    knowledge_agent,
    advisory_agent,
    market_agent=None,
    checkpointer: Checkpointer = None,
    store: BaseStore | None = None,
    guardrails=(),
    specialist_timeout_s: float | None = None,
):
    """Builds the orchestrator: the one agent the farmer talks to.

    It works out what the farmer needs and calls the specialists as tools. Only the
    orchestrator keeps the conversation; every specialist starts fresh on each call.

    Args:
        model: The chat model that decides which specialists to call and writes the reply.
        fieldsat: The FieldSat server's tools and instructions. The orchestrator keeps list_fields,
            to find the farmer's field, and its prompt ends with the server's instructions.
        weather_agent: Built by build_weather_agent.
        farm_context_agent: Built by build_farm_context_agent.
        knowledge_agent: Built by build_fieldoracle_agent, without a checkpointer.
        advisory_agent: Built by build_advisory_agent.
        market_agent: Case 1. Built by build_market_agent, or None if the market server was not running.
        checkpointer: Saves each thread's state (messages, requirements, findings), so the
            farmer can ask follow-up questions.
        store: Long-term memory shared by every thread. Holds each farmer's saved field.
        guardrails: Middleware that runs before the rest (Lesson 3): moderation, PII redaction, call limits.
        specialist_timeout_s: Case 2. The most seconds one specialist may take. None: no limit.

    Returns:
        A compiled agent graph. Run it with `ainvoke`, a `thread_id` and a `FarmerContext`.
    """
    tools = [
        *pick_tools(fieldsat.tools, "list_fields"),
        save_requirements,
        *make_specialist_tools(
            weather_agent,
            farm_context_agent,
            knowledge_agent,
            advisory_agent,
            market_agent=market_agent,
            timeout_s=specialist_timeout_s,
        ),
    ]
    return create_agent(
        model,
        tools=tools,
        system_prompt=fieldsat.prompt(SYSTEM_PROMPT),
        # The specialists catch their own errors (tools.py). list_fields is the orchestrator's own FieldSat call.
        middleware=[*guardrails, ToolErrorMiddleware(fieldsat_unavailable, tools=["list_fields"]), remember_the_farm],
        state_schema=AgriVibeState,
        context_schema=FarmerContext,
        checkpointer=checkpointer,
        store=store,
        name="orchestrator",
    )
