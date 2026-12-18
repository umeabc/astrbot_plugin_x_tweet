"""Fetch X/Twitter status data and images through public mirror APIs.

The plugin never talks to x.com itself.  It uses the public JSON endpoints
behind fxtwitter / vxtwitter / Twitter's syndication endpoint, all of which
return the same information (author, text, media) as a normal X link preview.
Requests use the plugin's own proxy setting instead of AstrBot's global HTTP
configuration, which is the main reason this module owns an aiohttp session.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

import aiohttp

LOGGER = logging.getLogger(__name__)

# Matches normal tweet links, /i/status links and the common mirror domains.
# The status id is the only part we need; the screen name in a link can be
# stale or replaced by "i", so API calls use the id-only endpoint.
LINK_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    r"(?:https?://)?"
    r"(?:(?:www|mobile|m)\.)?"
    r"(?:x|twitter|vxtwitter|fxtwitter|fixupx|fixvx)\.com/"
    r"(?:[A-Za-z0-9_]{1,15}|i/web|i)/status/(?P<tweet_id>\d{1,25})(?!\d)"
    r"(?:/(?P<lang>zh(?:-[A-Za-z]{2,4})?|cn|中文|%E4%B8%AD%E6%96%87))?"
)
QUERY_LANG_RE = re.compile(r"(?i)[?&]lang=(?P<lang>zh(?:-[A-Za-z]{2,4})?|cn|中文|%E4%B8%AD%E6%96%87)")
PHOTO_INDEX_RE = re.compile(
    r"(?i)/status/\d{1,25}(?:/[A-Za-z0-9_-]+)?/photo/(\d{1,2})(?=[/?#]|$)"
)

_YES_WORDS = (
    r"是|是的|好|好的|可以|要|发|发吧|发送|发一下|发出来|全部|全都|全发|都发|"
    r"全部发送|都发送|发全部|全发出来|yes|y|ok|okay|all|send"
)
_NO_WORDS = (
    r"否|不|不是|不要|不用|别发|不发|不发送|别发送|不要发|不用发|"
    r"算了|取消|no|n|cancel"
)
_CONFIRM_TAIL = r"[。.!！?？~～\s]*"
CONFIRM_YES_RE = re.compile(rf"(?i)^(?:{_YES_WORDS}){_CONFIRM_TAIL}$")
CONFIRM_NO_RE = re.compile(rf"(?i)^(?:{_NO_WORDS}){_CONFIRM_TAIL}$")
CONFIRM_RE = re.compile(
    rf"(?i)^(?:{_YES_WORDS}|{_NO_WORDS}){_CONFIRM_TAIL}$"
)

DEFAULT_PROVIDERS = ("fxtwitter", "vxtwitter", "syndication")
SUPPORTED_PROVIDERS = frozenset(DEFAULT_PROVIDERS)

_ALLOWED_IMAGE_HOSTS = frozenset({"pbs.twimg.com", "video.twimg.com"})
# Some mirror APIs sit behind Cloudflare and challenge browser-like UAs while
# allowing a plain command-line client.  A curl UA works for all three
# providers as of 2026-12.
_API_HEADERS = {
    "User-Agent": "curl/8.4.0",
    "Accept": "application/json, text/plain, */*",
}
_IMAGE_HEADERS = {
    "User-Agent": _API_HEADERS["User-Agent"],
    "Accept": "image/jpeg,image/png,image/webp,image/gif,image/*;q=0.8",
    "Referer": "https://x.com/",
}
_VIDEO_HEADERS = {
    "User-Agent": _API_HEADERS["User-Agent"],
    "Accept": "video/mp4,video/webm,*/*;q=0.8",
    "Referer": "https://x.com/",
}


class XFetchError(Exception):
    """A recoverable fetch failure with a user-facing Chinese message."""

    def __init__(self, message: str, *, user_message: str | None = None) -> None:
        super().__init__(message)
        self.user_message = user_message or "暂时无法获取推文，请稍后重试或检查插件代理设置。"


class TweetNotFound(XFetchError):
    """The status does not exist, was deleted, or belongs to a protected user."""

    def __init__(self, message: str = "tweet not found") -> None:
        super().__init__(
            message,
            user_message="推文不存在、已被删除，或该账号受保护。",
        )


@dataclass(slots=True)
class Quote:
    author_name: str = ""
    screen_name: str = ""
    text: str = ""


@dataclass(slots=True)
class AnimatedMedia:
    """A GIF or video clip exposed by X as an MP4 URL."""

    url: str
    kind: str = "gif"
    thumbnail_url: str = ""
    width: int | None = None
    height: int | None = None
    duration: float | None = None


@dataclass(slots=True)
class Tweet:
    id: str
    url: str
    author_name: str
    screen_name: str
    text: str
    lang: str = ""
    photos: list[str] = field(default_factory=list)
    gifs: list[AnimatedMedia] = field(default_factory=list)
    quote: Quote | None = None
    has_video: bool = False
    created_at: int | None = None
    retweets: int | None = None
    likes: int | None = None
    views: int | None = None


@dataclass(slots=True)
class DownloadedPhoto:
    data: bytes
    extension: str = ".jpg"
    source_url: str = ""


@dataclass(slots=True)
class DownloadedClip:
    data: bytes
    extension: str = ".mp4"
    source_url: str = ""


def extract_tweet_id(text: str | None) -> str | None:
    """Return the first status id in *text*, or None."""
    if not text:
        return None
    match = LINK_RE.search(text)
    return match.group("tweet_id") if match else None


def normalize_translation_language(value: str | None) -> str | None:
    """Accept the Chinese link suffixes and return the translation target."""
    text = str(value or "").strip().lower()
    if text in {"zh", "zh-cn", "zh-hans", "zh-sg", "zh-tw", "zh-hk", "zh-hant", "cn", "中文", "chinese"}:
        return "zh-cn"
    if text.startswith("zh-"):
        return "zh-cn"
    return None


def extract_tweet_language(text: str | None) -> str | None:
    """Return ``zh-cn`` when the link requests Chinese translation."""
    if not text:
        return None
    match = LINK_RE.search(text)
    if match and match.group("lang"):
        return normalize_translation_language(unquote(match.group("lang")))
    query = QUERY_LANG_RE.search(text)
    if query:
        return normalize_translation_language(unquote(query.group("lang")))
    return None


def extract_photo_index(text: str | None) -> int | None:
    """Return the 1-based ``/photo/N`` index, or None when not requested."""
    if not text:
        return None
    match = PHOTO_INDEX_RE.search(text)
    return int(match.group(1)) if match else None


def canonical_tweet_url(tweet_id: str) -> str:
    return f"https://x.com/i/status/{tweet_id}"


def is_yes(text: str | None) -> bool:
    return bool(text and CONFIRM_YES_RE.match(text.strip()))


def is_no(text: str | None) -> bool:
    return bool(text and CONFIRM_NO_RE.match(text.strip()))


def _clean_text(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""
    # Syndication text occasionally contains HTML fragments.
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def _strip_trailing_media_link(text: str) -> str:
    """Remove the t.co media suffix that some providers leave in the text."""
    return re.sub(r"\s*https?://t\.co/[A-Za-z0-9]+\s*$", "", text).strip()


def _to_int(value: Any) -> int | None:
    """Best-effort integer count parser used by all three providers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([KMB]?)", text, re.I)
    if not match:
        return None
    number = float(match.group(1))
    multiplier = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[
        match.group(2).upper()
    ]
    return max(0, int(number * multiplier))


