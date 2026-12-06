FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev && useradd --system --uid 10001 mcp
USER mcp

# MCP over stdio: run with `docker run -i` and pass CLOUDFLARE_API_TOKEN with -e.
# Over HTTP: --entrypoint /app/.venv/bin/cloudflare-mcp-server-http -e MCP_HOST=0.0.0.0
# -e MCP_AUTH_TOKENS=<token>:<role> -p 8000:8000
EXPOSE 8000
ENTRYPOINT ["/app/.venv/bin/cloudflare-mcp-server"]
