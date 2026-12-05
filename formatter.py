"""Turn a normalised Tweet into the caption style used by fxtwitter/vxtwitter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None  # type: ignore[assignment,misc]

if TYPE_CHECKING:  # pragma: no cover - only for type checkers
    from .x_client import Tweet


def _one_line(value: str | None) -> str:
    return " ".join(str(value or "").split())


_LANGUAGE_NAMES = {
    "ja": "日语",
    "en": "英语",
    "ko": "韩语",
    "zh": "中文",
    "zh-cn": "中文",
    "zh-tw": "中文",
    "es": "西班牙语",
    "fr": "法语",
    "de": "德语",
    "ru": "俄语",
    "pt": "葡萄牙语",
    "it": "意大利语",
    "ar": "阿拉伯语",
}


def language_label(code: str | None) -> str:
    text = str(code or "").strip().lower()
    return _LANGUAGE_NAMES.get(text, text or "")


def _resolve_timezone(name: str | None):
    text = (name or "").strip()
    if not text:
        return None
    if ZoneInfo is not None:
        try:
            return ZoneInfo(text)
        except Exception:
            pass
    # Minimal fallback for Windows environments without the tzdata package.
    if text.lower() in {"asia/shanghai", "prc", "asia/chongqing", "asia/harbin"}:
        return timezone(timedelta(hours=8))
    return None


def format_publish_time(timestamp: int | None, timezone_name: str = "Asia/Shanghai") -> str:
    """Format a Unix timestamp for display, e.g. ``2025-12-21 08:53``."""
    if timestamp is None:
        return ""
    try:
        seconds = int(timestamp)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    tz = _resolve_timezone(timezone_name)
    try:
        dt = (
            datetime.fromtimestamp(seconds, tz=tz)
            if tz is not None
            else datetime.fromtimestamp(seconds).astimezone()
        )
    except (OverflowError, OSError, ValueError):
        return ""
    return dt.strftime("%Y-%m-%d %H:%M")


def format_count(value: int | None) -> str:
    """Compact a count like 1100 to ``1.1K``; None becomes an empty string."""
    if value is None:
        return ""
    try:
        number = max(0, int(value))
    except (TypeError, ValueError):
        return ""
    for divisor, suffix in (
        (1_000_000_000, "B"),
        (1_000_000, "M"),
        (1_000, "K"),
    ):
        if number >= divisor * 0.9995:
            scaled = number / divisor
            if scaled >= 100:
                text = f"{scaled:.0f}"
            else:
                text = f"{scaled:.1f}".rstrip("0").rstrip(".")
            return f"{text}{suffix}"
    return str(number)


def format_stats(tweet: "Tweet") -> str:
    """Build ``🔁 8 ❤️ 18 👁 1.1K``, skipping unavailable counters."""
    parts: list[str] = []
    if tweet.retweets is not None:
        count = format_count(tweet.retweets)
        if count:
            parts.append(f"🔁 {count}")
    if tweet.likes is not None:
        count = format_count(tweet.likes)
        if count:
            parts.append(f"❤️ {count}")
    if tweet.views is not None:
        count = format_count(tweet.views)
        if count:
            parts.append(f"👁 {count}")
    return " ".join(parts)


def format_author_line(tweet: "Tweet") -> str:
    """Return ``Name (@handle)``, omitting whichever half is missing."""
    name = _one_line(tweet.author_name)
    handle = _one_line(tweet.screen_name).lstrip("@")
    if name and handle:
        return f"{name} (@{handle})"
    if name:
        return name
    if handle:
        return f"@{handle}"
    return ""


def format_tweet_text(
    tweet: "Tweet",
    *,
    include_quote: bool = True,
    include_source_link: bool = False,
    include_stats: bool = True,
    include_time: bool = True,
    timezone_name: str = "Asia/Shanghai",
    translation: str | None = None,
    translation_warning: str = "",
) -> str:
    """Build the text part of the reply.

    The expected output for the sample tweet is::

        黒見いろは＠おうち待機中 (@Iroha_14K)
        北京路駅
        🕒 2025-12-21 08:53
        🔁 8 ❤️ 18 👁 1.1K
    """
    parts: list[str] = []
    header = format_author_line(tweet)
    if header:
        parts.append(header)
    if tweet.text:
        if translation:
            source = language_label(tweet.lang)
            header = f"📑 中文翻译（原文：{source}）" if source else "📑 中文翻译"
            parts.append(header)
            parts.append(translation.strip())
            parts.append("原文：")
            parts.append(tweet.text.strip())
        else:
            parts.append(tweet.text.strip())
    if translation_warning:
        parts.append(translation_warning)

    if include_quote and tweet.quote is not None:
        quote = tweet.quote
        quote_handle = _one_line(quote.screen_name).lstrip("@")
        quote_name = _one_line(quote.author_name)
        if quote_name and quote_handle:
            quote_header = f"▸ 引用 {quote_name} (@{quote_handle})"
        elif quote_handle:
            quote_header = f"▸ 引用 @{quote_handle}"
        elif quote_name:
            quote_header = f"▸ 引用 {quote_name}"
        else:
            quote_header = "▸ 引用推文"
        quote_block = quote_header
        if quote.text:
            quote_block += "\n" + quote.text.strip()
        parts.append(quote_block)

    meta: list[str] = []
    if include_time:
        published = format_publish_time(tweet.created_at, timezone_name)
        if published:
            meta.append(f"🕒 {published}")
    if include_stats:
        stats = format_stats(tweet)
        if stats:
            meta.append(stats)
    parts.extend(meta)

    if include_source_link and tweet.url:
        parts.append(tweet.url)

    return "\n".join(part for part in parts if part).strip()


def needs_confirmation(photo_count: int, threshold: int) -> bool:
    """True when a tweet has more photos than the auto-send threshold."""
    return photo_count > max(0, int(threshold))
