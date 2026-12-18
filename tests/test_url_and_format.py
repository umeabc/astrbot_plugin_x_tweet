from __future__ import annotations

import pytest

from astrbot_plugin_x_tweet.formatter import (
    format_author_line,
    format_count,
    format_publish_time,
    format_stats,
    format_tweet_text,
    needs_confirmation,
)
from astrbot_plugin_x_tweet.x_client import (
    Quote,
    Tweet,
    TweetNotFound,
    XFetchError,
    extract_photo_index,
    extract_tweet_id,
    extract_tweet_language,
    parse_fxtwitter,
    parse_syndication,
    parse_vxtwitter,
)

SAMPLE_ID = "2002542796918698349"


def sample_tweet() -> Tweet:
    return Tweet(
        id=SAMPLE_ID,
        url=f"https://x.com/i/status/{SAMPLE_ID}",
        author_name="黒見いろは＠おうち待機中",
        screen_name="Iroha_14K",
        text="北京路駅",
        lang="ja",
        photos=[
            "https://pbs.twimg.com/media/G8p2DZ3agAACsec.jpg?name=orig",
        ],
    )


@pytest.mark.parametrize(
    "text",
    [
        "https://x.com/Iroha_14K/status/2002542796918698349",
        "http://x.com/Iroha_14K/status/2002542796918698349?s=20",
        "https://twitter.com/Iroha_14K/status/2002542796918698349/photo/1",
        "https://mobile.twitter.com/Iroha_14K/status/2002542796918698349",
        "https://x.com/i/web/status/2002542796918698349",
        "https://x.com/i/status/2002542796918698349",
        "https://fxtwitter.com/Iroha_14K/status/2002542796918698349",
        "https://vxtwitter.com/Iroha_14K/status/2002542796918698349",
        "https://fixupx.com/Iroha_14K/status/2002542796918698349",
        "/x https://x.com/Iroha_14K/status/2002542796918698349",
        "看看这个 x.com/Iroha_14K/status/2002542796918698349 笑死",
    ],
)
def test_extract_tweet_id_variants(text: str) -> None:
    assert extract_tweet_id(text) == SAMPLE_ID


@pytest.mark.parametrize(
    "text",
    [
        "",
        "https://example.com/Iroha_14K/status/2002542796918698349",
        "https://x.com/Iroha_14K",
        "https://x.com/Iroha_14K/status/",
        "https://x.com/Iroha_14K/status/not-a-number",
    ],
)
def test_extract_tweet_id_rejects_non_status_urls(text: str) -> None:
    assert extract_tweet_id(text) is None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("https://x.com/u/status/123/zh-cn", "zh-cn"),
        ("https://x.com/u/status/123/zh", "zh-cn"),
        ("https://x.com/u/status/123/%E4%B8%AD%E6%96%87", "zh-cn"),
        ("https://x.com/u/status/123?lang=zh-cn", "zh-cn"),
        ("https://x.com/u/status/123?s=20&lang=zh-Hans", "zh-cn"),
        ("https://x.com/u/status/123/photo/1", None),
        ("https://x.com/u/status/123/en", None),
        ("https://x.com/u/status/123", None),
    ],
)
def test_extract_tweet_language(text: str, expected: str | None) -> None:
    assert extract_tweet_language(text) == expected
    assert extract_tweet_id(text) == "123"


def test_sample_format_matches_expected_output() -> None:
    tweet = sample_tweet()
    assert format_author_line(tweet) == "黒見いろは＠おうち待機中 (@Iroha_14K)"
    assert format_tweet_text(tweet) == (
        "黒見いろは＠おうち待機中 (@Iroha_14K)\n"
        "北京路駅"
    )


def test_stats_and_publish_time() -> None:
    tweet = sample_tweet()
    tweet.created_at = 1766278382
    tweet.retweets = 8
    tweet.likes = 18
    tweet.views = 1100
    assert format_tweet_text(tweet) == (
        "黒見いろは＠おうち待機中 (@Iroha_14K)\n"
        "北京路駅\n"
        "🕒 2025-12-21 08:53\n"
        "🔁 8 ❤️ 18 👁 1.1K"
    )
    assert format_stats(tweet) == "🔁 8 ❤️ 18 👁 1.1K"
    assert format_publish_time(tweet.created_at) == "2025-12-21 08:53"


def test_translation_layout() -> None:
    tweet = sample_tweet()
    formatted = format_tweet_text(
        tweet,
        translation="北京路站",
    )
    assert "📑 中文翻译" in formatted
    assert "北京路站" in formatted
    assert "北京路駅" not in formatted


def test_translation_warning_layout() -> None:
    tweet = sample_tweet()
    formatted = format_tweet_text(
        tweet,
        translation_warning="⚠️ 自动翻译失败，已显示原文。",
    )
    assert "北京路駅" in formatted
    assert "自动翻译失败" in formatted


