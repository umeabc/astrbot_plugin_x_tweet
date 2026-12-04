"""Optional client for an external NSFW moderation worker.

The plugin deliberately does not bundle a model.  It only talks to a worker
whose URL and model name are explicitly configured, so deployments without a
worker keep the original lightweight behaviour.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import time
from typing import Any, Iterable
from urllib.parse import urlparse

import aiohttp

LOGGER = logging.getLogger(__name__)

_MAX_RESPONSE_BYTES = 1024 * 1024
_BAD_LABELS = frozenset(
    {"nsfw", "explicit", "porn", "pornography", "hentai", "sexual", "adult"}
)


class NSFWError(Exception):
    """The moderation worker could not produce a trustworthy result."""

    def __init__(self, message: str, *, user_message: str | None = None) -> None:
        super().__init__(message)
        self.user_message = user_message or "图片内容安全检查失败，已取消发送。"


class NSFWBlocked(NSFWError):
    """The worker classified at least one image as unsafe."""

    def __init__(self, reason: str = "", score: float | None = None) -> None:
        detail = reason or "worker marked the image as unsafe"
        super().__init__(
            f"NSFW blocked: {detail}",
            user_message="图片未通过内容安全检查，已取消发送。",
        )
        self.reason = detail
        self.score = score


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "1", "unsafe", "blocked"):
            return True
        if text in ("false", "no", "0", "safe", "ok"):
            return False
    return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0 and number <= 100.0:
        number /= 100.0
    return number


def _labels(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, dict):
        return [str(key) for key, enabled in value.items() if enabled]
    return [str(value)]


def interpret_response(
    data: Any, threshold: float = 0.8
) -> tuple[bool, float | None, str]:
    """Normalise common worker response shapes.

    Returns ``(safe, score, reason)`` or raises NSFWError when the response
    contains no usable decision.
    """
    if not isinstance(data, dict):
        raise NSFWError("worker response is not a JSON object")
    for key in ("result", "data", "moderation"):
        nested = data.get(key)
        if isinstance(nested, dict) and any(
            item in nested for item in ("safe", "nsfw", "score", "nsfw_score", "labels")
        ):
            data = nested
            break

    safe = _as_bool(data.get("safe"))
    nsfw = _as_bool(data.get("nsfw"))
    blocked = _as_bool(data.get("blocked"))
    score = _as_float(
        data.get("score", data.get("nsfw_score", data.get("nsfwScore")))
    )
    labels = _labels(data.get("labels", data.get("label")))
    bad_labels = sorted(
        label.lower() for label in (labels or []) if label.lower() in _BAD_LABELS
    )
    reason = str(
        data.get("reason")
        or data.get("detail")
        or (", ".join(bad_labels) if bad_labels else "")
    ).strip()

    unsafe = (
        safe is False
        or nsfw is True
        or blocked is True
        or bool(bad_labels)
        or (score is not None and score >= max(0.0, min(1.0, threshold)))
    )
    if unsafe:
        return False, score, reason or "unsafe"
    if (
        safe is True
        or nsfw is False
        or blocked is False
        or score is not None
        or labels is not None
    ):
        return True, score, reason
    raise NSFWError("worker response has no usable moderation result")


async def _read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await response.content.read(min(64 * 1024, limit - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise NSFWError("worker response too large")
        chunks.append(chunk)
    return b"".join(chunks)


class NSFWClient:
    """HTTP client for a configurable, external image moderation worker."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        worker_url: str = "",
        token: str = "",
        proxy: str = "",
        model: str = "",
        model_params: Any = None,
        threshold: float = 0.8,
        timeout: float = 15.0,
        fail_closed: bool = True,
        cache_ttl: int = 3600,
    ) -> None:
        self.enabled = bool(enabled)
        self.worker_url = str(worker_url or "").strip()
        self.token = str(token or "").strip()
        self.proxy = str(proxy or "").strip() or None
        self.model = str(model or "").strip()
        self.threshold = max(0.0, min(1.0, float(threshold)))
        self.timeout = max(3.0, float(timeout))
        self.fail_closed = bool(fail_closed)
        self.cache_ttl = max(0, int(cache_ttl))
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[str, tuple[float, bool, str]] = {}
        self.config_error = ""
        self.model_params = self._parse_params(model_params)
        if self.enabled:
            self._validate()

    @property
    def active(self) -> bool:
        return self.enabled and not self.config_error

    def _parse_params(self, value: Any) -> dict[str, Any]:
        if value is None or value == "":
            return {}
        if isinstance(value, dict):
            return dict(value)
        try:
            parsed = json.loads(str(value))
        except (TypeError, ValueError):
            self.config_error = "nsfw_model_params is not valid JSON"
            return {}
        if not isinstance(parsed, dict):
            self.config_error = "nsfw_model_params must be a JSON object"
            return {}
        return parsed

    def _validate(self) -> None:
        if not self.worker_url:
            self.config_error = "nsfw_worker_url is empty"
            return
        parsed = urlparse(self.worker_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            self.config_error = "nsfw_worker_url must be an http(s) URL"
            return
        if not self.model:
            self.config_error = "nsfw_model is empty"

    async def start(self) -> None:
        if not self.enabled or self.config_error:
            return
        if self._session is not None and not self._session.closed:
            return
        self._session = aiohttp.ClientSession(
            trust_env=False,
            connector=aiohttp.TCPConnector(limit=4),
            timeout=aiohttp.ClientTimeout(total=self.timeout),
        )

    async def close(self) -> None:
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            await session.close()

    async def check_photos(self, photos: Iterable[Any], tweet_id: str = "") -> None:
        """Check every image, raising NSFWBlocked or NSFWError on failure."""
        if not self.enabled:
            return
        if self.config_error:
            raise NSFWError(
                self.config_error,
                user_message="鉴黄服务配置不完整，已取消发送图片。",
            )
        for photo in photos:
            await self.check_image(
                getattr(photo, "data", b""),
                getattr(photo, "extension", ".jpg"),
                tweet_id=tweet_id,
            )

    async def check_image(
        self, data: bytes, extension: str = ".jpg", *, tweet_id: str = ""
    ) -> None:
        if not self.enabled:
            return
        if self.config_error:
            raise NSFWError(
                self.config_error,
                user_message="鉴黄服务配置不完整，已取消发送图片。",
            )
        if not data:
            raise NSFWError("empty image")

        digest = hashlib.sha256(data).hexdigest()
        cached = self._cache_get(digest)
        if cached is not None:
            safe, reason = cached
            if not safe:
                raise NSFWBlocked(reason)
            return

        mime = mimetypes.guess_type("x" + str(extension))[0] or "image/jpeg"
        payload = {
            "image_base64": base64.b64encode(data).decode("ascii"),
            "mime_type": mime,
            "model": self.model,
            "parameters": self.model_params,
            "threshold": self.threshold,
            "tweet_id": tweet_id,
        }
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token

        session = await self._ensure_session()
        try:
            async with session.post(
                self.worker_url,
                json=payload,
                headers=headers,
                proxy=self.proxy,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise NSFWError(f"worker HTTP {response.status}")
                body = await _read_limited(response, _MAX_RESPONSE_BYTES)
        except asyncio.TimeoutError as exc:
            raise NSFWError("worker request timed out") from exc
        except aiohttp.ClientError as exc:
            raise NSFWError(f"worker network error: {type(exc).__name__}") from exc

        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NSFWError(f"worker returned invalid JSON: {exc}") from exc
        safe, score, reason = interpret_response(parsed, self.threshold)
        self._cache_set(digest, safe, reason)
        if not safe:
            raise NSFWBlocked(reason, score)
        LOGGER.debug("x_tweet: NSFW check passed (score=%s)", score)

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            await self.start()
        if self._session is None:
            raise NSFWError("worker session is unavailable")
        return self._session

    def _cache_get(self, digest: str) -> tuple[bool, str] | None:
        if self.cache_ttl <= 0:
            return None
        item = self._cache.get(digest)
        if item is None:
            return None
        created, safe, reason = item
        if time.monotonic() - created > self.cache_ttl:
            self._cache.pop(digest, None)
            return None
        return safe, reason

    def _cache_set(self, digest: str, safe: bool, reason: str) -> None:
        if self.cache_ttl <= 0:
            return
        if len(self._cache) > 512:
            oldest = min(self._cache.items(), key=lambda pair: pair[1][0])[0]
            self._cache.pop(oldest, None)
        self._cache[digest] = (time.monotonic(), safe, reason)

    def clear_cache(self) -> None:
        self._cache.clear()
