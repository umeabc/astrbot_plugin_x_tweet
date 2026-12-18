from __future__ import annotations

import asyncio
import logging
import sys
import types
from dataclasses import dataclass
from typing import Any

# ---- Minimal AstrBot API stubs ------------------------------------------------
# The real plugin is loaded by AstrBot; these stubs let the pure handler flow be
# tested without installing the full framework.
astrbot = types.ModuleType("astrbot")
api = types.ModuleType("astrbot.api")
api.logger = logging.getLogger("astrbot_plugin_x_tweet.tests")
api.AstrBotConfig = dict
astrbot.api = api
sys.modules["astrbot"] = astrbot
sys.modules["astrbot.api"] = api

event_mod = types.ModuleType("astrbot.api.event")


class AstrMessageEvent:  # noqa: D101 - stub
    pass


class _Filter:
    @staticmethod
    def regex(*_args: Any, **_kwargs: Any):
        def decorator(function):
            return function

        return decorator


event_mod.AstrMessageEvent = AstrMessageEvent
event_mod.filter = _Filter()
sys.modules["astrbot.api.event"] = event_mod

components_mod = types.ModuleType("astrbot.api.message_components")


@dataclass
class Plain:
    text: str


@dataclass
class Image:
    file: str

    @staticmethod
    def fromFileSystem(path: str) -> "Image":
        return Image(file=f"file:{path}")

    @staticmethod
    def fromBytes(data: bytes) -> "Image":
        return Image(file=f"bytes:{len(data)}")


@dataclass
class Video:
    file: str

    @staticmethod
    def fromFileSystem(path: str) -> "Video":
        return Video(file=f"file:{path}")

    @staticmethod
    def fromBase64(data: str) -> "Video":
        return Video(file=f"base64:{len(data)}")


components_mod.Plain = Plain
components_mod.Image = Image
components_mod.Video = Video
sys.modules["astrbot.api.message_components"] = components_mod

star_mod = types.ModuleType("astrbot.api.star")


class Context:  # noqa: D101 - stub
    pass


class Star:  # noqa: D101 - stub
    def __init__(self, context: Context | None) -> None:
        self.context = context


star_mod.Context = Context
star_mod.Star = Star
sys.modules["astrbot.api.star"] = star_mod

# ------------------------------------------------------------------------------

import astrbot_plugin_x_tweet.main as main_mod  # noqa: E402
from astrbot_plugin_x_tweet.main import XTweetPlugin  # noqa: E402
from astrbot_plugin_x_tweet.gif import GifConversionError  # noqa: E402
from astrbot_plugin_x_tweet.nsfw import NSFWBlocked, NSFWError  # noqa: E402
from astrbot_plugin_x_tweet.translator import TranslationError, TranslationResult  # noqa: E402
from astrbot_plugin_x_tweet.x_client import (  # noqa: E402
    AnimatedMedia,
    DownloadedClip,
    DownloadedPhoto,
    Tweet,
    TweetNotFound,
)


@dataclass
class Result:
    kind: str
    payload: Any


class FakeEvent:
    def __init__(self, text: str, sender: str = "u1", session: str = "s1") -> None:
        self.message_str = text
        self.sender = sender
        self.session = session
        self.stopped = False
        self.temp_files: list[str] = []

    def get_message_str(self) -> str:
        return self.message_str

    def get_platform_name(self) -> str:
        return "test"

    @property
    def unified_msg_origin(self) -> str:
        return f"test:group:{self.session}"

    def get_session_id(self) -> str:
        return self.session

    def get_sender_id(self) -> str:
        return self.sender

    def plain_result(self, text: str) -> Result:
        return Result("plain", text)

    def chain_result(self, chain: list[Any]) -> Result:
        return Result("chain", chain)

    def stop_event(self) -> None:
        self.stopped = True

    def track_temporary_local_file(self, path: str) -> None:
        self.temp_files.append(path)

    def untrack_temporary_local_file(self, path: str) -> None:
        if path in self.temp_files:
            self.temp_files.remove(path)

    def cleanup(self) -> None:
        import os

        for path in list(self.temp_files):
            try:
                os.remove(path)
            except OSError:
                pass
        self.temp_files.clear()


