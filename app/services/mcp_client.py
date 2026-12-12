"""Unified MCP client helpers for Mail MCP and Supabase/PostgreSQL MCP."""

import json
import logging
import os
import shutil
import sys
from typing import Any, Dict, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.config import settings

logger = logging.getLogger(__name__)


def _parse_mcp_json_result(result: Any) -> Dict[str, Any]:
    for item in getattr(result, "content", None) or []:
        item_dict = item.model_dump() if hasattr(item, "model_dump") else item
        if isinstance(item_dict, dict) and item_dict.get("type") == "text":
            text_val = item_dict.get("text", "")
            try:
                parsed = json.loads(text_val)
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except json.JSONDecodeError:
                return {"text": text_val}
    return {}


async def call_local_mcp_tool(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Invoke a tool on `app.services.mcp_server` over official MCP stdio transport."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.services.mcp_server"],
        # Inherit the FULL parent environment. The SDK's default (env=None) launches the
        # child with a minimal env (PATH/HOME only), so config like QDRANT_URL never
        # reaches the subprocess and app.services.mcp_server crashes at import on
        # machines without a local .env (e.g. CI). This is our own in-process server,
        # not a third-party one, so sharing the environment is safe.
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            res = await session.call_tool(tool_name, arguments)
            return _parse_mcp_json_result(res)


async def send_email_via_mcp(recipient_email: str, subject: str, body: str) -> Dict[str, Any]:
    """Send an email through the `send_legal_email` MCP tool."""
    return await call_local_mcp_tool(
        "send_legal_email",
        {
            "recipient_email": recipient_email,
            "subject": subject,
            "body": body,
        },
    )


async def query_supabase_via_mcp(sql: str, limit: int = 25, prefer_external_postgres_mcp: bool = False) -> Dict[str, Any]:
    """
    Query Supabase PostgreSQL via MCP.
    Uses `@modelcontextprotocol/server-postgres` when `prefer_external_postgres_mcp=True`
    and `npx` is available; otherwise uses the built-in FastMCP `query_supabase_readonly` tool.
    """
    npx_bin = shutil.which("npx.cmd" if os.name == "nt" else "npx")
    db_url = (getattr(settings, "DATABASE_URL", "") or "").replace("postgresql+asyncpg://", "postgresql://")

    if prefer_external_postgres_mcp and npx_bin and db_url:
        params = StdioServerParameters(
            command=npx_bin,
            args=["-y", "@modelcontextprotocol/server-postgres", db_url],
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                res = await session.call_tool("query", {"sql": sql})
                return _parse_mcp_json_result(res)

    return await call_local_mcp_tool("query_supabase_readonly", {"sql": sql, "limit": limit})
