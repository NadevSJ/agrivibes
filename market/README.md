# market-mcp

Made-up practice paddy prices for AgriVibe's Market Agent (Case 1, The Fifth Specialist),
served over MCP with FastMCP. **The prices are not real market prices.**

| Tool                   | Inputs                                                           | Returns                                                       |
| ---------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------- |
| `get_price`            | `variety` (Nadu or Samba), `weeks_ago` (1 is last week, up to 6) | the price in rupees per kg, with the week's Monday and Sunday |
| `get_guaranteed_price` | `variety`                                                        | the government's guaranteed price, in rupees per kg           |

The data is in `src/market_mcp/prices.json`: 12 rows, 2 varieties, 6 weeks. An unknown variety,
or a week outside 1 to 6, is an error that says what is known: the server never guesses a price.

## Run it

```bash
cd market
uv run market-mcp --port 8002
```

It serves MCP at `http://127.0.0.1:8002/mcp`. In `compose.yaml` it runs as the `market`
service, with no published port: only the backend reaches it.

## Test it

```bash
cd market
uvx ruff check src tests
uv run pytest
```
