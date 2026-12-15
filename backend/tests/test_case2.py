"""Case 2: dependable specialists. Settings that refuse bad values, a time limit, a missing list, and a tool cache."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.advisory.prompts import SYSTEM_PROMPT as ADVISORY_PROMPT
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.weather import build_weather_agent
from agrivibe.config import Settings
from agrivibe.core.mcp import FieldSat
from agrivibe.core.toolcache import ToolCache
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService, missing_from, with_missing_note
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


class BrokenAgent:
    """A specialist whose FieldSat call fails the way it does when the server stops in the middle of a question."""

    def __init__(self, name: str):
        self.name = name

    async def ainvoke(self, *args, **kwargs):
        raise RuntimeError("Client failed to connect: All connection attempts failed")


def use_orchestrator(
    vector_store, timeout_s, weather_agent=None, farm_context_agent=None, advisory_agent=None, **replies
):
    """Like test_chat.use_orchestrator, with a time limit, and slow or broken agents in place of real ones."""
    names = ["orchestrator", "weather", "farm_context", "knowledge", "advisory"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        weather_agent or build_weather_agent(models["weather"], fieldsat),
        farm_context_agent or build_farm_context_agent(models["farm_context"], fieldsat),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        advisory_agent or build_advisory_agent(models["advisory"]),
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
    assert body["answer"].startswith("The weather information is unavailable right now.")
    assert body["findings"]["weather"] == {
        "summary": "This agent did not answer within 0.2 seconds, so it was stopped.",
        "data": {},
        "status": "timed_out",
    }
    assert body["missing"] == ["weather"]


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
    assert body["missing"] == ["farm_context"]


def test_the_slow_demo_field_is_stopped_at_the_limit(client, vector_store):
    slow_field = {**REQUIREMENTS, "field_id": "SL-PADDY-SLOW"}
    use_orchestrator(
        vector_store,
        timeout_s=0.5,
        orchestrator=[
            calls(("save_requirements", slow_field)),
            calls(("ask_farm_context_agent", {"task": "NDVI trend over 14 days"})),
            AIMessage(content="The satellite information did not arrive in time."),
        ],
        farm_context=[calls(("get_satellite_analysis", {"field_id": "SL-PADDY-SLOW", "comparison_days": 14}))],
    )

    started = time.monotonic()
    body = chat(client, "Is field SL-PADDY-SLOW stressed?")

    assert time.monotonic() - started < 3  # the fake FieldSat would take 60 seconds
    assert body["findings"]["farm_context"]["status"] == "timed_out"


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


# ---------- the missing list ----------


def test_fieldsat_stopping_mid_question_is_named_in_missing(client, vector_store):
    use_orchestrator(
        vector_store,
        timeout_s=5,
        weather_agent=BrokenAgent("weather_agent"),
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(
                ("ask_farm_context_agent", {"task": "NDVI trend over 14 days"}),
                ("ask_weather_agent", {"task": "Rain last week and next 48 hours"}),
            ),
            AIMessage(content="Your field got less green. The weather information is unavailable right now."),
        ],
        farm_context=[
            calls(("get_satellite_analysis", {"field_id": MINNERIYA, "comparison_days": 14})),
            AIMessage(content="NDVI fell 15.2% in 14 days."),
        ],
    )

    response = client.post("/chat", json={"message": "Is my Minneriya field stressed?", "user_id": "farmer-001"})
    body = response.json()

    assert response.status_code == 200  # no crash
    assert body["missing"] == ["weather"]
    assert body["findings"]["weather"]["status"] == "failed"
    assert body["findings"]["farm_context"]["status"] == "ok"
    assert body["answer"].endswith("Not available for this answer: the weather data.")


def test_a_failed_fieldsat_tool_is_named_in_missing(client, vector_store):
    sat_fail = {**REQUIREMENTS, "field_id": "SL-PADDY-SAT-FAIL"}
    use_orchestrator(
        vector_store,
        timeout_s=5,
        orchestrator=[
            calls(("save_requirements", sat_fail)),
            calls(("ask_farm_context_agent", {"task": "NDVI trend over 14 days"})),
            AIMessage(content="The satellite information is unavailable right now."),
        ],
        farm_context=[
            calls(("get_satellite_analysis", {"field_id": "SL-PADDY-SAT-FAIL", "comparison_days": 14})),
            AIMessage(content="The satellite source is unavailable."),
        ],
    )

    body = chat(client, "Is field SL-PADDY-SAT-FAIL stressed?")

    # The agent answered, but FieldSat did not: no data, so the information is missing.
    assert body["findings"]["farm_context"]["status"] == "failed"
    assert body["findings"]["farm_context"]["data"] == {}
    assert body["missing"] == ["farm_context"]


def test_when_every_specialist_works_missing_is_empty(client, vector_store):
    use_orchestrator(
        vector_store,
        timeout_s=5,
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(
                ("ask_farm_context_agent", {"task": "NDVI trend over 14 days"}),
                ("ask_weather_agent", {"task": "Rain last week and next 48 hours"}),
            ),
            AIMessage(content="Your field got less green in the last two weeks, and more heavy rain is coming."),
        ],
        farm_context=[
            calls(("get_satellite_analysis", {"field_id": MINNERIYA, "comparison_days": 14})),
            AIMessage(content="NDVI fell 15.2% in 14 days."),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="46 mm of rain expected in 48 hours."),
        ],
    )

    body = chat(client, "Is my Minneriya field stressed?")

    assert body["missing"] == []
    assert body["answer"] == "Your field got less green in the last two weeks, and more heavy rain is coming."
    assert {f["status"] for f in body["findings"].values()} == {"ok"}


def test_a_timed_out_advisory_agent_is_named_in_missing(client, vector_store):
    use_orchestrator(
        vector_store,
        timeout_s=0.2,
        advisory_agent=SlowAgent("advisory_agent", seconds=5),
        orchestrator=[
            calls(("save_requirements", REQUIREMENTS)),
            calls(("ask_advisory_agent", {"decision": "Should the farmer spray fungicide this week?"})),
        ],
    )

    body = chat(client, "Should I spray fungicide on my Minneriya field this week?")

    assert body["answer"].startswith("This agent did not answer within 0.2 seconds")
    assert body["missing"] == ["advisory"]
    assert body["answer"].endswith("Not available for this answer: the final recommendation.")


def test_missing_lists_names_in_order_and_the_note_reads_well():
    findings = {
        "weather": {"summary": "", "data": {}, "status": "timed_out"},
        "knowledge": {"summary": "", "data": {"found": False}, "status": "ok"},
        "farm_context": {"summary": "", "data": {}, "status": "failed"},
    }

    missing = missing_from(findings)

    assert missing == ["farm_context", "weather"]
    assert with_missing_note("Answer.", missing) == (
        "Answer.\n\nNot available for this answer: the satellite data and the weather data."
    )
    assert with_missing_note("Answer.", []) == "Answer."


def test_without_satellite_data_the_advice_says_to_check_the_field_first():
    # Eval item case2-decision-slow: with no satellite data, some answers never told the farmer to check the field.
    assert "check the field itself before relying on this advice" in ADVISORY_PROMPT


def test_without_farm_context_evidence_the_advice_says_nothing_about_satellite_data():
    # Full eval run after #27: sell-or-wait answers, which never ask for satellite data, said it was missing.
    assert "If there is no farm_context evidence at all, the question did not need it" in ADVISORY_PROMPT


def test_fieldsat_stopped_before_the_fields_are_looked_up_does_not_fail_the_turn(client, vector_store):
    models = {name: ScriptedChatModel(replies=[]) for name in ["weather", "farm_context", "knowledge", "advisory"]}
    fieldsat = asyncio.run(load_fake_fieldsat())

    async def unreachable() -> dict:
        raise RuntimeError("Client failed to connect: All connection attempts failed")

    stopped = StructuredTool.from_function(coroutine=unreachable, name="list_fields", description="List every field.")
    fieldsat = FieldSat(
        tools=[stopped, *[t for t in fieldsat.tools if t.name != "list_fields"]], instructions=fieldsat.instructions
    )
    orchestrator = ScriptedChatModel(
        replies=[
            calls(("list_fields", {})),
            AIMessage(content="I cannot reach the field service right now, so I cannot look up your field."),
        ]
    )
    agent = build_orchestrator(
        orchestrator,
        fieldsat,
        build_weather_agent(models["weather"], fieldsat),
        build_farm_context_agent(models["farm_context"], fieldsat),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        build_advisory_agent(models["advisory"]),
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
        specialist_timeout_s=5,
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)

    response = client.post("/chat", json={"message": "Is my field stressed?", "user_id": "farmer-001"})
    body = response.json()

    assert response.status_code == 200  # the turn finishes instead of failing
    assert body["answer"] == "I cannot reach the field service right now, so I cannot look up your field."
    assert body["tools_called"] == ["list_fields"]
    assert "FieldSat could not be reached" in orchestrator.received[1][-1].text  # what the model was told


# ---------- the tool cache ----------


class FakeClock:
    """A clock the test moves forward by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def count_calls(fieldsat, tool_name: str) -> list[str]:
    """Counts the real FieldSat calls of one tool: each call adds its field_id to the list."""
    tool = next(t for t in fieldsat.tools if t.name == tool_name)
    real_call, called = tool.coroutine, []

    async def counted(**arguments):
        called.append(arguments["field_id"])
        return await real_call(**arguments)

    tool.coroutine = counted
    return called


