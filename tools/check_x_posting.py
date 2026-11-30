"""Read-only report of recent posts published by the connected X account."""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import main as bot
from src.x_delivery import timeline_receipts

DISPLAY_TZ = ZoneInfo("America/New_York")


def display_time(value: str | None) -> str:
    """Render X's UTC creation timestamp as a readable local date and time."""
    if not value:
        return "Time unavailable"
    try:
        created = datetime.strptime(value, "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        try:
            created = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    return created.astimezone(DISPLAY_TZ).strftime("%a, %d %b %Y · %I:%M %p ET")


async def run() -> int:
    if not (bot.X_POST_AUTH_TOKEN and bot.X_POST_CT0_TOKEN):
        print("X posting credentials are missing; recent-post history cannot be read.")
        return 1
    client = bot.Client("en-US")
    client.set_cookies({"auth_token": bot.X_POST_AUTH_TOKEN, "ct0": bot.X_POST_CT0_TOKEN})
    try:
        settings, _ = await client.v11.settings()
        screen_name = settings["screen_name"]
        account, _ = await client.gql.user_by_screen_name(screen_name)
        user_id = str(account["data"]["user"]["result"]["rest_id"])
        timeline, _ = await client.gql.user_tweets(user_id, 40, None)
        if timeline.get("errors"):
            print("X returned an error while reading the posting account timeline.")
            return 1
        rows = timeline_receipts(timeline, user_id)[:20]
        for row in rows:
            row["display_time"] = display_time(row.get("created_at"))
        report = {"posting_account": screen_name, "timezone": "America/New_York",
                  "recent_posts": rows}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        summary = os.getenv("GITHUB_STEP_SUMMARY")
        if summary:
            lines = [
                f"## Published posts — @{screen_name}",
                "",
                "Latest 20 public posts from the connected X account. Times are shown in Eastern Time (ET).",
                "",
            ]
            for row in rows:
                content = " ".join(str(row.get("text") or "").split())
                if len(content) > 240:
                    content = content[:237] + "..."
                content = content.replace("|", "\\|")
                lines.append(f"- **{row['display_time']}** — {content} ([View post]({row['url']}))")
            if not rows:
                lines.append("No public posts were returned by X.")
            with Path(summary).open("a", encoding="utf-8") as stream:
                stream.write("\n".join(lines) + "\n")
        return 0
    except Exception as exc:
        # Never dump request objects, response headers, or cookies in public logs.
        print(f"Posting account read failed: {type(exc).__name__} ({bot.classify_x_error(exc)})")
        return 1
    finally:
        await client.http.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
