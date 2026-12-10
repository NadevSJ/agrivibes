"""Command line entry point: serve the practice prices over MCP, on HTTP.

uv run market-mcp --port 8002
"""

import argparse
import logging
import sys

from market_mcp.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="market-mcp", description="Serve practice paddy prices.")
    parser.add_argument("--host", default="127.0.0.1", help="Address to listen on")
    parser.add_argument(
        "--port", type=int, default=8002, help="Port: AgriVibe uses 8000 and FieldSat 8001"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    logging.info("data source: made-up practice prices")
    create_server().run(transport="http", host=args.host, port=args.port)
