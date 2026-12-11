"""Case 1: the fifth specialist. The market server's tools, the Market Agent, its routing, and the market down."""

import asyncio
import logging

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.advisory.prompts import SYSTEM_PROMPT as ADVISORY_PROMPT
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.market import build_market_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.orchestrator.prompts import SYSTEM_PROMPT as ORCHESTRATOR_PROMPT
from agrivibe.agents.weather import build_weather_agent
from agrivibe.core.mcp import load_market, load_market_if_running
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService
from tests.fakes import ScriptedChatModel, load_fake_fieldsat, load_fake_market
from tests.test_case2 import BrokenAgent
from tests.test_chat import MINNERIYA, calls

BUILT = object()  # use_orchestrator's default: the real Market Agent, on the fake market server
LAST_WEEK_NADU = {
    "variety": "Nadu",
    "weeks_ago": 1,
    "week_start": "2026-11-30",
    "week_end": "2026-12-06",
    "price_rs_per_kg": 112.0,
    "unit": "rupees per kg",
    "made_up": True,
}
SELL = {"field_id": MINNERIYA, "crop": "paddy", "problem": "sell the harvest now or wait", "timeframe": "two weeks"}


def use_orchestrator(vector_store, market_agent=BUILT, **replies):
    """The real agents, each with a scripted model, plus the Market Agent, behind POST /chat."""
    names = ["orchestrator", "weather", "farm_context", "knowledge", "advisory", "market"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    if market_agent is BUILT:
        market_agent = build_market_agent(models["market"], asyncio.run(load_fake_market()))
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        build_weather_agent(models["weather"], fieldsat),
        build_farm_context_agent(models["farm_context"], fieldsat),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        build_advisory_agent(models["advisory"]),
        market_agent,
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)
    return models


def ask(client, message):
    return client.post("/chat", json={"message": message, "user_id": "farmer-001"}).json()


PRICE_QUESTION = {
    "orchestrator": [
        calls(("ask_market_agent", {"question": "What was the price of Nadu rice last week?"})),
        AIMessage(content="Nadu sold for 112 rupees per kg last week (30 Nov to 6 Dec 2026). Practice data."),
    ],
    "market": [
        calls(("get_price", {"variety": "Nadu", "weeks_ago": 1})),
        AIMessage(content="Nadu: 112 rupees per kg, week of 2026-11-30 to 2026-12-06. Practice data, made up."),
    ],
}


# ---------- the market server's tools, loaded like FieldSat's ----------


def test_the_market_tools_load_like_fieldsat_and_the_prompt_names_the_server():
    market = asyncio.run(load_fake_market())

    assert [tool.name for tool in market.tools] == ["get_price", "get_guaranteed_price"]
    assert "The market server's instructions for its tools" in market.prompt("You report prices.")


def test_an_unreachable_market_server_says_how_to_start_it():
    with pytest.raises(RuntimeError, match="uv run market-mcp --port 8002"):
        asyncio.run(load_market("http://127.0.0.1:9/mcp"))


def test_the_app_starts_without_the_market_server(caplog):
    with caplog.at_level(logging.WARNING, logger="agrivibe.core.mcp"):
        market = asyncio.run(load_market_if_running("http://127.0.0.1:9/mcp"))

    assert market is None
    assert "prices are unavailable" in caplog.text


# ---------- the Market Agent behind /chat ----------


def test_a_price_question_asks_the_market_agent_only(client, vector_store):
    use_orchestrator(vector_store, **PRICE_QUESTION)

    body = ask(client, "What was the price of Nadu rice last week?")

    assert body["tools_called"] == ["ask_market_agent"]
    assert body["findings"]["market"]["status"] == "ok"
    assert body["findings"]["market"]["data"] == {"prices": [LAST_WEEK_NADU]}
    assert body["missing"] == []


def test_the_finding_holds_the_servers_numbers_never_the_models(client, vector_store):
    replies = {**PRICE_QUESTION, "market": [PRICE_QUESTION["market"][0], AIMessage(content="Nadu: 115 rupees per kg.")]}
    use_orchestrator(vector_store, **replies)

    body = ask(client, "What was the price of Nadu rice last week?")

    assert body["findings"]["market"]["data"]["prices"][0]["price_rs_per_kg"] == 112.0  # from the server
    assert body["findings"]["market"]["summary"] == "Nadu: 115 rupees per kg."  # the model's words, kept apart


