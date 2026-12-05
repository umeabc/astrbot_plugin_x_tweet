from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest

from astrbot_plugin_x_tweet.translator import (
    LLMTranslator,
    TranslationError,
    clean_translation,
)


@dataclass
class _Response:
    completion_text: str


class _Provider:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def text_chat(self, **kwargs):
        self.calls.append(kwargs)
        return _Response("北京路站")


class _Context:
    def __init__(self, provider: _Provider | None) -> None:
        self.provider = provider

    async def get_using_provider_async(self, _umo: str):
        return self.provider


class _Event:
    unified_msg_origin = "test:group:1"


def test_translation_uses_default_model_when_blank() -> None:
    provider = _Provider()
    translator = LLMTranslator(_Context(provider), model="")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result == "北京路站"
    assert "model" not in provider.calls[0]
    assert provider.calls[0]["prompt"] == "北京路駅"


def test_translation_passes_selected_model() -> None:
    provider = _Provider()
    translator = LLMTranslator(_Context(provider), model="custom-model")
    asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert provider.calls[0]["model"] == "custom-model"


def test_missing_provider_raises() -> None:
    translator = LLMTranslator(_Context(None))
    with pytest.raises(TranslationError):
        asyncio.run(translator.translate(_Event(), "hello"))


def test_clean_translation_removes_fences_and_prefix() -> None:
    assert clean_translation("```\n北京路站\n```") == "北京路站"
    assert clean_translation("译文：北京路站") == "北京路站"
    assert clean_translation("“北京路站”") == "北京路站"
