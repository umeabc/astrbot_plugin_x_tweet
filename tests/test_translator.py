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
    def __init__(self, provider: _Provider | None, selected: _Provider | None = None) -> None:
        self.provider = provider
        self.selected = selected

    async def get_using_provider_async(self, _umo: str):
        return self.provider

    def get_provider_by_id(self, provider_id: str):
        return self.selected if provider_id == "selected" else None


class _Event:
    unified_msg_origin = "test:group:1"


def test_translation_uses_default_model_when_blank() -> None:
    provider = _Provider()
    translator = LLMTranslator(_Context(provider), model="")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert "model" not in provider.calls[0]
    assert provider.calls[0]["prompt"] == "北京路駅"


def test_translation_passes_selected_model() -> None:
    provider = _Provider()
    translator = LLMTranslator(_Context(provider), model="custom-model")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert provider.calls[0]["model"] == "custom-model"


def test_translation_can_select_provider() -> None:
    default = _Provider()
    selected = _Provider()
    translator = LLMTranslator(_Context(default, selected), provider_id="selected")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert selected.calls
    assert default.calls == []


def test_unknown_provider_falls_back_to_default() -> None:
    default = _Provider()
    translator = LLMTranslator(_Context(default), provider_id="missing")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert "默认模型" in result.warning
    assert default.calls


def test_missing_provider_raises() -> None:
    translator = LLMTranslator(_Context(None))
    with pytest.raises(TranslationError):
        asyncio.run(translator.translate(_Event(), "hello"))


def test_clean_translation_removes_fences_and_prefix() -> None:
    assert clean_translation("```\n北京路站\n```") == "北京路站"
    assert clean_translation("译文：北京路站") == "北京路站"
    assert clean_translation("“北京路站”") == "北京路站"


class _FailingProvider(_Provider):
    async def text_chat(self, **kwargs):
        self.calls.append(kwargs)
        raise Exception("provider unavailable")


class _FallbackProvider(_Provider):
    async def text_chat(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("model") == "bad-model":
            raise Exception("The model `bad-model` does not exist")
        return _Response("北京路站")


def test_invalid_model_falls_back_to_default_with_warning() -> None:
    provider = _FallbackProvider()
    translator = LLMTranslator(_Context(provider), model="bad-model")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert "默认模型" in result.warning
    assert len(provider.calls) == 2
    assert provider.calls[0].get("model") == "bad-model"
    assert "model" not in provider.calls[1]


def test_selected_provider_failure_falls_back_to_default() -> None:
    default = _Provider()
    selected = _FailingProvider()
    translator = LLMTranslator(_Context(default, selected), provider_id="selected")
    result = asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert result.text == "北京路站"
    assert "默认模型" in result.warning
    assert selected.calls
    assert default.calls


def test_fallback_failure_raises() -> None:
    translator = LLMTranslator(
        _Context(_FailingProvider(), _FailingProvider()), provider_id="selected"
    )
    with pytest.raises(TranslationError):
        asyncio.run(translator.translate(_Event(), "北京路駅"))


def test_default_failure_without_selection_raises() -> None:
    provider = _FailingProvider()
    translator = LLMTranslator(_Context(provider))
    with pytest.raises(TranslationError):
        asyncio.run(translator.translate(_Event(), "北京路駅"))
    assert len(provider.calls) == 1