def weather_turns(*fields):
    """Scripted replies for one weather question per field, each one in a new conversation."""
    replies = {"orchestrator": [], "weather": []}
    for field in fields:
        replies["orchestrator"] += [
            calls(("save_requirements", {**REQUIREMENTS, "field_id": field})),
            calls(("ask_weather_agent", {"task": "Rain last week"})),
            AIMessage(content=f"Here is the rain on {field}."),
        ]
        replies["weather"] += [
            calls(("get_weather_context", {"field_id": field})),
            AIMessage(content="112 mm of rain in the last 7 days."),
        ]
    return replies


def use_cached_weather(vector_store, ttl_s, clock, *fields):
    """The real Weather Agent with a ToolCache, behind POST /chat. Returns the list of real FieldSat calls."""
    models = {name: ScriptedChatModel(replies=replies) for name, replies in weather_turns(*fields).items()}
    fieldsat = asyncio.run(load_fake_fieldsat())
    called = count_calls(fieldsat, "get_weather_context")
    cache = ToolCache(ttl_s, clock=clock)
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        build_weather_agent(models["weather"], fieldsat, cache=cache),
        build_farm_context_agent(ScriptedChatModel(replies=[]), fieldsat, cache=cache),
        build_fieldoracle_agent(ScriptedChatModel(replies=[]), vector_store),
        build_advisory_agent(ScriptedChatModel(replies=[])),
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
        specialist_timeout_s=5,
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)
    return called


