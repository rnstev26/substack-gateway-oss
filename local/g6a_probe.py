"""Measure G6a Q1-Q5 for Substack through the local stdio launcher.

Creates ONE throwaway draft titled with a unique marker, reads it back, finds it
by marker, schedules it far out (audience fields omitted, so the defaults are
what gets measured), reads the schedule back, unschedules, reads again, then
deletes it and confirms the read fails. Nothing is published: there is no
publish tool, and the schedule is removed before the probe ends, including on
failure.

With --settings (or --settings-only) it also proves the post settings and tags
on a second marked draft: create it with every setting and two tags, read them
back from Substack, change every setting and swap a tag, read again, delete. It
uses only tags the publication already has, so it creates no publication tag;
the cover is a tiny PNG sent through upload_image.

Usage: .venv/bin/python local/g6a_probe.py [--days 30] [--list-tools-only]
       [--settings | --settings-only]
Prints measurements only; never prints a credential.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import secrets
import struct
import sys
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

LAUNCHER = Path(__file__).with_name("substack-gateway-stdio.sh")


def _data(result: Any) -> Any:
    if result.structured_content is not None:
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    return result.content[0].text if result.content else None


def _say(label: str, value: Any) -> None:
    print(f"{label}: {json.dumps(value, default=str)}", flush=True)


_SETTINGS = (
    "cover_image",
    "seo_title",
    "seo_description",
    "slug",
    "social_title",
    "social_description",
)
# Tags the publication already has (read 2026-12-15); the probe creates none.
_TAG_A, _TAG_B, _TAG_C = "patterns", "self-image", "inner work"


def _tiny_png(rgb: tuple[int, int, int]) -> str:
    """A 2x2 PNG of one colour, base64-encoded, for the cover upload."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + bytes(rgb) * 2 for _ in range(2))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode()


def _check(label: str, state: dict, want: dict, tags: list[str]) -> bool:
    got = {k: state.get(k) for k in _SETTINGS}
    ok = {k: got[k] == want[k] for k in _SETTINGS}
    tag_ok = sorted(state.get("tags") or []) == sorted(tags)
    _say(label, {"read_back": got, "tags": state.get("tags")})
    _say(f"{label} match", {**ok, "tags": tag_ok})
    return all(ok.values()) and tag_ok


async def settings_phase(client: Client) -> bool:
    marker = f"sgq-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3)}"
    cover1 = _data(
        await client.call_tool(
            "upload_image", {"image_base64": _tiny_png((90, 20, 30))}
        )
    )["url"]
    cover2 = _data(
        await client.call_tool(
            "upload_image", {"image_base64": _tiny_png((20, 30, 90))}
        )
    )["url"]
    first = {
        "cover_image": cover1,
        "seo_title": f"{marker} seo title one",
        "seo_description": f"{marker} seo description one, throwaway, never publish.",
        "slug": f"{marker}-slug-one",
        "social_title": f"{marker} social title one",
        "social_description": f"{marker} social description one",
    }
    created = _data(
        await client.call_tool(
            "create_draft",
            {
                "title": f"[{marker}] post settings test, delete me",
                "body": "Throwaway draft for a settings check. Never publish.",
                **first,
                "tags": [_TAG_A, _TAG_B],
            },
        )
    )
    draft_id = int(created["id"])
    _say("S1 create_draft with settings and tags", created)
    try:
        ok1 = _check(
            "S2 get_draft after create",
            _data(await client.call_tool("get_draft", {"draft_id": draft_id})),
            first,
            [_TAG_A, _TAG_B],
        )
        second = {
            "cover_image": cover2,
            "seo_title": f"{marker} seo title two",
            "seo_description": f"{marker} seo description two, throwaway, never publish.",
            "slug": f"{marker}-slug-two",
            "social_title": f"{marker} social title two",
            "social_description": f"{marker} social description two",
        }
        updated = _data(
            await client.call_tool(
                "update_draft",
                {
                    "draft_id": draft_id,
                    **second,
                    "add_tags": [_TAG_C],
                    "remove_tags": [_TAG_A],
                },
            )
        )
        _say("S3 update_draft response tags", updated.get("tags"))
        ok2 = _check(
            "S4 get_draft after update",
            _data(await client.call_tool("get_draft", {"draft_id": draft_id})),
            second,
            [_TAG_B, _TAG_C],
        )
        state = _data(await client.call_tool("get_draft", {"draft_id": draft_id}))
        _say("S5 still unpublished", {"is_published": state.get("is_published")})
        return ok1 and ok2 and not state.get("is_published")
    finally:
        r = await client.call_tool(
            "delete_draft", {"draft_id": draft_id}, raise_on_error=False
        )
        _say(
            "S6 delete_draft",
            _data(r) if not r.is_error else "ERROR: remove it by hand",
        )
        gone = await client.call_tool(
            "get_draft", {"draft_id": draft_id}, raise_on_error=False
        )
        _say("S6 read after delete is_error", gone.is_error)