def test_compact_counts() -> None:
    assert format_count(None) == ""
    assert format_count(0) == "0"
    assert format_count(999) == "999"
    assert format_count(1000) == "1K"
    assert format_count(1100) == "1.1K"
    assert format_count(12_345) == "12.3K"
    assert format_count(1_100_000) == "1.1M"


def test_stats_and_time_can_be_disabled() -> None:
    tweet = sample_tweet()
    tweet.created_at = 1766278382
    tweet.retweets = 8
    tweet.likes = 18
    tweet.views = 1100
    assert format_tweet_text(
        tweet, include_stats=False, include_time=False
    ) == "黒見いろは＠おうち待機中 (@Iroha_14K)\n北京路駅"


def test_stats_skips_unavailable_counters() -> None:
    tweet = sample_tweet()
    tweet.likes = 18
    assert format_stats(tweet) == "❤️ 18"
    tweet.retweets = 0
    tweet.views = None
    assert format_stats(tweet) == "🔁 0 ❤️ 18"


def test_quote_and_source_options() -> None:
    tweet = sample_tweet()
    tweet.quote = Quote(
        author_name="引用作者",
        screen_name="quoted_user",
        text="引用正文",
    )
    formatted = format_tweet_text(tweet, include_quote=True, include_source_link=True)
    assert "▸ 引用 引用作者 (@quoted_user)" in formatted
    assert "引用正文" in formatted
    assert tweet.url in formatted
    without_quote = format_tweet_text(tweet, include_quote=False)
    assert "引用正文" not in without_quote


def test_needs_confirmation_threshold() -> None:
    assert needs_confirmation(4, 4) is False
    assert needs_confirmation(5, 4) is True
    assert needs_confirmation(0, 4) is False


def test_parse_fxtwitter() -> None:
    data = {
        "code": 200,
        "tweet": {
            "id": SAMPLE_ID,
            "text": "北京路駅",
            "created_timestamp": 1766278382,
            "retweets": 8,
            "likes": 18,
            "views": 1100,
            "author": {
                "name": "黒見いろは＠おうち待機中",
                "screen_name": "Iroha_14K",
            },
            "media": {
                "all": [
                    {
                        "type": "photo",
                        "id": "1",
                        "url": "https://pbs.twimg.com/media/a.jpg",
                    },
                    {
                        "type": "photo",
                        "id": "1",
                        "url": "https://pbs.twimg.com/media/a.jpg",
                    },
                    {
                        "type": "photo",
                        "id": "2",
                        "url": "https://pbs.twimg.com/media/b.jpg?name=small",
                    },
                ]
            },
        },
    }
    tweet = parse_fxtwitter(data, SAMPLE_ID)
    assert tweet.author_name == "黒見いろは＠おうち待機中"
    assert tweet.screen_name == "Iroha_14K"
    assert tweet.text == "北京路駅"
    assert tweet.created_at == 1766278382
    assert (tweet.retweets, tweet.likes, tweet.views) == (8, 18, 1100)
    assert tweet.photos == [
        "https://pbs.twimg.com/media/a.jpg?name=orig",
        "https://pbs.twimg.com/media/b.jpg?name=orig",
    ]


def test_parse_fxtwitter_not_found_code() -> None:
    with pytest.raises(TweetNotFound):
        parse_fxtwitter({"code": 404, "message": "Not found"}, SAMPLE_ID)


def test_parse_fxtwitter_video_marks_but_does_not_add_photo() -> None:
    data = {
        "code": 200,
        "tweet": {
            "id": SAMPLE_ID,
            "text": "video tweet",
            "author": {"name": "a", "screen_name": "b"},
            "media": {
                "all": [
                    {
                        "type": "video",
                        "url": "https://video.twimg.com/x.mp4",
                        "thumbnail_url": "https://pbs.twimg.com/x.jpg",
                    }
                ]
            },
        },
    }
    tweet = parse_fxtwitter(data, SAMPLE_ID)
    assert tweet.has_video is True
    assert tweet.photos == []
    assert tweet.gifs == []


def test_parse_fxtwitter_gif() -> None:
    data = {
        "code": 200,
        "tweet": {
            "id": SAMPLE_ID,
            "text": "gif tweet",
            "author": {"name": "a", "screen_name": "b"},
            "media": {
                "all": [
                    {
                        "type": "gif",
                        "url": "https://video.twimg.com/tweet_video/x.mp4",
                        "thumbnail_url": "https://pbs.twimg.com/tweet_video_thumb/x.jpg",
                        "width": 1920,
                        "height": 1080,
                        "duration": 0,
                    }
                ]
            },
        },
    }
    tweet = parse_fxtwitter(data, SAMPLE_ID)
    assert tweet.has_video is True
    assert tweet.photos == []
    assert len(tweet.gifs) == 1
    gif = tweet.gifs[0]
    assert gif.kind == "gif"
    assert gif.url == "https://video.twimg.com/tweet_video/x.mp4"
    assert gif.thumbnail_url == "https://pbs.twimg.com/tweet_video_thumb/x.jpg?name=orig"
    assert (gif.width, gif.height) == (1920, 1080)


