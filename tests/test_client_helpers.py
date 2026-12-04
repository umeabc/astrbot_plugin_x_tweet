from __future__ import annotations

import asyncio

import pytest

from astrbot_plugin_x_tweet.x_client import (
    XFetchError,
    _normalise_photo_url,
    _read_limited,
)


class _Content:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    async def read(self, size: int) -> bytes:
        if not self.chunks:
            return b""
        chunk = self.chunks[0]
        if len(chunk) <= size:
            self.chunks.pop(0)
            return chunk
        self.chunks[0] = chunk[size:]
        return chunk[:size]


class _Response:
    def __init__(self, chunks: list[bytes]) -> None:
        self.content = _Content(chunks)


def test_read_limited_assembles_all_chunks() -> None:
    response = _Response([b"abc", b"def", b"ghi"])
    assert asyncio.run(_read_limited(response, 100)) == b"abcdefghi"


def test_read_limited_rejects_oversize() -> None:
    response = _Response([b"123456"])
    with pytest.raises(XFetchError):
        asyncio.run(_read_limited(response, 5))


def test_photo_url_normalisation() -> None:
    assert _normalise_photo_url(
        "http://pbs.twimg.com/media/x.jpg?name=small"
    ) == "https://pbs.twimg.com/media/x.jpg?name=orig"
    assert _normalise_photo_url("https://pbs.twimg.com/media/x.jpg") == (
        "https://pbs.twimg.com/media/x.jpg?name=orig"
    )
    assert _normalise_photo_url("https://example.com/x.jpg") is None
    assert _normalise_photo_url("https://pbs.twimg.com.evil.com/x.jpg") is None
