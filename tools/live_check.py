#!/usr/bin/env python3
"""Manual live check for the X tweet client.

Usage:
    X_PROXY=http://127.0.0.1:7890 python tools/live_check.py \
        https://x.com/Iroha_14K/status/2002542796918698349

The script is intentionally independent of AstrBot so it can be run in a
normal Python environment with aiohttp installed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from formatter import format_tweet_text  # noqa: E402
from x_client import XClient, extract_tweet_id  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch one X status and its photos")
    parser.add_argument("url", help="tweet URL or numeric status id")
    parser.add_argument(
        "--proxy",
        default=os.environ.get("X_PROXY", ""),
        help="HTTP proxy (default: X_PROXY or direct)",
    )
    parser.add_argument(
        "--out",
        default="",
        help="directory for downloaded images (default: a temp directory)",
    )
    args = parser.parse_args()

    tweet_id = extract_tweet_id(args.url) or (
        args.url if args.url.isdigit() else None
    )
    if not tweet_id:
        print("Not an X/Twitter status URL.", file=sys.stderr)
        return 2

    async with XClient(proxy=args.proxy, timeout=30) as client:
        tweet = await client.fetch_tweet(tweet_id)
        print("id:     ", tweet.id)
        print("author: ", tweet.author_name)
        print("handle: ", f"@{tweet.screen_name}")
        print("photos: ", len(tweet.photos))
        print("video:  ", tweet.has_video)
        print("text:")
        print(format_tweet_text(tweet))
        print()

        photos, errors = await client.download_photos(tweet.photos)
        out_dir = Path(args.out) if args.out else Path(
            tempfile.mkdtemp(prefix=f"x_tweet_{tweet.id}_")
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        for index, photo in enumerate(photos, 1):
            path = out_dir / f"{index:02d}{photo.extension}"
            path.write_bytes(photo.data)
            print(f"saved {path} ({len(photo.data)} bytes)")
        if errors:
            print(f"{len(errors)} image(s) failed:")
            for error in errors:
                print(" -", error)
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
