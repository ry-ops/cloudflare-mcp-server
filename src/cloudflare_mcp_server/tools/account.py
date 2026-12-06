"""Token and account checks."""

from __future__ import annotations

from typing import Any

from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ToolSpec


async def verify_token(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        out["token"] = await ctx.client.get_result("/user/tokens/verify")
        out["token_kind"] = "user"
    except CloudflareAPIError as user_error:
        # Account-owned tokens verify under the account instead.
        if not ctx.config.account_id:
            raise
        try:
            out["token"] = await ctx.client.get_result(f"/accounts/{ctx.config.account_id}/tokens/verify")
            out["token_kind"] = "account"
        except CloudflareAPIError:
            raise user_error from None
    try:
        accounts = await ctx.client.get_result("/accounts", {"per_page": 50})
        out["accounts"] = [
            {"id": a.get("id"), "name": a.get("name"), "type": a.get("type")} for a in accounts or []
        ]
    except CloudflareAPIError as e:
        out["accounts_error"] = str(e)
    out["server"] = {
        "default_account_id": ctx.config.account_id,
        "read_only": ctx.config.read_only,
        "allow_destructive": ctx.config.allow_destructive,
        "max_items": ctx.config.max_items,
    }
    return out


SPECS = [
    ToolSpec(
        name="verify_token",
        endpoints=(("GET", "/user/tokens/verify"), ("GET", "/accounts")),
        title="Verify API token",
        description=(
            "Check the API token: whether it is active, when it expires, and which accounts it can "
            "reach, plus this server's safety settings. Call this first when anything returns 401 or 403."
        ),
        properties={},
        handler=verify_token,
    ),
]
