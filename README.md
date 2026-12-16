# AgriVibe

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose v2
- OpenAI and Pinecone API keys
- Copernicus Data Space OAuth client credentials

## Run locally

```bash
cd fieldsat
uv sync
cp .env.example .env
uv run fieldsat --transport http --port 8001
```

```bash
cd market
uv sync
uv run market-mcp --port 8002
```

```bash
cd backend
uv sync
cp .env.example .env
uv run fastapi dev
```

```bash
cd frontend
uv sync
cp .env.example .env
AGRIVIBE_BACKEND_MODE=lesson2 uv run python app.py
```

## Run with Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
```

The app runs at http://localhost:7860.

## A separate key for moderation (optional)

Before any model call, the orchestrator sends the farmer's message to OpenAI's moderation model. If your
`OPENAI_API_KEY` may not call it and gets `403 Forbidden`, set `OPENAI_MODERATION_API_KEY` in `.env` (or in
`backend/.env`) to a second key that may: only the moderation check uses it. Left empty, the check uses
`OPENAI_API_KEY`. If the check cannot run, the message still goes through and the trace records
`moderation_unavailable`. `MODERATION=false` turns the check off.

## Tests

```bash
cd backend && uv run pytest
cd frontend && uv run pytest
cd fieldsat && uv run pytest
cd market && uv run pytest
```

## Case 2: dependable specialists

AgriVibe keeps answering when a specialist is slow or broken, says plainly what is missing, and does not
repeat the same FieldSat lookup again and again.

| Setting                | Default | What it does                                                                                                                |
| ---------------------- | ------- | --------------------------------------------------------------------------------------------------------------------------- |
| `SPECIALIST_TIMEOUT_S` | `45`    | The most seconds one specialist may take: more than 0, at most 300. A slower one is stopped and reported as `timed_out`.    |
| `TOOL_CACHE_TTL_S`     | `600`   | How many seconds a read-only FieldSat result is reused: 0 to 86400. `0` turns the cache off. A failed call is never stored. |

A bad value stops the app at startup with a message that names the setting.

`POST /chat` also returns `missing`: the specialists whose information is missing from the answer, because
they failed or timed out. Every finding has a `status`: `ok`, `failed` or `timed_out`. When `missing` is not
empty, the answer ends with one line that names the missing information.

### Test Case 2

```bash
cd backend
uv run pytest tests/test_case2.py
uv run python -m evals.run_evals --set case2 --runs 2 --no-langfuse
```

By hand, with FieldSat in demo mode (`uv run fieldsat --demo --transport http --port 8001`):

- Put `SPECIALIST_TIMEOUT_S=8` in `backend/.env`, restart the backend, and ask
  "Should I apply urea on field SL-PADDY-SLOW this week?". FieldSat's satellite reply for this demo field
  takes 20 seconds, so the Farm Context Agent is stopped at 8 instead: the backend logs
  `farm_context_agent timed out after 8 s`, the answer says the satellite data is unavailable, and
  `missing` is `["farm_context"]`. The whole answer takes the 8 seconds plus the model calls before and
  after them, about 12 seconds less than without the limit.
- Ask a decision question about SL-PADDY-MINNERIYA in `/docs`, and stop FieldSat with Ctrl+C while it
  runs: no crash, and `missing` names the specialists that lost their data.
- Ask the same weather question twice: the backend log shows `tool cache hit` the second time.

## Case 1: the fifth specialist

A fifth specialist, the **Market Agent**, answers paddy price questions from a new MCP server,
`market-mcp`, in the `market` folder. Its prices are **made up** for practice: 2 varieties (Nadu
and Samba) over 6 weeks, in rupees per kg. They are not real market prices.

| Part                                                                 | Where                                       |
| -------------------------------------------------------------------- | ------------------------------------------- |
| The server and its two tools, `get_price` and `get_guaranteed_price` | `market/`                                   |
| Loading its tools at startup, the same way as FieldSat's             | `backend/src/agrivibe/core/mcp.py`          |
| The Market Agent                                                     | `backend/src/agrivibe/agents/market/`       |
| `ask_market_agent` and the routing rules                             | `backend/src/agrivibe/agents/orchestrator/` |

Routing: a price question goes to the Market Agent only. "Sell now or wait" goes to the Market and
Weather agents, then the Advisory Agent. Every other question is routed as before.

| Setting      | Default                     | What it does                                                                      |
| ------------ | --------------------------- | --------------------------------------------------------------------------------- |
| `MARKET_URL` | `http://127.0.0.1:8002/mcp` | Where the backend finds the market server. Compose sets `http://market:8002/mcp`. |

If the market server is not running when the backend starts, the backend still starts, and price
questions are answered as unavailable until it restarts with the server running. If the server
stops later, `missing` names `market`, and the answer says the price data is not available. It never
makes up a price. Both Case 2 protections cover the Market Agent too: the time limit, and the cache
for its read-only tools.

### Test Case 1

```bash
cd market && uv run pytest
cd backend && uv run pytest tests/test_case1.py
cd backend && uv run python -m evals.run_evals --set case1 --runs 2 --no-langfuse
```

By hand, with FieldSat, the market server and the backend running:

- "What was the price of Nadu rice last week?": `tools_called` is `["ask_market_agent"]`, and the
  answer gives the price with its unit and its week.
- "Should I sell my harvest now or wait two weeks? My field is Minneriya.": the Market and Weather
  agents, then the Advisory Agent.
- Stop the market server (Ctrl+C, or `docker compose stop market`), then ask a price question: the
  answer says prices are unavailable and gives no number, and `missing` is `["market"]`. Ask one the
  cache does not hold: a price stored in the last `TOOL_CACHE_TTL_S` seconds is still answered from
  memory. Restarting the backend first empties the cache.

## Documentation

- [Design of both cases](docs/extension.md): the problem, my design, where it plugs in, how I tested it, the alternatives, the trade-offs and one limitation.
- [Evaluation](docs/evaluation.md): the test suites, the eval runner and 17 manual scenarios on the live site.
- [Architecture](docs/architecture.md): the containers, the agents and two real questions step by step, as diagrams; the ports, the guardrails and what lives in memory.
- [Deployment](docs/deployment.md): how the live site runs on AWS EC2, how a merge reaches it, and how to build it again.
- [Demo video](https://youtu.be/CVl4KEMh4Po): both cases live in 7 minutes 40 seconds, unlisted on YouTube: every acceptance example, two failures and a Langfuse trace; the slow field runs on my laptop, in FieldSat's demo mode.