def _first_int(*values: Any) -> int | None:
    for value in values:
        parsed = _to_int(value)
        if parsed is not None:
            return parsed
    return None


def _timestamp_from_value(value: Any) -> int | None:
    """Parse seconds, milliseconds, ISO-8601, or Twitter's ctime string."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        timestamp = int(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            timestamp = int(float(text))
        except ValueError:
            dt = None
            try:
                dt = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                pass
            if dt is None:
                try:
                    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                except (TypeError, ValueError):
                    return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            timestamp = int(dt.timestamp())
    if timestamp > 10_000_000_000:
        timestamp //= 1000
    if timestamp <= 0:
        return None
    return timestamp


def _first_timestamp(*values: Any) -> int | None:
    for value in values:
        parsed = _timestamp_from_value(value)
        if parsed is not None:
            return parsed
    return None


def _normalise_photo_url(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    value = url.strip()
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _ALLOWED_IMAGE_HOSTS:
        return None
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if host == "pbs.twimg.com":
        # Ask for the original asset instead of the timeline thumbnail.
        query["name"] = "orig"
    return urlunparse(
        (
            "https",
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(query, doseq=True),
            parsed.fragment,
        )
    )


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _normalise_clip_url(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    value = url.strip()
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or parsed.hostname != "video.twimg.com":
        return None
    return urlunparse(
        (
            "https",
            parsed.netloc,
            parsed.path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        )
    )


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _animated_from_item(
    item: Any, *, kind: str = "gif", url_key: str = "url"
) -> AnimatedMedia | None:
    if not isinstance(item, dict):
        return None
    raw_url = item.get(url_key)
    if not raw_url:
        variants = item.get("variants") or item.get("formats") or []
        if isinstance(variants, list):
            for variant in variants:
                if isinstance(variant, dict):
                    raw_url = variant.get("url") or variant.get("src")
                    if raw_url:
                        break
    url = _normalise_clip_url(raw_url)
    if not url:
        return None
    thumbnail = _normalise_photo_url(
        item.get("thumbnail_url") or item.get("poster") or item.get("thumb")
    )
    return AnimatedMedia(
        url=url,
        kind=kind,
        thumbnail_url=thumbnail or "",
        width=_to_int(item.get("width")),
        height=_to_int(item.get("height")),
        duration=_to_float(item.get("duration") or item.get("durationMs")),
    )


def _dedupe_animated(values: Iterable[AnimatedMedia]) -> list[AnimatedMedia]:
    seen: set[str] = set()
    result: list[AnimatedMedia] = []
    for value in values:
        if value.url and value.url not in seen:
            seen.add(value.url)
            result.append(value)
    return result


def _quote_from_fx(raw: Any) -> Quote | None:
    if not isinstance(raw, dict):
        return None
    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    return Quote(
        author_name=_clean_text(author.get("name")),
        screen_name=_clean_text(author.get("screen_name")).lstrip("@"),
        text=_clean_text(raw.get("text")),
    )


def _quote_from_vx(raw: Any) -> Quote | None:
    if not isinstance(raw, dict):
        return None
    return Quote(
        author_name=_clean_text(raw.get("user_name")),
        screen_name=_clean_text(raw.get("user_screen_name")).lstrip("@"),
        text=_clean_text(raw.get("text")),
    )


def parse_fxtwitter(data: dict[str, Any], requested_id: str) -> Tweet:
    code = data.get("code")
    if code not in (None, 200):
        if code == 404:
            raise TweetNotFound()
        raise XFetchError(
            f"fxtwitter API code {code}: {data.get('message', '')}",
            user_message="推文解析服务返回错误，请稍后重试。",
        )
    raw = data.get("tweet")
    if raw is None:
        raise TweetNotFound()
    if not isinstance(raw, dict):
        raise XFetchError("fxtwitter response has no tweet object")

    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    media = raw.get("media") if isinstance(raw.get("media"), dict) else {}
    items = media.get("all")
    if not isinstance(items, list) or not items:
        photos_field = media.get("photos")
        videos_field = media.get("videos")
        items = []
        if isinstance(photos_field, list):
            items.extend(photos_field)
        if isinstance(videos_field, list):
            items.extend(videos_field)

    photos: list[str] = []
    gifs: list[AnimatedMedia] = []
    has_video = bool(media.get("videos"))
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "photo").lower()
        if kind not in ("photo", "image"):
            has_video = True
            if kind == "gif":
                gif = _animated_from_item(item, kind="gif")
                if gif is not None:
                    gifs.append(gif)
            continue
        url = _normalise_photo_url(item.get("url") or item.get("thumbnail_url"))
        if url:
            photos.append(url)

    raw_text = raw.get("raw_text")
    text_source = raw.get("text")
    if not text_source and isinstance(raw_text, dict):
        text_source = raw_text.get("text")
    text = _clean_text(text_source)
    if photos or gifs:
        text = _strip_trailing_media_link(text)

    tweet_id = str(raw.get("id") or requested_id)
    return Tweet(
        id=tweet_id,
        url=canonical_tweet_url(tweet_id),
        author_name=_clean_text(author.get("name")),
        screen_name=_clean_text(author.get("screen_name")).lstrip("@"),
        text=text,
        lang=_clean_text(raw.get("lang")).lower(),
        photos=_dedupe(photos),
        gifs=_dedupe_animated(gifs),
        quote=_quote_from_fx(raw.get("quote")),
        has_video=has_video,
        created_at=_first_timestamp(raw.get("created_timestamp"), raw.get("created_at")),
        retweets=_first_int(raw.get("retweets"), raw.get("retweet_count")),
        likes=_first_int(raw.get("likes"), raw.get("favorite_count")),
        views=_first_int(raw.get("views"), raw.get("view_count")),
    )


def parse_vxtwitter(data: dict[str, Any], requested_id: str) -> Tweet:
    error = data.get("error")
    if error:
        message = str(error)
        if "not found" in message.lower() or "404" in message:
            raise TweetNotFound()
        raise XFetchError(f"vxtwitter error: {message}")
    if not any(key in data for key in ("text", "user_screen_name", "media_extended")):
        raise XFetchError("vxtwitter response has an unexpected shape")

    items = data.get("media_extended")
    if not isinstance(items, list):
        items = []
    photos: list[str] = []
    gifs: list[AnimatedMedia] = []
    has_video = False
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "image").lower()
        if kind not in ("image", "photo"):
            has_video = True
            if kind == "gif":
                gif = _animated_from_item(item, kind="gif")
                if gif is not None:
                    gifs.append(gif)
            continue
        url = _normalise_photo_url(item.get("url") or item.get("thumbnail_url"))
        if url:
            photos.append(url)

    if not items:
        for url in data.get("mediaURLs") or []:
            normalised = _normalise_photo_url(url)
            if normalised:
                photos.append(normalised)

    text = _clean_text(data.get("text"))
    if photos or gifs:
        text = _strip_trailing_media_link(text)

    tweet_id = str(data.get("tweetID") or requested_id)
    return Tweet(
        id=tweet_id,
        url=canonical_tweet_url(tweet_id),
        author_name=_clean_text(data.get("user_name")),
        screen_name=_clean_text(data.get("user_screen_name")).lstrip("@"),
        text=text,
        lang=_clean_text(data.get("lang")).lower(),
        photos=_dedupe(photos),
        gifs=_dedupe_animated(gifs),
        quote=_quote_from_vx(data.get("qrt")),
        has_video=has_video,
        created_at=_first_timestamp(data.get("date_epoch"), data.get("date")),
        retweets=_first_int(data.get("retweets"), data.get("retweet_count")),
        likes=_first_int(data.get("likes"), data.get("favorite_count")),
        views=_first_int(data.get("views"), data.get("viewCount"), data.get("view_count")),
    )


def parse_syndication(data: dict[str, Any], requested_id: str) -> Tweet:
    if not isinstance(data, dict) or not data:
        raise TweetNotFound()
    if data.get("__typename") not in (None, "Tweet") and not data.get("user"):
        raise TweetNotFound()
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    if not user and not data.get("text"):
        raise TweetNotFound()

    photos: list[str] = []
    photo_items = data.get("photos")
    if not isinstance(photo_items, list):
        photo_items = []
    for item in photo_items:
        if isinstance(item, dict):
            url = _normalise_photo_url(item.get("url"))
            if url:
                photos.append(url)

    text = _clean_text(data.get("text"))
    gifs: list[AnimatedMedia] = []
    video = data.get("video")
    has_video = isinstance(video, dict)
    if isinstance(video, dict) and "gif" in str(video.get("contentType", "")).lower():
        gif = _animated_from_item(video, kind="gif")
        if gif is not None:
            gifs.append(gif)
    if photos or gifs:
        text = _strip_trailing_media_link(text)

    tweet_id = str(data.get("id_str") or requested_id)
    return Tweet(
        id=tweet_id,
        url=canonical_tweet_url(tweet_id),
        author_name=_clean_text(user.get("name")),
        screen_name=_clean_text(user.get("screen_name")).lstrip("@"),
        text=text,
        lang=_clean_text(data.get("lang")).lower(),
        photos=_dedupe(photos),
        gifs=_dedupe_animated(gifs),
        has_video=has_video,
        created_at=_first_timestamp(data.get("created_at")),
        retweets=_first_int(data.get("retweet_count")),
        likes=_first_int(data.get("favorite_count")),
        views=_first_int(data.get("views"), data.get("view_count")),
    )


async def _read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """Read a response body completely, aborting if it exceeds *limit*.

    ``StreamReader.read(n)`` may return only the currently buffered prefix, so
    a single call is not enough for JSON or image bodies.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await response.content.read(min(64 * 1024, limit - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise XFetchError("response too large")
        chunks.append(chunk)
    return b"".join(chunks)


class XClient:
    """Small aiohttp client for tweet JSON and proxied image downloads."""

    def __init__(
        self,
        *,
        proxy: str = "",
        timeout: float = 15.0,
        providers: Iterable[str] | None = None,
        max_response_bytes: int = 2 * 1024 * 1024,
        max_image_bytes: int = 20 * 1024 * 1024,
        max_clip_bytes: int = 30 * 1024 * 1024,
    ) -> None:
        self.proxy = proxy.strip() or None
        self.timeout = max(3.0, float(timeout))
        selected = [str(p).strip().lower() for p in (providers or DEFAULT_PROVIDERS)]
        self.providers = [p for p in selected if p in SUPPORTED_PROVIDERS] or list(
            DEFAULT_PROVIDERS
        )
        self.max_response_bytes = max(64 * 1024, int(max_response_bytes))
        self.max_image_bytes = max(256 * 1024, int(max_image_bytes))
        self.max_clip_bytes = max(1024 * 1024, int(max_clip_bytes))
        self._session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if self._session is not None and not self._session.closed:
            return
        connector = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300)
        self._session = aiohttp.ClientSession(
            trust_env=False,
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=self.timeout),
        )

    async def close(self) -> None:
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            await session.close()

    async def __aenter__(self) -> "XClient":
        await self.start()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            await self.start()
        assert self._session is not None
        return self._session

    async def fetch_tweet(self, tweet_id: str) -> Tweet:
        """Try every configured provider and return the first usable result."""
        await self._ensure_session()
        errors: list[str] = []
        not_found = 0
        for provider in self.providers:
            try:
                if provider == "fxtwitter":
                    data = await self._get_json(
                        f"https://api.fxtwitter.com/status/{tweet_id}"
                    )
                    return parse_fxtwitter(data, tweet_id)
                if provider == "vxtwitter":
                    data = await self._get_json(
                        f"https://api.vxtwitter.com/status/{tweet_id}"
                    )
                    return parse_vxtwitter(data, tweet_id)
                if provider == "syndication":
                    data = await self._get_json(
                        "https://cdn.syndication.twimg.com/tweet-result"
                        f"?id={tweet_id}&token=a&lang=en"
                    )
                    return parse_syndication(data, tweet_id)
            except TweetNotFound as exc:
                not_found += 1
                errors.append(f"{provider}: {exc}")
                LOGGER.debug("x_tweet: %s did not find %s", provider, tweet_id)
            except XFetchError as exc:
                errors.append(f"{provider}: {exc}")
                LOGGER.debug("x_tweet: %s failed for %s: %s", provider, tweet_id, exc)
            except asyncio.TimeoutError:
                errors.append(f"{provider}: timeout")
            except aiohttp.ClientError as exc:
                errors.append(f"{provider}: {type(exc).__name__}")
            except (ValueError, TypeError, KeyError) as exc:
                errors.append(f"{provider}: invalid response ({exc})")
        if not_found and not_found == len(self.providers):
            raise TweetNotFound()
        LOGGER.warning("x_tweet: all providers failed for %s: %s", tweet_id, errors)
        raise XFetchError(
            "; ".join(errors) or "no provider configured",
            user_message="暂时无法获取推文，请稍后重试或检查插件代理设置。",
        )

    async def _get_json(self, url: str) -> dict[str, Any]:
        session = await self._ensure_session()
        try:
            async with session.get(
                url,
                proxy=self.proxy,
                headers=_API_HEADERS,
                allow_redirects=True,
            ) as response:
                status = response.status
                if status == 404:
                    raise TweetNotFound()
                if status != 200:
                    raise XFetchError(
                        f"HTTP {status}",
                        user_message=f"推文接口暂时不可用（HTTP {status}），请稍后重试。",
                    )
                body = await _read_limited(response, self.max_response_bytes)
        except asyncio.TimeoutError as exc:
            raise XFetchError(
                "request timed out",
                user_message="获取推文超时，请检查插件代理设置。",
            ) from exc
        except aiohttp.ClientError as exc:
            raise XFetchError(
                f"network error: {type(exc).__name__}: {exc}",
                user_message="连接推文接口失败，请检查插件代理设置。",
            ) from exc
        if len(body) > self.max_response_bytes:
            raise XFetchError("response too large")
        if body.lstrip().startswith(b"<"):
            lowered = body.lower()
            if (
                status == 404
                or b"not found" in lowered
                or b"doesn't exist" in lowered
                or b"does not exist" in lowered
            ):
                raise TweetNotFound()
            raise XFetchError("provider returned HTML instead of JSON")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise XFetchError(f"invalid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise XFetchError("JSON root is not an object")
        return data

    async def download_photo(self, url: str) -> DownloadedPhoto:
        normalised = _normalise_photo_url(url)
        if not normalised:
            raise XFetchError("unsupported image URL")
        session = await self._ensure_session()
        try:
            async with session.get(
                normalised,
                proxy=self.proxy,
                headers=_IMAGE_HEADERS,
                allow_redirects=True,
            ) as response:
                if response.status != 200:
                    raise XFetchError(f"image HTTP {response.status}")
                content_type = (
                    response.headers.get("Content-Type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                data = await _read_limited(response, self.max_image_bytes)
                if (
                    content_type
                    and not content_type.startswith("image/")
                    and content_type != "application/octet-stream"
                ):
                    raise XFetchError(f"not an image: {content_type}")
                if data.lstrip().startswith(b"<"):
                    raise XFetchError("image endpoint returned HTML")
        except asyncio.TimeoutError as exc:
            raise XFetchError("image request timed out") from exc
        except aiohttp.ClientError as exc:
            raise XFetchError(f"image network error: {type(exc).__name__}") from exc
        if len(data) > self.max_image_bytes:
            raise XFetchError("image too large")
        if not data:
            raise XFetchError("empty image")
        extension = _image_extension(content_type, data)
        return DownloadedPhoto(data=data, extension=extension, source_url=normalised)

    async def download_photos(
        self, urls: Iterable[str]
    ) -> tuple[list[DownloadedPhoto], list[str]]:
        """Download images concurrently, preserving the input order."""
        url_list = list(urls)
        if not url_list:
            return [], []
        semaphore = asyncio.Semaphore(4)

        async def one(url: str) -> DownloadedPhoto:
            async with semaphore:
                return await self.download_photo(url)

        results = await asyncio.gather(
            *(one(url) for url in url_list),
            return_exceptions=True,
        )
        photos: list[DownloadedPhoto] = []
        errors: list[str] = []
        for url, result in zip(url_list, results):
            if isinstance(result, DownloadedPhoto):
                photos.append(result)
            elif isinstance(result, asyncio.CancelledError):
                raise result
            elif isinstance(result, BaseException):
                errors.append(f"{url}: {result}")
                LOGGER.warning("x_tweet: image download failed: %s", result)
        return photos, errors

    async def download_clip(self, url: str) -> DownloadedClip:
        normalised = _normalise_clip_url(url)
        if not normalised:
            raise XFetchError("unsupported clip URL")
        session = await self._ensure_session()
        try:
            async with session.get(
                normalised,
                proxy=self.proxy,
                headers=_VIDEO_HEADERS,
                allow_redirects=True,
            ) as response:
                if response.status != 200:
                    raise XFetchError(f"clip HTTP {response.status}")
                content_type = (
                    response.headers.get("Content-Type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                data = await _read_limited(response, self.max_clip_bytes)
                if content_type and not (
                    content_type.startswith("video/")
                    or content_type == "application/octet-stream"
                ):
                    raise XFetchError(f"not a video clip: {content_type}")
                if data.lstrip().startswith(b"<"):
                    raise XFetchError("clip endpoint returned HTML")
        except asyncio.TimeoutError as exc:
            raise XFetchError("clip request timed out") from exc
        except aiohttp.ClientError as exc:
            raise XFetchError(f"clip network error: {type(exc).__name__}") from exc
        if len(data) > self.max_clip_bytes:
            raise XFetchError("clip too large")
        if not data:
            raise XFetchError("empty clip")
        extension = ".webm" if content_type == "video/webm" else ".mp4"
        return DownloadedClip(data=data, extension=extension, source_url=normalised)

    async def download_clips(
        self, urls: Iterable[str]
    ) -> tuple[list[DownloadedClip], list[str]]:
        """Download GIF/video clips concurrently, preserving input order."""
        url_list = list(urls)
        if not url_list:
            return [], []
        semaphore = asyncio.Semaphore(2)

        async def one(url: str) -> DownloadedClip:
            async with semaphore:
                return await self.download_clip(url)

        results = await asyncio.gather(
            *(one(url) for url in url_list),
            return_exceptions=True,
        )
        clips: list[DownloadedClip] = []
        errors: list[str] = []
        for url, result in zip(url_list, results):
            if isinstance(result, DownloadedClip):
                clips.append(result)
            elif isinstance(result, asyncio.CancelledError):
                raise result
            elif isinstance(result, BaseException):
                errors.append(f"{url}: {result}")
                LOGGER.warning("x_tweet: clip download failed: %s", result)
        return clips, errors


def _image_extension(content_type: str, data: bytes) -> str:
    known = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
    }
    if content_type in known:
        return known[content_type]
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"GIF8"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".jpg"
