"""AstrBot plugin: turn an X/Twitter link into author, text, images and GIFs.

Usage:
    https://x.com/Iroha_14K/status/2002542796918698349
    /x https://x.com/Iroha_14K/status/2002542796918698349/photo/2

Two to nine media items are composed into one collage.  A tweet with more than
nine items requires a ``/photo/<index>`` link and then sends only that item.
Multiple GIFs are represented by first-frame thumbnails with a GIF badge.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import tempfile
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

from astrbot.api import logger

try:  # Older AstrBot releases did not export this alias.
    from astrbot.api import AstrBotConfig
except ImportError:  # pragma: no cover - compatibility path
    AstrBotConfig = dict  # type: ignore[assignment,misc]

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain, Video
from astrbot.api.star import Context, Star

try:  # loaded as data.plugins.astrbot_plugin_x_tweet.main
    from .collage import CollageError, make_collage
    from .formatter import format_tweet_text, needs_confirmation
    from .gif import GifConversionError, convert_to_gif, extract_first_frame
    from .nsfw import NSFWBlocked, NSFWClient, NSFWError
    from .translator import LLMTranslator, TranslationError
    from .x_client import (
        CONFIRM_RE,
        DEFAULT_PROVIDERS,
        LINK_RE,
        SUPPORTED_PROVIDERS,
        DownloadedPhoto,
        Tweet,
        TweetNotFound,
        XClient,
        XFetchError,
        extract_photo_index,
        extract_tweet_id,
        extract_tweet_language,
        is_yes,
    )
except ImportError:  # loaded as a loose module during development
    from collage import CollageError, make_collage  # type: ignore
    from formatter import format_tweet_text, needs_confirmation  # type: ignore
    from gif import GifConversionError, convert_to_gif, extract_first_frame  # type: ignore
    from nsfw import NSFWBlocked, NSFWClient, NSFWError  # type: ignore
    from translator import LLMTranslator, TranslationError  # type: ignore
    from x_client import (  # type: ignore
        CONFIRM_RE,
        DEFAULT_PROVIDERS,
        LINK_RE,
        SUPPORTED_PROVIDERS,
        DownloadedPhoto,
        Tweet,
        TweetNotFound,
        XClient,
        XFetchError,
        extract_photo_index,
        extract_tweet_id,
        extract_tweet_language,
        is_yes,
    )


@dataclass(slots=True)
class _PendingImages:
    tweet: Tweet
    created_at: float


def _config_get(config: Any, key: str, default: Any) -> Any:
    try:
        return config.get(key, default)
    except Exception:
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on", "是", "开启"):
            return True
        if text in ("0", "false", "no", "off", "否", "关闭"):
            return False
    if value is None:
        return default
    return bool(value)


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _normalise_providers(value: Any) -> list[str]:
    if isinstance(value, str):
        candidates = re.split(r"[\s,，]+", value)
    elif isinstance(value, (list, tuple, set)):
        candidates = list(value)
    else:
        candidates = []
    providers: list[str] = []
    for candidate in candidates:
        name = str(candidate).strip().lower()
        if name in SUPPORTED_PROVIDERS and name not in providers:
            providers.append(name)
    return providers or list(DEFAULT_PROVIDERS)


def _parse_config(config: Any) -> dict[str, Any]:
    return {
        "proxy": str(_config_get(config, "proxy", "") or "").strip(),
        "timeout_seconds": _clamp_int(
            _config_get(config, "timeout_seconds", 15), 15, 3, 120
        ),
        "max_images_before_ask": _clamp_int(
            _config_get(config, "max_images_before_ask", 4), 4, 1, 20
        ),
        "confirm_timeout_seconds": _clamp_int(
            _config_get(config, "confirm_timeout_seconds", 120), 120, 15, 600
        ),
        "providers": _normalise_providers(
            _config_get(config, "providers", DEFAULT_PROVIDERS)
        ),
        "include_quote": _as_bool(_config_get(config, "include_quote", True), True),
        "include_source_link": _as_bool(
            _config_get(config, "include_source_link", False), False
        ),
        "include_stats": _as_bool(_config_get(config, "include_stats", True), True),
        "include_time": _as_bool(_config_get(config, "include_time", True), True),
        "timezone": str(
            _config_get(config, "timezone", "Asia/Shanghai") or ""
        ).strip(),
        "nsfw_enabled": _as_bool(_config_get(config, "nsfw_enabled", False), False),
        "nsfw_worker_url": str(
            _config_get(config, "nsfw_worker_url", "") or ""
        ).strip(),
        "nsfw_worker_token": str(
            _config_get(config, "nsfw_worker_token", "") or ""
        ).strip(),
        "nsfw_worker_proxy": str(
            _config_get(config, "nsfw_worker_proxy", "") or ""
        ).strip(),
        "nsfw_model": str(_config_get(config, "nsfw_model", "") or "").strip(),
        "nsfw_model_params": _config_get(config, "nsfw_model_params", ""),
        "nsfw_threshold": _clamp_float(
            _config_get(config, "nsfw_threshold", 0.8), 0.8, 0.0, 1.0
        ),
        "nsfw_timeout_seconds": _clamp_int(
            _config_get(config, "nsfw_timeout_seconds", 15), 15, 3, 120
        ),
        "nsfw_fail_closed": _as_bool(
            _config_get(config, "nsfw_fail_closed", True), True
        ),
        "nsfw_cache_ttl_seconds": _clamp_int(
            _config_get(config, "nsfw_cache_ttl_seconds", 3600), 3600, 0, 86400
        ),
        "translate_provider_id": str(
            _config_get(config, "translate_provider_id", "") or ""
        ).strip(),
        "translate_model": str(
            _config_get(config, "translate_model", "") or ""
        ).strip(),
        "translate_timeout_seconds": _clamp_int(
            _config_get(config, "translate_timeout_seconds", 30), 30, 5, 120
        ),
        "gif_max_width": _clamp_int(
            _config_get(config, "gif_max_width", 640), 640, 160, 1280
        ),
        "gif_fps": _clamp_int(_config_get(config, "gif_fps", 15), 15, 5, 30),
        "gif_max_seconds": _clamp_int(
            _config_get(config, "gif_max_seconds", 10), 10, 1, 30
        ),
        "gif_max_bytes": _clamp_int(
            _config_get(config, "gif_max_bytes", 30 * 1024 * 1024),
            30 * 1024 * 1024,
            1 * 1024 * 1024,
            100 * 1024 * 1024,
        ),
        "gif_ffmpeg_path": str(
            _config_get(config, "gif_ffmpeg_path", "") or ""
        ).strip(),
        "gif_fallback_video": _as_bool(
            _config_get(config, "gif_fallback_video", True), True
        ),
        "collage_enabled": _as_bool(
            _config_get(config, "collage_enabled", True), True
        ),
        "collage_max_images": _clamp_int(
            _config_get(config, "collage_max_images", 9), 9, 1, 9
        ),
        "collage_cell_size": _clamp_int(
            _config_get(config, "collage_cell_size", 512), 512, 160, 1024
        ),
        "collage_gap": _clamp_int(
            _config_get(config, "collage_gap", 8), 8, 0, 32
        ),
        "collage_fit": str(
            _config_get(config, "collage_fit", "cover") or "cover"
        ).strip().lower(),
        "collage_bg": str(
            _config_get(config, "collage_bg", "#111111") or "#111111"
        ).strip(),
        "max_response_bytes": _clamp_int(
            _config_get(config, "max_response_bytes", 2 * 1024 * 1024),
            2 * 1024 * 1024,
            64 * 1024,
            10 * 1024 * 1024,
        ),
        "max_image_bytes": _clamp_int(
            _config_get(config, "max_image_bytes", 20 * 1024 * 1024),
            20 * 1024 * 1024,
            256 * 1024,
            50 * 1024 * 1024,
        ),
    }


def _event_message(event: AstrMessageEvent) -> str:
    try:
        return str(event.get_message_str() or "")
    except Exception:
        return str(getattr(event, "message_str", "") or "")


class XTweetPlugin(Star):
    """X link preview with per-plugin proxy and multi-image confirmation."""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self._raw_config = config if config is not None else {}
        self._cfg = _parse_config(self._raw_config)
        self._client: XClient | None = None
        self._nsfw: NSFWClient | None = None
        self._translator: LLMTranslator | None = None
        self._pending: dict[str, _PendingImages] = {}

    # -- lifecycle ---------------------------------------------------------

    async def initialize(self) -> None:
        self._cfg = _parse_config(self._raw_config)
        await self._ensure_client()
        nsfw = await self._ensure_nsfw()
        if nsfw.enabled and nsfw.config_error:
            logger.error("x_tweet NSFW config error: %s", nsfw.config_error)
        elif nsfw.enabled:
            logger.info(
                "x_tweet NSFW check: worker=%s model=%s threshold=%s fail_closed=%s",
                "configured",
                nsfw.model,
                nsfw.threshold,
                nsfw.fail_closed,
            )
        else:
            logger.info("x_tweet NSFW check: disabled")
        logger.info(
            "x_tweet initialized: providers=%s, proxy=%s, image_limit=%s",
            ",".join(self._cfg["providers"]),
            "configured" if self._cfg["proxy"] else "direct",
            self._cfg["max_images_before_ask"],
        )

    async def terminate(self) -> None:
        self._pending.clear()
        client = self._client
        self._client = None
        nsfw = self._nsfw
        self._nsfw = None
        if client is not None:
            await client.close()
        if nsfw is not None:
            await nsfw.close()

    async def _ensure_nsfw(self) -> NSFWClient:
        if self._nsfw is None:
            self._nsfw = NSFWClient(
                enabled=self._cfg["nsfw_enabled"],
                worker_url=self._cfg["nsfw_worker_url"],
                token=self._cfg["nsfw_worker_token"],
                proxy=self._cfg["nsfw_worker_proxy"],
                model=self._cfg["nsfw_model"],
                model_params=self._cfg["nsfw_model_params"],
                threshold=self._cfg["nsfw_threshold"],
                timeout=self._cfg["nsfw_timeout_seconds"],
                fail_closed=self._cfg["nsfw_fail_closed"],
                cache_ttl=self._cfg["nsfw_cache_ttl_seconds"],
            )
        await self._nsfw.start()
        return self._nsfw

    def _ensure_translator(self) -> LLMTranslator:
        if self._translator is None:
            self._translator = LLMTranslator(
                self.context,
                provider_id=self._cfg["translate_provider_id"],
                model=self._cfg["translate_model"],
                timeout=self._cfg["translate_timeout_seconds"],
            )
        return self._translator

    async def _ensure_client(self) -> XClient:
        if self._client is None:
            self._client = XClient(
                proxy=self._cfg["proxy"],
                timeout=self._cfg["timeout_seconds"],
                providers=self._cfg["providers"],
                max_response_bytes=self._cfg["max_response_bytes"],
                max_image_bytes=self._cfg["max_image_bytes"],
                max_clip_bytes=self._cfg["gif_max_bytes"],
            )
        await self._client.start()
        return self._client

    # -- handlers ----------------------------------------------------------

    @filter.regex(LINK_RE.pattern, priority=100)
    async def on_x_link(self, event: AstrMessageEvent) -> AsyncIterator[Any]:
        """Handle a tweet URL, with or without the /x prefix."""
        raw = _event_message(event)
        tweet_id = extract_tweet_id(raw)
        if not tweet_id:
            return
        requested_language = extract_tweet_language(raw)
        photo_index = extract_photo_index(raw)

        try:
            client = await self._ensure_client()
            tweet = await client.fetch_tweet(tweet_id)
        except TweetNotFound:
            yield event.plain_result("❌ 推文不存在、已被删除，或该账号受保护。")
            self._stop(event)
            return
        except XFetchError as exc:
            logger.warning("x_tweet: fetch %s failed: %s", tweet_id, exc)
            yield event.plain_result(f"❌ 获取推文失败：{exc.user_message}")
            self._stop(event)
            return
        except Exception:
            logger.exception("x_tweet: unexpected fetch failure for %s", tweet_id)
            yield event.plain_result("❌ 获取推文时发生异常，请查看 AstrBot 日志。")
            self._stop(event)
            return

        max_collage = self._cfg["collage_max_images"]
        photo_urls: list[str] | None = None
        gif_urls: list[str] | None = None
        collage = False
        total_media = len(tweet.photos) + len(tweet.gifs)
        if photo_index is not None:
            if photo_index < 1:
                yield event.plain_result("❌ 图片序号必须从 1 开始。")
                self._stop(event)
                return
            if photo_index > total_media:
                yield event.plain_result(
                    f"❌ 该推文只有 {total_media} 张图片，没有第 {photo_index} 张。"
                )
                self._stop(event)
                return
            if photo_index <= len(tweet.photos):
                photo_urls = [tweet.photos[photo_index - 1]]
                gif_urls = []
            else:
                gif_urls = [tweet.gifs[photo_index - len(tweet.photos) - 1].url]
                photo_urls = []
        else:
            if total_media > max_collage:
                yield event.plain_result(
                    f"❌ 该推文有 {total_media} 张图片，超过 {max_collage} 张。\n"
                    "请使用带 /photo/序号 的链接指定单张图片，例如：\n"
                    f"{tweet.url}/photo/1"
                )
                self._stop(event)
                return
            photo_urls = tweet.photos
            gif_urls = [gif.url for gif in tweet.gifs]
            collage = self._cfg["collage_enabled"] and total_media > 1

        translation = None
        translation_warning = ""
        if (
            requested_language
            and tweet.text
            and not str(tweet.lang or "").lower().startswith("zh")
        ):
            try:
                result = await self._ensure_translator().translate(event, tweet.text)
                text_value = result.text.strip()
                if text_value and text_value != tweet.text.strip():
                    translation = text_value
                if result.warning:
                    translation_warning = result.warning
            except TranslationError as exc:
                logger.warning("x_tweet: translation failed: %s", exc)
                translation_warning = f"⚠️ {exc.user_message}"
            except Exception:
                logger.exception("x_tweet: unexpected translation failure")
                translation_warning = "⚠️ 自动翻译失败，已显示原文。"

        try:
            result = await self._render(
                event,
                tweet,
                include_text=True,
                translation=translation,
                translation_warning=translation_warning,
                photo_urls=photo_urls,
                gif_urls=gif_urls,
                collage=collage,
            )
        except Exception:
            logger.exception("x_tweet: render failed for %s", tweet_id)
            result = event.plain_result("❌ 发送推文时发生异常，请查看 AstrBot 日志。")
        yield result
        self._stop(event)

    @filter.regex(CONFIRM_RE.pattern, priority=110)
    async def on_confirm(self, event: AstrMessageEvent) -> AsyncIterator[Any]:
        """Consume the 是/否 reply that belongs to this sender's pending tweet."""
        raw = _event_message(event)
        if not CONFIRM_RE.match(raw.strip()):
            return

        key = self._pending_key(event)
        pending = self._pending.pop(key, None)
        if pending is None:
            return

        if time.monotonic() - pending.created_at > self._cfg["confirm_timeout_seconds"]:
            yield event.plain_result("⏰ 图片确认已超时，请重新发送推文链接。")
            self._stop(event)
            return

        if is_yes(raw):
            try:
                result = await self._render(event, pending.tweet, include_text=False)
            except Exception:
                logger.exception("x_tweet: render confirmed images failed")
                result = event.plain_result("❌ 发送图片时发生异常，请查看 AstrBot 日志。")
            yield result
        else:
            yield event.plain_result("好的，不发送图片。")
        self._stop(event)

    # -- rendering ---------------------------------------------------------

    async def _render(
        self,
        event: AstrMessageEvent,
        tweet: Tweet,
        *,
        include_text: bool,
        translation: str | None = None,
        translation_warning: str = "",
        photo_urls: list[str] | None = None,
        gif_urls: list[str] | None = None,
        collage: bool = False,
    ) -> Any:
        parts: list[Any] = []
        caption = ""
        if include_text:
            caption = format_tweet_text(
                tweet,
                include_quote=self._cfg["include_quote"],
                include_source_link=self._cfg["include_source_link"],
                include_stats=self._cfg["include_stats"],
                include_time=self._cfg["include_time"],
                timezone_name=self._cfg["timezone"],
                translation=translation,
                translation_warning=translation_warning,
            )
            if caption:
                parts.append(Plain(caption))

        client = await self._ensure_client()
        photo_list = list(photo_urls) if photo_urls is not None else list(tweet.photos)
        gif_url_list = (
            list(gif_urls)
            if gif_urls is not None
            else [gif.url for gif in tweet.gifs]
        )
        photos, errors = await client.download_photos(photo_list)
        clips, clip_errors = await client.download_clips(gif_url_list)
        errors.extend(clip_errors)
        clip_info = {gif.url: gif for gif in tweet.gifs}

        gif_outputs: list[tuple[str, bytes]] = []
        video_clips: list[Any] = []
        gif_warning = ""
        gif_thumbnails: list[bytes] = []
        multi_gif_collage = False
        if len(clips) > 1 and self._cfg["collage_enabled"]:
            max_gifs = self._cfg["collage_max_images"]
            selected_clips = clips[:max_gifs]
            if len(clips) > max_gifs:
                gif_warning = f"⚠️ GIF 超过 {max_gifs} 个，仅使用前 {max_gifs} 个缩略图。"
            for clip in selected_clips:
                try:
                    gif_thumbnails.append(await self._gif_thumbnail(event, clip))
                except GifConversionError as exc:
                    logger.warning("x_tweet: GIF first-frame extraction failed: %s", exc)
                    gif_thumbnails = []
                    break
            multi_gif_collage = len(gif_thumbnails) > 1

        if not multi_gif_collage:
            for clip in clips:
                try:
                    gif_path = await self._convert_clip(event, clip)
                    with open(gif_path, "rb") as handle:
                        gif_outputs.append((gif_path, handle.read()))
                except GifConversionError as exc:
                    logger.warning("x_tweet: GIF conversion failed: %s", exc)
                    if self._cfg["gif_fallback_video"]:
                        video_clips.append(clip)
                        gif_warning = "⚠️ GIF 转换失败，已改为发送视频。"
                    else:
                        errors.append(f"{clip.source_url}: {exc}")

        moderation_items = list(photos)
        if multi_gif_collage:
            for frame in gif_thumbnails:
                moderation_items.append(DownloadedPhoto(data=frame, extension=".jpg"))
        else:
            for _, gif_bytes in gif_outputs:
                moderation_items.append(
                    DownloadedPhoto(data=gif_bytes, extension=".gif")
                )
        if self._cfg["nsfw_enabled"] and video_clips:
            for clip in video_clips:
                info = clip_info.get(clip.source_url)
                if info and info.thumbnail_url:
                    try:
                        thumbnail = await client.download_photo(info.thumbnail_url)
                        moderation_items.append(thumbnail)
                    except Exception as exc:
                        logger.warning(
                            "x_tweet: GIF fallback thumbnail check failed: %s", exc
                        )

        moderation_warning = ""
        if moderation_items:
            try:
                nsfw = await self._ensure_nsfw()
                await nsfw.check_photos(moderation_items, tweet_id=tweet.id)
            except NSFWBlocked as exc:
                logger.warning("x_tweet: image blocked by NSFW worker: %s", exc.reason)
                return self._blocked_chain(
                    event,
                    caption,
                    "🚫 图片未通过内容安全检查，已取消发送。",
                )
            except NSFWError as exc:
                logger.warning("x_tweet: NSFW worker unavailable: %s", exc)
                if self._cfg["nsfw_fail_closed"]:
                    return self._blocked_chain(
                        event,
                        caption,
                        "⚠️ 图片内容安全检查失败，已取消发送。",
                    )
                moderation_warning = "⚠️ 鉴黄服务不可用，本次图片未完成安全检查。"

        send_photos = photos
        collage_warning = ""
        if collage and len(photos) > 1:
            max_pictures = self._cfg["collage_max_images"]
            subset = photos[:max_pictures]
            if len(photos) > max_pictures:
                collage_warning = (
                    f"⚠️ 图片超过 {max_pictures} 张，仅使用前 {max_pictures} 张拼图。"
                )
            try:
                collage_bytes = await asyncio.to_thread(
                    make_collage,
                    [photo.data for photo in subset],
                    cell_size=self._cfg["collage_cell_size"],
                    gap=self._cfg["collage_gap"],
                    fit=self._cfg["collage_fit"],
                    background=self._cfg["collage_bg"],
                )
                collage_photo = DownloadedPhoto(
                    data=collage_bytes, extension=".jpg", source_url="collage"
                )
                component = self._image_component(event, collage_photo)
                if component is None:
                    raise CollageError("无法创建拼图组件")
                parts.append(component)
                send_photos = []
            except CollageError as exc:
                logger.warning("x_tweet: collage failed: %s", exc)
                collage_warning = "⚠️ 拼图失败，已改为分别发送。"
                send_photos = subset

        for photo in send_photos:
            component = self._image_component(event, photo)
            if component is not None:
                parts.append(component)
            else:
                errors.append(photo.source_url or "image")

        if multi_gif_collage and len(gif_thumbnails) > 1:
            try:
                collage_bytes = await asyncio.to_thread(
                    make_collage,
                    gif_thumbnails,
                    cell_size=self._cfg["collage_cell_size"],
                    gap=self._cfg["collage_gap"],
                    fit=self._cfg["collage_fit"],
                    background=self._cfg["collage_bg"],
                    badges=["GIF"] * len(gif_thumbnails),
                )
                collage_photo = DownloadedPhoto(
                    data=collage_bytes, extension=".jpg", source_url="gif-collage"
                )
                component = self._image_component(event, collage_photo)
                if component is None:
                    raise CollageError("无法创建 GIF 缩略图组件")
                parts.append(component)
            except CollageError as exc:
                logger.warning("x_tweet: GIF thumbnail collage failed: %s", exc)
                gif_warning = "⚠️ GIF 缩略图拼图失败，已分别发送缩略图。"
                for frame in gif_thumbnails:
                    component = self._image_component(
                        event,
                        DownloadedPhoto(data=frame, extension=".jpg", source_url="gif"),
                    )
                    if component is not None:
                        parts.append(component)
                    else:
                        errors.append("GIF thumbnail")

        for gif_path, gif_bytes in gif_outputs:
            component = self._gif_component(event, gif_path, gif_bytes)
            if component is not None:
                parts.append(component)
            else:
                errors.append("GIF")

        for clip in video_clips:
            component = self._video_component(event, clip.data)
            if component is not None:
                parts.append(component)
            else:
                errors.append(clip.source_url or "video")

        has_media = bool(
            photos or gif_outputs or video_clips or multi_gif_collage
        )
        if errors:
            if has_media:
                parts.append(Plain(f"⚠️ {len(errors)} 个媒体下载失败。"))
            else:
                parts.append(Plain("❌ 图片下载失败，请检查插件代理设置。"))
        if gif_warning:
            parts.append(Plain(gif_warning))
        if collage_warning:
            parts.append(Plain(collage_warning))
        if moderation_warning:
            parts.append(Plain(moderation_warning))

        if not parts:
            parts.append(Plain("这条推文没有可发送的内容。"))
        return event.chain_result(parts)

    @staticmethod
    def _blocked_chain(event: AstrMessageEvent, caption: str, message: str) -> Any:
        parts: list[Any] = []
        if caption:
            parts.append(Plain(caption))
        parts.append(Plain(message))
        return event.chain_result(parts)

    async def _gif_thumbnail(self, event: AstrMessageEvent, clip: Any) -> bytes:
        source_path = self._write_temp(event, clip.data, clip.extension)
        fd, output_path = tempfile.mkstemp(
            prefix="astrbot_x_tweet_frame_", suffix=".jpg"
        )
        os.close(fd)
        try:
            await extract_first_frame(
                source_path,
                output_path,
                width=self._cfg["collage_cell_size"],
                ffmpeg_path=self._cfg["gif_ffmpeg_path"],
            )
            with open(output_path, "rb") as handle:
                return handle.read()
        except Exception as exc:
            if isinstance(exc, GifConversionError):
                raise
            raise GifConversionError(str(exc)) from exc
        finally:
            self._remove_temp(event, source_path)
            self._remove_temp(event, output_path)

    async def _convert_clip(self, event: AstrMessageEvent, clip: Any) -> str:
        source_path = self._write_temp(event, clip.data, clip.extension)
        fd, gif_path = tempfile.mkstemp(prefix="astrbot_x_tweet_gif_", suffix=".gif")
        os.close(fd)
        try:
            await convert_to_gif(
                source_path,
                gif_path,
                width=self._cfg["gif_max_width"],
                fps=self._cfg["gif_fps"],
                max_seconds=self._cfg["gif_max_seconds"],
                ffmpeg_path=self._cfg["gif_ffmpeg_path"],
            )
        except Exception as exc:
            self._remove_temp(event, source_path)
            self._remove_temp(event, gif_path)
            if isinstance(exc, GifConversionError):
                raise
            raise GifConversionError(str(exc)) from exc
        self._remove_temp(event, source_path)
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            try:
                track(gif_path)
            except Exception:
                pass
        return gif_path

    def _write_temp(self, event: AstrMessageEvent, data: bytes, suffix: str) -> str:
        fd, path = tempfile.mkstemp(prefix="astrbot_x_tweet_", suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except Exception:
            self._remove_temp(event, path)
            raise
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            try:
                track(path)
            except Exception:
                pass
        return path

    def _gif_component(
        self, event: AstrMessageEvent, path: str, data: bytes
    ) -> Any | None:
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            try:
                return Image.fromFileSystem(path)
            except Exception:
                logger.debug("x_tweet: GIF path failed, using bytes")
                self._remove_temp(event, path)
        else:
            self._remove_temp(event, path)
        try:
            return Image.fromBytes(data)
        except Exception:
            try:
                return Image(file="base64://" + base64.b64encode(data).decode("ascii"))
            except Exception:
                logger.exception("x_tweet: could not build GIF component")
                return None

    def _video_component(self, event: AstrMessageEvent, data: bytes) -> Any | None:
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            path: str | None = None
            try:
                path = self._write_temp(event, data, ".mp4")
                return Video.fromFileSystem(path)
            except Exception:
                logger.debug("x_tweet: video path failed, using base64")
                if path:
                    self._remove_temp(event, path)
        try:
            return Video.fromBase64(base64.b64encode(data).decode("ascii"))
        except Exception:
            try:
                return Video(file="base64://" + base64.b64encode(data).decode("ascii"))
            except Exception:
                logger.exception("x_tweet: could not build video component")
                return None

    def _image_component(self, event: AstrMessageEvent, photo: Any) -> Any | None:
        """Use an event-scoped temp file where possible, else base64."""
        path: str | None = None
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            try:
                fd, path = tempfile.mkstemp(
                    prefix="astrbot_x_tweet_", suffix=photo.extension
                )
                with os.fdopen(fd, "wb") as handle:
                    handle.write(photo.data)
                track(path)
                return Image.fromFileSystem(path)
            except Exception:
                logger.debug("x_tweet: temp image path failed, using base64")
                if path:
                    self._remove_temp(event, path)
                path = None

        try:
            return Image.fromBytes(photo.data)
        except Exception:
            try:
                encoded = base64.b64encode(photo.data).decode("ascii")
                return Image(file=f"base64://{encoded}")
            except Exception:
                logger.exception("x_tweet: could not build image component")
                return None

    @staticmethod
    def _remove_temp(event: AstrMessageEvent, path: str) -> None:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        untrack = getattr(event, "untrack_temporary_local_file", None)
        if callable(untrack):
            try:
                untrack(path)
            except Exception:
                pass

    # -- pending state -----------------------------------------------------

    def _pending_key(self, event: AstrMessageEvent) -> str:
        try:
            platform = str(event.get_platform_name() or "")
        except Exception:
            platform = ""
        try:
            platform_id = str(event.get_platform_id() or "")
        except Exception:
            platform_id = ""
        session = ""
        try:
            session = str(event.unified_msg_origin or "")
        except Exception:
            pass
        if not session:
            try:
                session = str(event.get_session_id() or "")
            except Exception:
                session = ""
        try:
            sender = str(event.get_sender_id() or "")
        except Exception:
            sender = ""
        return f"{platform}:{platform_id}|{session}|{sender or 'unknown'}"

    def _purge_pending(self) -> None:
        timeout = self._cfg["confirm_timeout_seconds"]
        now = time.monotonic()
        for key, pending in list(self._pending.items()):
            if now - pending.created_at > timeout:
                self._pending.pop(key, None)

    @staticmethod
    def _stop(event: AstrMessageEvent) -> None:
        try:
            event.stop_event()
        except Exception:
            pass
