# AgriVibe architecture

AgriVibe with both of my cases. Case 2 makes every specialist dependable: a time limit, a missing list and a cache. Case 1 adds a fifth specialist, the Market Agent, with its own MCP server, market-mcp. The design of each case is in [extension.md](extension.md), and how the server is built is in [deployment.md](deployment.md).

## The containers

One EC2 server runs four containers with Docker Compose. Only the frontend publishes a port.

```mermaid
flowchart LR
  user(["Farmer's browser"])
  subgraph ec2["EC2 server, ap-southeast-2"]
    subgraph net["Compose network: services reach each other by name"]
      fe["frontend<br/>Gradio chat page"]
      be["backend<br/>FastAPI and the agents"]
      fs["fieldsat<br/>FieldSat MCP server, port 8001"]
      mk["market<br/>market-mcp, port 8002<br/>made-up practice prices"]
    end
    env[(".env on the server<br/>the keys, never in Git")]
  end
  openai["OpenAI<br/>chat model, embeddings<br/>and moderation"]
  pine[("Pinecone<br/>knowledge index<br/>and reranking")]
  lf["Langfuse<br/>production traces"]
  sat["Copernicus Sentinel-2<br/>and Open-Meteo"]
  user -->|"http, port 7860: the only public port"| fe
  fe -->|"http://backend:8000"| be
  be -->|"MCP, FIELDSAT_URL"| fs
  be -->|"MCP, MARKET_URL"| mk
  env -.-> be
  env -.-> fs
  be --> openai
  be --> pine
  be --> lf
  fs --> sat
```

The security group allows port 7860 from anywhere and port 22 from my IP only. The backend, FieldSat and market-mcp have no public port.

| Container | Port | Reached at                                  | Public            | Health check               | Keys it uses                                      |
| --------- | ---- | ------------------------------------------- | ----------------- | -------------------------- | ------------------------------------------------- |
| frontend  | 7860 | the server's address, port 7860             | Yes, the only one | `GET /` on port 7860       | None                                              |
| backend   | 8000 | `http://backend:8000` (`AGRIVIBE_API`)      | No                | `GET /health` on port 8000 | OpenAI, Pinecone, Langfuse, and my moderation key |
| fieldsat  | 8001 | `http://fieldsat:8001/mcp` (`FIELDSAT_URL`) | No                | a connection to port 8001  | Copernicus                                        |
| market    | 8002 | `http://market:8002/mcp` (`MARKET_URL`)     | No                | a connection to port 8002  | None: no `env_file`                               |

All four run as a non-root user, `app`, and restart unless I stop them (`restart: unless-stopped`). Compose starts them in order: fieldsat and market first, the backend once both are healthy, then the frontend once the backend is healthy.

## One question inside the backend

```mermaid
flowchart TB
  chat["POST /chat<br/>ChatService"] --> orch["Orchestrator<br/>routing rules and guardrails"]
  subgraph limit["Case 2: each ask_* tool runs its specialist inside asyncio.wait_for, SPECIALIST_TIMEOUT_S"]
    wea["Weather Agent"]
    farm["Farm Context Agent"]
    know["Knowledge Agent<br/>FieldOracle"]
    mkt["Market Agent<br/>Case 1"]
    adv["Advisory Agent<br/>last, on its own"]
  end
  orch --> wea
  orch --> farm
  orch --> know
  orch --> mkt
  orch --> adv
  cache["ToolCache, Case 2<br/>key: tool name and inputs<br/>TOOL_CACHE_TTL_S"]
  wea --> cache
  farm --> cache
  mkt --> cache
  cache -->|"on a miss"| fsat["FieldSat MCP"]
  cache -->|"on a miss"| mcp2["market-mcp"]
  know --> pine2[("Pinecone")]
  limit -.->|"one finding each: ok, failed or timed_out"| find["Findings for this turn"]
  find --> missing["missing list and one fixed line<br/>Case 2"]
```

Two links are left out of the picture to keep it readable: the orchestrator's own FieldSat call, `list_fields`, which `ToolErrorMiddleware` turns into a message instead of a crash when FieldSat is down (Case 2), and the Advisory Agent reading the findings as its evidence.

Where each box is in the code:

| Box                                                       | Code                                                                                    |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| ChatService, the missing list and the fixed line          | `backend/src/agrivibe/service/chatting.py`                                              |
| Orchestrator, its routing rules and `ToolErrorMiddleware` | `backend/src/agrivibe/agents/orchestrator/`                                             |
| The `ask_*` tools and the time limit                      | `backend/src/agrivibe/agents/orchestrator/tools.py`                                     |
| The five specialists                                      | `backend/src/agrivibe/agents/`: weather, farm_context, fieldoracle, market and advisory |
| ToolCache                                                 | `backend/src/agrivibe/core/toolcache.py`, made once in `dependencies.py`                |
| Loading FieldSat and market-mcp                           | `backend/src/agrivibe/core/mcp.py`, called from `main.py`                               |
| market-mcp                                                | `market/src/market_mcp/`                                                                |
| The four containers                                       | `compose.yaml`                                                                          |

Routing, from the orchestrator's prompt:

| Question                        | Specialists                                        |
| ------------------------------- | -------------------------------------------------- |
| Knowledge, such as a urea rate  | Knowledge only                                     |
| A price, such as Nadu last week | Market only                                        |
| The state of a field            | Farm Context and Weather                           |
| Selling now or later            | Market and Weather, then Advisory                  |
| Any other decision              | Farm Context, Weather and Knowledge, then Advisory |

Specialists that do not depend on each other are called in the same turn, so they run in parallel. When a decision needs the Advisory Agent, it comes last and on its own, and its answer goes straight to the farmer.

## Case 1, step by step: selling now or later