def test_sell_or_wait_asks_market_and_weather_then_advisory_with_both_as_evidence(client, vector_store):
    models = use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("save_requirements", SELL)),
            calls(
                ("ask_market_agent", {"question": "Nadu and Samba prices for the last three weeks, and guaranteed"}),
                ("ask_weather_agent", {"task": "Rain in the last week and the next 48 hours"}),
            ),
            calls(("ask_advisory_agent", {"decision": "Should the farmer sell the harvest now or wait two weeks?"})),
        ],
        market=[
            calls(("get_price", {"variety": "Nadu", "weeks_ago": 1}), ("get_price", {"variety": "Nadu", "weeks_ago": 3}),
                  ("get_guaranteed_price", {"variety": "Nadu"})),
            AIMessage(content="Nadu rose from 107 to 112 rupees per kg in three weeks. Guaranteed: 120."),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="46 mm of rain expected in 48 hours."),
        ],
        advisory=[AIMessage(content="Wait: prices are rising (market), and heavy rain is due (weather).")],
    )

    body = ask(client, "Should I sell my harvest now or wait two weeks? My field is Minneriya.")

    assert body["tools_called"] == ["save_requirements", "ask_market_agent", "ask_weather_agent", "ask_advisory_agent"]
    assert len(body["findings"]["market"]["data"]["prices"]) == 3
    evidence = models["advisory"].received[0][-1].text
    assert "market:" in evidence and "weather:" in evidence
    assert body["answer"].startswith("Wait: prices are rising")


# ---------- the market server down: unavailable, never a made-up price ----------


def test_a_market_server_that_stops_is_named_in_missing(client, vector_store):
    use_orchestrator(
        vector_store,
        market_agent=BrokenAgent("market_agent"),
        orchestrator=[
            calls(("ask_market_agent", {"question": "What was the price of Nadu rice last week?"})),
            AIMessage(content="Price information is unavailable right now, so I cannot give you a price."),
        ],
    )

    body = ask(client, "What was the price of Nadu rice last week?")

    assert body["findings"]["market"]["status"] == "failed"
    assert body["missing"] == ["market"]
    assert body["answer"].endswith("Not available for this answer: the price data.")


def test_without_the_market_server_at_startup_prices_are_unavailable(client, vector_store):
    use_orchestrator(
        vector_store,
        market_agent=None,
        orchestrator=[
            calls(("ask_market_agent", {"question": "What was the price of Nadu rice last week?"})),
            AIMessage(content="Price information is unavailable right now."),
        ],
    )

    body = ask(client, "What was the price of Nadu rice last week?")

    assert "was not running when AgriVibe started" in body["findings"]["market"]["summary"]
    assert body["missing"] == ["market"]


def test_an_unknown_variety_is_failed_not_guessed(client, vector_store):
    use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("ask_market_agent", {"question": "What was the price of Keeri Samba last week?"})),
            AIMessage(content="I have no price for Keeri Samba."),
        ],
        market=[
            calls(("get_price", {"variety": "Keeri Samba", "weeks_ago": 1})),
            AIMessage(content="The market server has no prices for Keeri Samba, only Nadu and Samba."),
        ],
    )

    body = ask(client, "What was the price of Keeri Samba last week?")

    assert body["findings"]["market"] == {
        "summary": "The market server has no prices for Keeri Samba, only Nadu and Samba.",
        "data": {},
        "status": "failed",
    }
    assert body["missing"] == ["market"]


# ---------- the routing rules ----------


def test_the_routing_rules_send_prices_to_the_market_agent_and_keep_the_others():
    assert '"What was the price of Nadu rice last week?": ask_market_agent only' in ORCHESTRATOR_PROMPT
    assert "ask_market_agent and ask_weather_agent, then ask_advisory_agent on its own" in ORCHESTRATOR_PROMPT
    assert '"What is the urea rate for Bg 352?": ask_knowledge_agent only' in ORCHESTRATOR_PROMPT
    assert "(market)" in ADVISORY_PROMPT and "guaranteed price" in ADVISORY_PROMPT
