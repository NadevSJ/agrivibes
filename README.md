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