class FakeTranslator:
    def __init__(self, result: str = "北京路站", error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls = 0

    async def translate(self, _event, _text: str) -> TranslationResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return TranslationResult(self.result)


class FakeNSFW:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.enabled = True
        self.calls = 0

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def check_photos(self, _photos, tweet_id: str = "") -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error


class FakeClient:
    def __init__(self, tweet: Tweet | Exception) -> None:
        self.tweet = tweet
        self.download_calls = 0

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def fetch_tweet(self, _tweet_id: str) -> Tweet:
        if isinstance(self.tweet, Exception):
            raise self.tweet
        return self.tweet

    async def download_photos(self, urls: list[str]):
        self.download_calls += 1
        if isinstance(self.tweet, Exception):
            return [], []
        return [
            DownloadedPhoto(data=b"image-bytes", extension=".jpg", source_url=url)
            for url in urls
        ], []

    async def download_clips(self, urls: list[str]):
        if isinstance(self.tweet, Exception):
            return [], []
        return [
            DownloadedClip(data=b"mp4-bytes", extension=".mp4", source_url=url)
            for url in urls
        ], []


def make_tweet(photo_count: int = 1) -> Tweet:
    return Tweet(
        id="2002542796918698349",
        url="https://x.com/i/status/2002542796918698349",
        author_name="黒見いろは＠おうち待機中",
        screen_name="Iroha_14K",
        text="北京路駅",
        lang="ja",
        photos=[
            f"https://pbs.twimg.com/media/{index}.jpg?name=orig"
            for index in range(photo_count)
        ],
    )


def make_gif_tweet() -> Tweet:
    return Tweet(
        id="2132753828940583179",
        url="https://x.com/i/status/2132753828940583179",
        author_name="RoamingTuna",
        screen_name="RoamingTuna",
        text="gif tweet",
        lang="en",
        gifs=[
            AnimatedMedia(
                url="https://video.twimg.com/tweet_video/test.mp4",
                kind="gif",
                thumbnail_url="https://pbs.twimg.com/tweet_video_thumb/test.jpg",
            )
        ],
    )


def make_multi_gif_tweet(count: int = 2) -> Tweet:
    return Tweet(
        id="2132753828940583179",
        url="https://x.com/i/status/2132753828940583179",
        author_name="RoamingTuna",
        screen_name="RoamingTuna",
        text="multi gif tweet",
        lang="en",
        gifs=[
            AnimatedMedia(
                url=f"https://video.twimg.com/tweet_video/test{index}.mp4",
                kind="gif",
                thumbnail_url=f"https://pbs.twimg.com/tweet_video_thumb/test{index}.jpg",
            )
            for index in range(count)
        ],
    )


def make_plugin(
    tweet: Tweet | Exception,
    *,
    nsfw: FakeNSFW | None = None,
    translator: FakeTranslator | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[XTweetPlugin, FakeClient]:
    raw = {
        "proxy": "",
        "max_images_before_ask": 4,
        "confirm_timeout_seconds": 120,
        "providers": ["fxtwitter"],
    }
    if config:
        raw.update(config)
    plugin = XTweetPlugin(None, raw)
    client = FakeClient(tweet)
    plugin._client = client
    plugin._nsfw = nsfw or FakeNSFW()
    plugin._translator = translator or FakeTranslator()
    return plugin, client


async def collect(generator) -> list[Result]:
    return [item async for item in generator]


def _patch_collage(monkeypatch):
    def fake_collage(images, **kwargs):
        return b"collage-bytes"

    monkeypatch.setattr(main_mod, "make_collage", fake_collage)


def test_five_images_are_collaged_into_one_image(monkeypatch) -> None:
    _patch_collage(monkeypatch)
    tweet = make_tweet(5)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert len(results) == 1
        assert results[0].kind == "chain"
        parts = results[0].payload
        images = [part for part in parts if isinstance(part, Image)]
        assert len(images) == 1
        assert images[0].file.endswith(".jpg")
        assert "是否全部发送" not in "".join(
            part.text for part in parts if isinstance(part, Plain)
        )
    finally:
        event.cleanup()


def test_four_images_are_collaged_into_one_image(monkeypatch) -> None:
    _patch_collage(monkeypatch)
    tweet = make_tweet(4)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        assert isinstance(parts[0], Plain)
        assert parts[0].text == "黒見いろは＠おうち待機中 (@Iroha_14K)\n北京路駅"
        assert len([part for part in parts if isinstance(part, Image)]) == 1
    finally:
        event.cleanup()


def test_two_images_are_collaged(monkeypatch) -> None:
    _patch_collage(monkeypatch)
    tweet = make_tweet(2)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        images = [part for part in results[0].payload if isinstance(part, Image)]
        assert len(images) == 1
    finally:
        event.cleanup()


def test_ten_images_without_photo_index_is_rejected() -> None:
    tweet = make_tweet(10)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert len(results) == 1
        assert results[0].kind == "plain"
        assert "超过 9 张" in results[0].payload
        assert "/photo/" in results[0].payload
        assert event.stopped is True
    finally:
        event.cleanup()


def test_ten_images_with_photo_index_sends_only_selected() -> None:
    tweet = make_tweet(10)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349/photo/7")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        images = [part for part in results[0].payload if isinstance(part, Image)]
        assert len(images) == 1
    finally:
        event.cleanup()


def test_photo_index_out_of_range_is_rejected() -> None:
    tweet = make_tweet(2)
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349/photo/3")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert results[0].kind == "plain"
        assert "只有 2 张图片" in results[0].payload
    finally:
        event.cleanup()


def test_not_found_error() -> None:
    plugin, _ = make_plugin(TweetNotFound())
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    results = asyncio.run(collect(plugin.on_x_link(event)))
    assert len(results) == 1
    assert "不存在" in results[0].payload
    assert event.stopped is True


def test_zero_photo_tweet_sends_text_only() -> None:
    plugin, _ = make_plugin(make_tweet(0))
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert len(results) == 1
        assert results[0].kind == "chain"
        assert len(results[0].payload) == 1
        assert isinstance(results[0].payload[0], Plain)
    finally:
        event.cleanup()


def test_nsfw_blocked_small_tweet_sends_text_and_warning_only() -> None:
    tweet = make_tweet(2)
    nsfw = FakeNSFW(NSFWBlocked("explicit"))
    plugin, _ = make_plugin(tweet, nsfw=nsfw)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert len(results) == 1
        assert results[0].kind == "chain"
        parts = results[0].payload
        assert any(isinstance(part, Plain) and "未通过内容安全检查" in part.text for part in parts)
        assert any(isinstance(part, Plain) and "北京路駅" in part.text for part in parts)
        assert not any(isinstance(part, Image) for part in parts)
        assert nsfw.calls == 1
    finally:
        event.cleanup()


def test_nsfw_error_fail_closed_blocks_images() -> None:
    tweet = make_tweet(1)
    nsfw = FakeNSFW(NSFWError("worker down"))
    plugin, _ = make_plugin(tweet, nsfw=nsfw)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        assert any(isinstance(part, Plain) and "安全检查失败" in part.text for part in parts)
        assert not any(isinstance(part, Image) for part in parts)
    finally:
        event.cleanup()


def test_nsfw_error_fail_open_sends_images_with_warning() -> None:
    tweet = make_tweet(1)
    nsfw = FakeNSFW(NSFWError("worker down"))
    plugin, _ = make_plugin(
        tweet, nsfw=nsfw, config={"nsfw_fail_closed": False}
    )
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        assert len([part for part in parts if isinstance(part, Image)]) == 1
        assert any("未完成安全检查" in part.text for part in parts if isinstance(part, Plain))
    finally:
        event.cleanup()


def test_chinese_suffix_translates_body() -> None:
    tweet = make_tweet(1)
    translator = FakeTranslator("北京路站")
    plugin, _ = make_plugin(tweet, translator=translator)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349/zh-cn")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        caption = next(part.text for part in parts if isinstance(part, Plain))
        assert "📑 中文翻译" in caption
        assert "北京路站" in caption
        assert "北京路駅" not in caption
        assert translator.calls == 1
    finally:
        event.cleanup()


def test_no_chinese_suffix_skips_translation() -> None:
    tweet = make_tweet(1)
    translator = FakeTranslator("北京路站")
    plugin, _ = make_plugin(tweet, translator=translator)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        caption = next(part.text for part in results[0].payload if isinstance(part, Plain))
        assert "中文翻译" not in caption
        assert translator.calls == 0
    finally:
        event.cleanup()


def test_translation_failure_keeps_original_with_warning() -> None:
    tweet = make_tweet(1)
    translator = FakeTranslator(error=TranslationError("down"))
    plugin, _ = make_plugin(tweet, translator=translator)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349/%E4%B8%AD%E6%96%87")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        caption = next(part.text for part in parts if isinstance(part, Plain))
        assert "北京路駅" in caption
        assert "自动翻译失败" in caption
        assert any(isinstance(part, Image) for part in parts)
    finally:
        event.cleanup()

def test_gif_tweet_is_converted_and_sent_as_image(monkeypatch) -> None:
    async def fake_convert(source, output, **kwargs):
        with open(output, "wb") as handle:
            handle.write(b"GIF89a-fake")
        return output

    monkeypatch.setattr(main_mod, "convert_to_gif", fake_convert)
    plugin, _ = make_plugin(make_gif_tweet())
    event = FakeEvent("https://x.com/RoamingTuna/status/2132753828940583179")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        images = [part for part in parts if isinstance(part, Image)]
        assert len(images) == 1
        assert images[0].file.endswith(".gif")
        assert not any(isinstance(part, Video) for part in parts)
    finally:
        event.cleanup()


def test_gif_conversion_failure_falls_back_to_video(monkeypatch) -> None:
    async def fail_convert(source, output, **kwargs):
        raise GifConversionError("ffmpeg missing")

    monkeypatch.setattr(main_mod, "convert_to_gif", fail_convert)
    plugin, _ = make_plugin(make_gif_tweet())
    event = FakeEvent("https://x.com/RoamingTuna/status/2132753828940583179")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        assert any(isinstance(part, Video) for part in parts)
        assert any(
            isinstance(part, Plain) and "GIF 转换失败" in part.text
            for part in parts
        )
    finally:
        event.cleanup()

def test_multiple_gifs_become_thumbnail_collage_with_gif_badges(monkeypatch) -> None:
    async def fake_frame(source, output, **kwargs):
        with open(output, "wb") as handle:
            handle.write(b"first-frame-jpg")
        return output

    recorded = {}

    def fake_collage(images, **kwargs):
        recorded["badges"] = kwargs.get("badges")
        recorded["count"] = len(images)
        return b"gif-collage"

    monkeypatch.setattr(main_mod, "extract_first_frame", fake_frame)
    monkeypatch.setattr(main_mod, "make_collage", fake_collage)
    plugin, _ = make_plugin(make_multi_gif_tweet(2))
    event = FakeEvent("https://x.com/RoamingTuna/status/2132753828940583179")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        parts = results[0].payload
        images = [part for part in parts if isinstance(part, Image)]
        assert len(images) == 1
        assert images[0].file.endswith(".jpg")
        assert recorded["badges"] == ["GIF", "GIF"]
        assert recorded["count"] == 2
    finally:
        event.cleanup()


def test_single_gif_still_uses_animated_gif(monkeypatch) -> None:
    async def fake_convert(source, output, **kwargs):
        with open(output, "wb") as handle:
            handle.write(b"GIF89a-fake")
        return output

    monkeypatch.setattr(main_mod, "convert_to_gif", fake_convert)
    plugin, _ = make_plugin(make_gif_tweet())
    event = FakeEvent("https://x.com/RoamingTuna/status/2132753828940583179")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        images = [part for part in results[0].payload if isinstance(part, Image)]
        assert len(images) == 1
        assert images[0].file.endswith(".gif")
    finally:
        event.cleanup()

def test_photo_index_selects_single_gif(monkeypatch) -> None:
    async def fake_convert(source, output, **kwargs):
        with open(output, "wb") as handle:
            handle.write(b"GIF89a-fake")
        return output

    monkeypatch.setattr(main_mod, "convert_to_gif", fake_convert)
    plugin, _ = make_plugin(make_multi_gif_tweet(2))
    event = FakeEvent("https://x.com/RoamingTuna/status/2132753828940583179/photo/2")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        images = [part for part in results[0].payload if isinstance(part, Image)]
        assert len(images) == 1
        assert images[0].file.endswith(".gif")
    finally:
        event.cleanup()


def test_mixed_photos_and_gifs_over_nine_are_rejected() -> None:
    tweet = make_tweet(5)
    tweet.gifs = make_multi_gif_tweet(5).gifs
    plugin, _ = make_plugin(tweet)
    event = FakeEvent("https://x.com/Iroha_14K/status/2002542796918698349")
    try:
        results = asyncio.run(collect(plugin.on_x_link(event)))
        assert results[0].kind == "plain"
        assert "超过 9 张" in results[0].payload
    finally:
        event.cleanup()