Row C1-2 of the manual evaluation, on the live site: "Should I sell my harvest now or wait two weeks? My field is Minneriya."

```mermaid
sequenceDiagram
  actor Farmer
  participant FE as frontend
  participant BE as backend: ChatService and orchestrator
  participant Mkt as Market Agent
  participant Wea as Weather Agent
  participant MCP as market-mcp
  participant FS as FieldSat
  participant Adv as Advisory Agent
  Farmer->>FE: Should I sell my harvest now or wait two weeks?
  FE->>BE: POST /chat
  BE->>FS: list_fields
  FS-->>BE: the farmer's fields
  BE->>BE: save_requirements: SL-PADDY-MINNERIYA, paddy
  par In the same turn, each inside SPECIALIST_TIMEOUT_S
    BE->>Mkt: ask_market_agent
    Mkt->>MCP: 8 lookups through ToolCache: 3 weeks of prices and the guaranteed price, for Nadu and Samba
    MCP-->>Mkt: each price with its unit, its week and made_up: true
    Mkt-->>BE: market finding, ok, built from the server's replies
  and
    BE->>Wea: ask_weather_agent
    Wea->>FS: get_weather_context through ToolCache
    FS-->>Wea: rain in the last 7 days and the next 48 hours
    Wea-->>BE: weather finding, ok
  end
  BE->>Adv: ask_advisory_agent, with both findings as evidence
  Adv-->>BE: one recommendation, reasons marked (market) and (weather)
  BE-->>FE: answer, tools_called, findings, missing: []
  FE-->>Farmer: Worked with 3 agents, then the answer
```

In the real run, one of the 8 lookups, last week's Nadu price, came from the cache, because row C1-1 had asked it a few minutes earlier. Nothing was missing, so the answer has no fixed line.

## Case 2, step by step: a slow field

Row C2-1 of the manual evaluation, on my laptop: FieldSat in demo mode, where the field `SL-PADDY-SLOW` takes 20 seconds to answer, and the backend with `SPECIALIST_TIMEOUT_S=8`, asked through `POST /chat` on the API page: "Should I apply urea on field SL-PADDY-SLOW this week?"

```mermaid
sequenceDiagram
  actor Farmer
  participant BE as backend: ChatService and orchestrator
  participant Farm as Farm Context Agent
  participant Wea as Weather Agent
  participant Know as Knowledge Agent
  participant FS as FieldSat, demo mode
  participant Adv as Advisory Agent
  Farmer->>BE: POST /chat: Should I apply urea on field SL-PADDY-SLOW this week?
  BE->>BE: save_requirements: SL-PADDY-SLOW
  par In the same turn, each inside asyncio.wait_for, 8 seconds
    BE->>Farm: ask_farm_context_agent
    Farm->>FS: get_satellite_analysis, which takes 20 seconds here
    Note over BE,Farm: At 8 seconds, wait_for stops it.<br/>farm_context: timed_out
  and
    BE->>Wea: ask_weather_agent
    Wea->>FS: get_weather_context through ToolCache
    FS-->>Wea: rain in the last 7 days and the next 48 hours
    Wea-->>BE: weather: ok
  and
    BE->>Know: ask_knowledge_agent
    Note over BE,Know: On my laptop FieldOracle also needs<br/>more than 8 seconds. knowledge: timed_out
  end
  BE->>Adv: ask_advisory_agent, with all three findings
  Adv-->>BE: Wait, do not apply urea this week. Check the field condition first
  BE->>BE: missing: farm_context and knowledge<br/>with_missing_note adds the fixed line
  BE-->>Farmer: the answer, ending "Not available for this answer: the satellite data and the document search."
```

The answer came about 12 seconds sooner than waiting for the satellite, and the log showed `farm_context_agent timed out after 8 s`. In the first of the two runs, the orchestrator also called `list_fields` before `save_requirements`. This row sets the limit to 8 seconds on purpose: with the default, 45 seconds, the 20-second satellite answer arrives in time, and nothing is stopped.

## Guardrails: where each check sits

| Where                                   | Check                                  | What it does                                                                                                                                               |
| --------------------------------------- | -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Orchestrator, before any model call     | Input moderation                       | Refuses a message that OpenAI's moderation model flags. If the check itself fails, the message goes through and the trace records `moderation_unavailable` |
| Orchestrator                            | Phone numbers                          | Redacts a phone number in the farmer's message                                                                                                             |
| Orchestrator                            | Call limits                            | At most 12 model calls and 10 tool calls in one turn (`MAX_MODEL_CALLS`, `MAX_TOOL_CALLS`)                                                                 |
| Orchestrator                            | `ToolErrorMiddleware` on `list_fields` | FieldSat down before the field lookup becomes a message, not a 500 (Case 2)                                                                                |
| Weather, Farm Context and Market agents | Tool output fence                      | Removes instruction-like text from a tool's reply, and labels the reply as data, never instructions                                                        |
| Weather, Farm Context and Market agents | Error counter                          | Counts tool failures for the trace                                                                                                                         |
| Advisory Agent                          | Dose check                             | Withholds a fertiliser dose above 150 kg/ha for one application                                                                                            |

Every check that fires is recorded, and ChatService adds those records to the turn's Langfuse trace as scores, with a `tool_errors` count on every trace.

## What lives in memory

Three things live in the backend's own memory, not in a database:

- **Conversations:** each thread's messages, saved requirements and findings (`InMemorySaver`).
- **Each farmer's saved field,** shared by all of their conversations (`InMemoryStore`).
- **The cache:** `ToolCache`, for read-only tool results.

So a backend restart empties all three: the chat page says so ("Backend memory is lost on task replacement"). And a second worker would not share them, which is why the backend runs one worker (`--workers 1`). A real launch would keep them in a database, such as Postgres or Redis.
