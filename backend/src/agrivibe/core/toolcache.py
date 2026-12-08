"""Case 2: reuse read-only FieldSat results for a while, so the same lookup does not run again and again."""

import copy
import json
import logging
import time
from collections.abc import Callable

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

logger = logging.getLogger(__name__)


class ToolCache(AgentMiddleware):
    """Keeps each successful tool result for `ttl_s` seconds, keyed by the tool's name and its inputs.

    Use it only for read-only tools: reusing a reading can never change anything on the server.
    A failure is never stored, so the next call tries the server again. One cache can serve
    several agents, because the key starts with the tool's name.
    """

    def __init__(self, ttl_s: float, clock: Callable[[], float] = time.monotonic):
        """Initializes the cache.

        Args:
            ttl_s: How many seconds a result is reused (TOOL_CACHE_TTL_S). 0 turns the cache off.
            clock: Returns the time in seconds. Tests pass a fake clock to move time forward.
        """
        super().__init__()
        self.ttl_s = ttl_s
        self.clock = clock
        self.entries: dict[str, tuple[float, ToolMessage]] = {}  # key -> (when it was stored, the result)

    @staticmethod
    def key(tool_call: dict) -> str:
        """The tool's name plus its inputs, as text. The same call on the same field gives the same key."""
        return tool_call["name"] + " " + json.dumps(tool_call["args"], sort_keys=True, default=str)

    async def awrap_tool_call(self, request, handler):
        """Returns a fresh stored result without calling the tool; otherwise calls it and stores a success."""
        if self.ttl_s <= 0:
            return await handler(request)
        key, now = self.key(request.tool_call), self.clock()
        saved = self.entries.get(key)
        if saved is not None and now - saved[0] < self.ttl_s:
            logger.info("tool cache hit: %s", key)
            stored = saved[1]
            # A copy with this call's id. Copies, because the fence edits the data it is given.
            return ToolMessage(
                content=copy.deepcopy(stored.content),
                artifact=copy.deepcopy(stored.artifact),
                name=stored.name,
                tool_call_id=request.tool_call["id"],
            )
        result = await handler(request)  # not stored, or too old: ask the server
        if isinstance(result, ToolMessage) and result.status != "error":
            # Drop entries that are too old, so the cache never grows without limit.
            self.entries = {k: v for k, v in self.entries.items() if now - v[0] < self.ttl_s}
            self.entries[key] = (now, copy.deepcopy(result))
        return result
