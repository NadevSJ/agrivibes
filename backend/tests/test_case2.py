"""Case 2: dependable specialists. A time limit for each one, with settings that refuse bad values."""

import asyncio
import time

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.weather import build_weather_agent
from agrivibe.config import Settings
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService
from tests.fakes import ScriptedChatModel, load_fake_fieldsat
from tests.test_chat import MINNERIYA, REQUIREMENTS, calls, chat


class SlowAgent:
    """A specialist that needs `seconds` to answer, so the time limit has something to stop."""

    def __init__(self, name: str, seconds: float):
        self.name = name
        self.seconds = seconds
        self.cancelled = False

    async def ainvoke(self, *args, **kwargs):
        try:
            await asyncio.sleep(self.seconds)
        except asyncio.CancelledError:
            self.cancelled = True  # wait_for cancels the specialist when the limit runs out
            raise
        raise AssertionError("The time limit should have stopped this agent first.")


def use_orchestrator(vector_store, timeout_s, weather_agent=None, farm_context_agent=None, **replies):
    """Like test_chat.use_orchestrator, with a time limit, and slow agents in place of real ones."""
    names = ["orchestrator", "weather", "farm_context", "knowledge", "advisory"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        weather_agent or build_weather_agent(models["weather"], fieldsat),
        farm_context_agent or build_farm_context_agent(models["farm_context"], fieldsat),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        build_advisory_agent(models["advisory"]),
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
        specialist_timeout_s=timeout_s,
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)
    return models


# ---------- the two settings ----------


def test_settings_have_safe_defaults():
    settings = Settings(_env_file=None)

    assert settings.specialist_timeout_s == 45
    assert settings.tool_cache_ttl_s == 600


@pytest.mark.parametrize("value", ["0", "-3", "ten", "301"])
def test_a_bad_time_limit_stops_the_app_with_a_clear_message(monkeypatch, value):
    monkeypatch.setenv("SPECIALIST_TIMEOUT_S", value)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "specialist_timeout_s" in str(error.value)  # the message names the setting


@pytest.mark.parametrize("value", ["-1", "soon", "86401"])
def test_a_bad_cache_lifetime_stops_the_app_with_a_clear_message(monkeypatch, value):
    monkeypatch.setenv("TOOL_CACHE_TTL_S", value)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "tool_cache_ttl_s" in str(error.value)


def test_good_values_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("SPECIALIST_TIMEOUT_S", "8")
    monkeypatch.setenv("TOOL_CACHE_TTL_S", "0")

    settings = Settings(_env_file=None)

    assert settings.specialist_timeout_s == 8
    assert settings.tool_cache_ttl_s == 0  # 0 is allowed: it turns the cache off


# ---------- the time limit ----------


def test_a_slow_specialist_times_out_and_the_answer_still_comes_back(client, vector_store):
    slow = SlowAgent("weather_agent", seconds=5)
    use_orchestrator(
        vector_store,
        timeout_s=0.2,
        weather_agent=slow,
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(("ask_weather_agent", {"task": "Rain last week"})),
            AIMessage(content="The weather information is unavailable right now."),
        ],
    )

    started = time.monotonic()
    body = chat(client, "Has it rained on my Minneriya field?")

    assert time.monotonic() - started < 2  # stopped at the limit, not after 5 seconds
    assert slow.cancelled
    assert body["answer"] == "The weather information is unavailable right now."
    assert body["findings"]["weather"] == {
        "summary": "This agent did not answer within 0.2 seconds, so it was stopped.",
        "data": {},
    }


def test_one_slow_specialist_does_not_hold_up_the_other(client, vector_store):
    slow = SlowAgent("farm_context_agent", seconds=5)
    use_orchestrator(
        vector_store,
        timeout_s=0.5,
        farm_context_agent=slow,
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(
                ("ask_farm_context_agent", {"task": "NDVI trend over 14 days"}),
                ("ask_weather_agent", {"task": "Rain last week and next 48 hours"}),
            ),
            AIMessage(content="Heavy rain is coming. The satellite information is unavailable right now."),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="46 mm of rain expected in 48 hours."),
        ],
    )

    started = time.monotonic()
    body = chat(client, "Is my Minneriya field stressed?")

    assert time.monotonic() - started < 3
    assert body["findings"]["farm_context"]["summary"].startswith("This agent did not answer within 0.5 seconds")
    assert body["findings"]["weather"]["summary"] == "46 mm of rain expected in 48 hours."
    assert body["findings"]["weather"]["data"]["rainfall_forecast_next_48_hours_mm"] == 46.0


def test_a_specialist_within_the_limit_is_not_affected(client, vector_store):
    use_orchestrator(
        vector_store,
        timeout_s=5,
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(("ask_weather_agent", {"task": "Rain last week"})),
            AIMessage(content="112 mm of rain fell on your field in the last 7 days."),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="112 mm of rain in the last 7 days."),
        ],
    )

    body = chat(client, "Has it rained on my Minneriya field?")

    assert body["findings"]["weather"]["summary"] == "112 mm of rain in the last 7 days."
    assert body["findings"]["weather"]["data"]["rainfall_last_7_days_mm"] == 112.0
