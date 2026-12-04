from __future__ import annotations

import asyncio
import json

import pytest

from astrbot_plugin_x_tweet.nsfw import (
    NSFWBlocked,
    NSFWClient,
    NSFWError,
    interpret_response,
)


def test_interpret_safe_response() -> None:
    safe, score, reason = interpret_response({"safe": True, "score": 0.12})
    assert safe is True
    assert score == pytest.approx(0.12)
    assert reason == ""


def test_interpret_score_threshold_and_percent() -> None:
    assert interpret_response({"score": 0.9}, 0.8)[0] is False
    assert interpret_response({"score": 90}, 0.8)[0] is False
    assert interpret_response({"score": 79}, 0.8)[0] is True


def test_interpret_labels_and_boolean_flags() -> None:
    assert interpret_response({"labels": ["SFW", "nsfw"]})[0] is False
    assert interpret_response({"nsfw": True})[0] is False
    assert interpret_response({"blocked": "true"})[0] is False
    assert interpret_response({"safe": "false"})[0] is False
    assert interpret_response({"nsfw": False})[0] is True


def test_interpret_nested_response() -> None:
    safe, score, reason = interpret_response(
        {"result": {"safe": False, "score": 0.95, "reason": "explicit"}}
    )
    assert safe is False
    assert score == pytest.approx(0.95)
    assert reason == "explicit"


def test_interpret_empty_response_is_error() -> None:
    with pytest.raises(NSFWError):
        interpret_response({})
    with pytest.raises(NSFWError):
        interpret_response({"unexpected": 1})


def test_disabled_client_does_not_require_worker() -> None:
    client = NSFWClient(enabled=False)
    assert client.active is False
    asyncio.run(client.check_photos([], tweet_id="1"))
    asyncio.run(client.close())


def test_enabled_client_requires_url_and_model() -> None:
    client = NSFWClient(enabled=True, worker_url="", model="")
    assert client.config_error
    with pytest.raises(NSFWError):
        asyncio.run(client.check_photos([]))
    asyncio.run(client.close())


def test_invalid_model_params_is_reported() -> None:
    client = NSFWClient(
        enabled=True,
        worker_url="http://127.0.0.1:9000/moderate",
        model="opennsfw",
        model_params="{not-json",
    )
    assert "JSON" in client.config_error


class _Content:
    def __init__(self, body: bytes) -> None:
        self.body = body

    async def read(self, _size: int) -> bytes:
        body, self.body = self.body, b""
        return body


class _Response:
    def __init__(self, status: int, body: dict) -> None:
        self.status = status
        self.content = _Content(json.dumps(body).encode())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class _Session:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls: list[dict] = []
        self.closed = False

    def post(self, _url, **kwargs):
        self.calls.append(kwargs)
        return self.response


def test_check_image_sends_payload_and_caches_safe_result() -> None:
    response = _Response(200, {"safe": True, "score": 0.1})
    session = _Session(response)
    client = NSFWClient(
        enabled=True,
        worker_url="http://127.0.0.1:9000/moderate",
        token="secret",
        model="opennsfw",
        model_params={"jpeg_reencode": True},
        threshold=0.8,
        cache_ttl=60,
    )
    client._session = session
    asyncio.run(client.check_image(b"image-bytes", ".jpg", tweet_id="123"))
    asyncio.run(client.check_image(b"image-bytes", ".jpg", tweet_id="123"))
    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["json"]["model"] == "opennsfw"
    assert call["json"]["tweet_id"] == "123"
    assert call["json"]["parameters"] == {"jpeg_reencode": True}
    assert call["headers"]["Authorization"] == "Bearer secret"


def test_check_image_blocks_unsafe_result() -> None:
    response = _Response(200, {"safe": False, "score": 0.97, "reason": "nsfw"})
    client = NSFWClient(
        enabled=True,
        worker_url="http://127.0.0.1:9000/moderate",
        model="opennsfw",
        threshold=0.8,
        cache_ttl=0,
    )
    client._session = _Session(response)
    with pytest.raises(NSFWBlocked):
        asyncio.run(client.check_image(b"image-bytes"))


def test_worker_http_error_is_moderation_error() -> None:
    response = _Response(500, {"error": "boom"})
    client = NSFWClient(
        enabled=True,
        worker_url="http://127.0.0.1:9000/moderate",
        model="opennsfw",
        cache_ttl=0,
    )
    client._session = _Session(response)
    with pytest.raises(NSFWError):
        asyncio.run(client.check_image(b"image-bytes"))
