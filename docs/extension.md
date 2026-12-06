# AgriVibe extensions

I extended AgriVibe with two Medium cases from the final project brief:

- **Case 2, Slow and Broken Tools**: every specialist gets a time limit, `/chat` names the information that is missing, and read-only FieldSat results are cached.
- **Case 1, The Fifth Specialist**: a Market Agent, backed by my own MCP server, market-mcp.

For each case: the problem, my design, where it plugs in, how I tested it, the alternatives I rejected, the trade-offs I accepted, and one limitation.

## Case 2: Slow and Broken Tools

### The problem

AgriVibe's answer is only as fast as its slowest specialist. When FieldSat is slow, as on the demo field `SL-PADDY-SLOW` that takes 20 seconds to answer, the farmer waits with nothing on screen even after every other specialist has finished—just like Lab 12 showed when a slow specialist held everyone up until the time limit stopped it. When FieldSat stops in the middle of a question, only the prompt asks the model to mention what is missing, and if FieldSat is down before the field is known, the whole request fails with a 500. Every repeated lookup calls FieldSat again, which costs time every time.

### My design

1. **A time limit per specialist** (Day 5). `SPECIALIST_TIMEOUT_S`, 45 seconds by default, more than 0 and at most 300, is the most time one specialist may take: each ask tool runs its specialist inside `asyncio.wait_for`. A specialist that runs out of time is stopped and saved as a finding that says so, and the orchestrator answers with the specialists that did reply, so the farmer gets an answer in time.
2. **A missing list** (Day 6). `/chat` names the information that is missing, and the answer says so in one fixed line.
3. **A cache for read-only tool results** (Day 7). The same FieldSat reading is reused for a while instead of being fetched again.

### Where it plugs in

| Part             | File                                                | What changes                                                                                                                                                                                                |
| ---------------- | --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Two settings     | `backend/src/agrivibe/config.py`                    | `SPECIALIST_TIMEOUT_S` (default 45, more than 0, at most 300) and `TOOL_CACHE_TTL_S` (default 600, 0 turns the cache off); a bad value stops the app at startup with a clear message that names the setting |
| The time limit   | `backend/src/agrivibe/agents/orchestrator/tools.py` | every specialist runs inside `asyncio.wait_for`; a `TimeoutError` becomes a finding that says the agent was stopped, and the other specialists still answer                                                 |
| The missing list | `backend/src/agrivibe/service/chatting.py`          | (Day 6)                                                                                                                                                                                                     |
| The cache        | `backend/src/agrivibe/core/toolcache.py`            | (Day 7)                                                                                                                                                                                                     |

### How I tested it

(Day 7: the tests in `backend/tests/test_case2.py`, and the golden items tagged `case2`.)

### Alternatives I rejected

(Day 14.)

### Trade-offs I accepted

(Day 14.)

### One limitation

(Day 14.)

## Case 1: The Fifth Specialist

(Days 9 to 11.)