async def run(
    days: int, list_only: bool, launcher: str, settings: str | None = None
) -> int:
    args = [] if settings == "only" else ["--allow-schedule"]
    transport = StdioTransport(command=launcher, args=args)
    async with Client(transport) as client:
        tools = sorted(t.name for t in await client.list_tools())
        _say("tools", tools)
        if list_only:
            return 0
        if settings == "only":
            ok = await settings_phase(client)
            _say("SETTINGS VERDICT", "PASS" if ok else "FAIL")
            return 0 if ok else 1

        me = _data(await client.call_tool("get_me", {}))
        _say(
            "Q1 get_me",
            {k: me.get(k) for k in ("id", "handle", "name")}
            if isinstance(me, dict)
            else me,
        )

        marker = f"sgq-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3)}"
        title = f"[{marker}] gateway qualification test, delete me"
        created = _data(
            await client.call_tool(
                "create_draft",
                {
                    "title": title,
                    "body": "Throwaway draft for a publisher check. Never publish.",
                },
            )
        )
        _say("Q2 create_draft", created)
        draft_id = int(created["id"])
        scheduled = False
        try:
            state = _data(await client.call_tool("get_draft", {"draft_id": draft_id}))
            _say(
                "Q3 get_draft",
                {
                    k: state.get(k)
                    for k in (
                        "title",
                        "audience",
                        "is_published",
                        "post_date",
                        "scheduled_releases",
                    )
                },
            )

            listing = _data(await client.call_tool("list_drafts", {}))
            text = json.dumps(listing, default=str)
            _say("Q4 marker found in list_drafts", marker in text)

            when = (datetime.now(UTC) + timedelta(days=days)).replace(microsecond=0)
            release = _data(
                await client.call_tool(
                    "schedule_draft",
                    {
                        "draft_id": draft_id,
                        "scheduled_at": when.isoformat().replace("+00:00", "Z"),
                    },
                )
            )
            scheduled = True
            _say("Q5 schedule_draft (audience fields omitted)", release)
            state = _data(await client.call_tool("get_draft", {"draft_id": draft_id}))
            _say(
                "Q5 read after schedule",
                {k: state.get(k) for k in ("is_published", "scheduled_releases")},
            )

            _say(
                "Q5 unschedule_draft",
                _data(
                    await client.call_tool("unschedule_draft", {"draft_id": draft_id})
                ),
            )
            scheduled = False
            state = _data(await client.call_tool("get_draft", {"draft_id": draft_id}))
            _say(
                "Q5 read after unschedule",
                {k: state.get(k) for k in ("is_published", "scheduled_releases")},
            )
        finally:
            # Unschedule unconditionally: a schedule call that timed out may still have landed.
            r = await client.call_tool(
                "unschedule_draft", {"draft_id": draft_id}, raise_on_error=False
            )
            if scheduled:
                _say("cleanup unschedule is_error", r.is_error)
            r = await client.call_tool(
                "delete_draft", {"draft_id": draft_id}, raise_on_error=False
            )
            _say(
                "delete_draft",
                _data(r)
                if not r.is_error
                else "ERROR: delete failed, remove it by hand",
            )
            gone = await client.call_tool(
                "get_draft", {"draft_id": draft_id}, raise_on_error=False
            )
            _say("read after delete is_error", gone.is_error)
            if gone.is_error and gone.content:
                _say("read after delete message", gone.content[0].text[:200])
        if settings == "also":
            ok = await settings_phase(client)
            _say("SETTINGS VERDICT", "PASS" if ok else "FAIL")
            return 0 if ok else 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--list-tools-only", action="store_true")
    parser.add_argument("--launcher", default=str(LAUNCHER))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--settings", action="store_true", help="also prove post settings"
    )
    mode.add_argument(
        "--settings-only",
        action="store_true",
        help="prove post settings only; launches without --allow-schedule",
    )
    args = parser.parse_args()
    if args.days < 7:
        sys.exit("--days must be at least 7")
    settings = "only" if args.settings_only else ("also" if args.settings else None)
    sys.exit(asyncio.run(run(args.days, args.list_tools_only, args.launcher, settings)))


if __name__ == "__main__":
    main()