def test_parse_vxtwitter() -> None:
    data = {
        "text": "hello",
        "user_name": "Name",
        "user_screen_name": "handle",
        "tweetID": SAMPLE_ID,
        "date_epoch": 1766278382,
        "retweets": 8,
        "likes": 18,
        "views": 1100,
        "media_extended": [
            {"type": "image", "url": "https://pbs.twimg.com/media/x.jpg"},
            {"type": "video", "url": "https://video.twimg.com/x.mp4"},
        ],
    }
    tweet = parse_vxtwitter(data, SAMPLE_ID)
    assert tweet.text == "hello"
    assert tweet.created_at == 1766278382
    assert (tweet.retweets, tweet.likes, tweet.views) == (8, 18, 1100)
    assert tweet.photos == ["https://pbs.twimg.com/media/x.jpg?name=orig"]
    assert tweet.has_video is True


def test_parse_vxtwitter_media_urls_fallback() -> None:
    data = {
        "text": "hello",
        "user_name": "Name",
        "user_screen_name": "handle",
        "tweetID": SAMPLE_ID,
        "mediaURLs": ["https://pbs.twimg.com/media/x.jpg"],
    }
    tweet = parse_vxtwitter(data, SAMPLE_ID)
    assert tweet.photos == ["https://pbs.twimg.com/media/x.jpg?name=orig"]


def test_parse_vxtwitter_invalid() -> None:
    with pytest.raises(XFetchError):
        parse_vxtwitter({"unexpected": True}, SAMPLE_ID)


def test_parse_vxtwitter_gif() -> None:
    data = {
        "text": "gif",
        "user_name": "Name",
        "user_screen_name": "handle",
        "tweetID": SAMPLE_ID,
        "media_extended": [
            {
                "type": "gif",
                "url": "https://video.twimg.com/tweet_video/x.mp4",
                "thumbnail_url": "https://pbs.twimg.com/tweet_video_thumb/x.jpg",
            }
        ],
    }
    tweet = parse_vxtwitter(data, SAMPLE_ID)
    assert tweet.gifs[0].url == "https://video.twimg.com/tweet_video/x.mp4"
    assert tweet.photos == []
    assert tweet.has_video is True


def test_parse_syndication() -> None:
    data = {
        "__typename": "Tweet",
        "id_str": SAMPLE_ID,
        "text": "北京路駅 https://t.co/abc",
        "created_at": "2025-12-21T00:53:02.000Z",
        "favorite_count": 18,
        "retweet_count": 8,
        "user": {"name": "Name", "screen_name": "handle"},
        "photos": [{"url": "https://pbs.twimg.com/media/x.jpg"}],
    }
    tweet = parse_syndication(data, SAMPLE_ID)
    assert tweet.text == "北京路駅"
    assert tweet.created_at == 1766278382
    assert (tweet.retweets, tweet.likes, tweet.views) == (8, 18, None)
    assert tweet.photos == ["https://pbs.twimg.com/media/x.jpg?name=orig"]


def test_parse_syndication_empty_is_not_found() -> None:
    with pytest.raises(TweetNotFound):
        parse_syndication({}, SAMPLE_ID)


def test_parse_syndication_gif() -> None:
    data = {
        "__typename": "Tweet",
        "id_str": SAMPLE_ID,
        "text": "gif https://t.co/abc",
        "user": {"name": "Name", "screen_name": "handle"},
        "video": {
            "contentType": "gif",
            "poster": "https://pbs.twimg.com/tweet_video_thumb/x.jpg",
            "variants": [
                {
                    "type": "video/mp4",
                    "src": "https://video.twimg.com/tweet_video/x.mp4",
                }
            ],
        },
    }
    tweet = parse_syndication(data, SAMPLE_ID)
    assert tweet.has_video is True
    assert tweet.gifs[0].url == "https://video.twimg.com/tweet_video/x.mp4"
    assert tweet.gifs[0].thumbnail_url == "https://pbs.twimg.com/tweet_video_thumb/x.jpg?name=orig"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("https://x.com/u/status/123/photo/2", 2),
        ("https://x.com/u/status/123/zh-cn/photo/2", 2),
        ("https://x.com/u/status/123/photo/1?x=1", 1),
        ("https://x.com/u/status/123/photo/0", 0),
        ("https://x.com/u/status/123", None),
        ("https://x.com/u/status/123/photo/", None),
    ],
)
def test_extract_photo_index(text: str, expected: int | None) -> None:
    assert extract_photo_index(text) == expected
