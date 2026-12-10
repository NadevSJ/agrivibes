"""The ASGI app that uvicorn serves in the container.

uv run uvicorn market_mcp.asgi:app --port 8002
"""

from market_mcp.server import create_server

app = create_server().http_app(stateless_http=True, json_response=True)