def test_the_same_weather_question_twice_calls_fieldsat_once(client, vector_store):
    called = use_cached_weather(vector_store, 600, FakeClock(), MINNERIYA, MINNERIYA)

    first = chat(client, "Has it rained on my Minneriya field?")
    second = chat(client, "Has it rained on my Minneriya field?")

    assert called == [MINNERIYA]  # the second answer came from the cache
    assert second["findings"]["weather"]["data"] == first["findings"]["weather"]["data"]
    assert second["findings"]["weather"]["status"] == "ok"


def test_a_different_field_is_not_served_from_the_cache(client, vector_store):
    called = use_cached_weather(vector_store, 600, FakeClock(), MINNERIYA, "SL-PADDY-POOR")

    chat(client, "Has it rained on my Minneriya field?")
    chat(client, "Has it rained on field SL-PADDY-POOR?")

    assert called == [MINNERIYA, "SL-PADDY-POOR"]


def test_a_failed_call_is_never_stored(client, vector_store):
    called = use_cached_weather(vector_store, 600, FakeClock(), "SL-PADDY-WEATHER-FAIL", "SL-PADDY-WEATHER-FAIL")

    first = chat(client, "Has it rained on field SL-PADDY-WEATHER-FAIL?")
    second = chat(client, "Has it rained on field SL-PADDY-WEATHER-FAIL?")

    assert called == ["SL-PADDY-WEATHER-FAIL", "SL-PADDY-WEATHER-FAIL"]  # asked the server again
    assert first["missing"] == second["missing"] == ["weather"]


def test_an_entry_older_than_the_lifetime_is_fetched_again(client, vector_store):
    clock = FakeClock()
    called = use_cached_weather(vector_store, 60, clock, MINNERIYA, MINNERIYA)

    chat(client, "Has it rained on my Minneriya field?")
    clock.now += 61  # a minute and a second later
    chat(client, "Has it rained on my Minneriya field?")

    assert called == [MINNERIYA, MINNERIYA]


def test_a_lifetime_of_0_turns_the_cache_off(client, vector_store):
    called = use_cached_weather(vector_store, 0, FakeClock(), MINNERIYA, MINNERIYA)

    chat(client, "Has it rained on my Minneriya field?")
    chat(client, "Has it rained on my Minneriya field?")

    assert called == [MINNERIYA, MINNERIYA]


def test_the_key_is_the_tool_name_plus_its_inputs():
    one = ToolCache.key({"name": "get_satellite_analysis", "args": {"field_id": MINNERIYA, "comparison_days": 14}})
    same = ToolCache.key({"name": "get_satellite_analysis", "args": {"comparison_days": 14, "field_id": MINNERIYA}})
    other = ToolCache.key({"name": "get_weather_context", "args": {"field_id": MINNERIYA}})

    assert one == same  # the order of the inputs does not matter
    assert one != other


def test_a_stored_result_cannot_be_changed_by_whoever_reads_it():
    cache = ToolCache(600, clock=FakeClock())
    call = {"name": "get_weather_context", "args": {"field_id": MINNERIYA}, "id": "call-1"}
    reply = ToolMessage(
        content="112 mm",
        artifact={"structured_content": {"note": "as FieldSat sent it"}},
        tool_call_id="call-1",
        name="get_weather_context",
    )

    async def handler(request):
        return reply

    first = asyncio.run(cache.awrap_tool_call(SimpleNamespace(tool_call=call), handler))
    first.artifact["structured_content"]["note"] = "edited by the fence"
    second = asyncio.run(cache.awrap_tool_call(SimpleNamespace(tool_call={**call, "id": "call-2"}), handler))

    assert second.artifact["structured_content"]["note"] == "as FieldSat sent it"
    assert second.tool_call_id == "call-2"  # the reply belongs to the new call
