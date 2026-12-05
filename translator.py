"""Translate tweet text with AstrBot's configured LLM provider.

No extra API key is required: the plugin reuses the current chat provider.  A
model name can be supplied per plugin config; when it is empty the provider's
default model is used.
"""

from __future__ import annotations

import asyncio
from typing import Any

SYSTEM_PROMPT = (
    "你是一个精确的翻译引擎。把用户给出的推文翻译成简体中文。"
    "保留 URL、@用户名、#话题、emoji、换行和原有格式。"
    "只输出译文，不要解释，不要添加标题、引号或 Markdown 代码块。"
)


class TranslationError(Exception):
    """Translation could not be completed."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = "自动翻译失败，已显示原文。"


def clean_translation(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    for prefix in ("翻译：", "译文：", "中文：", "简体中文："):
        if text.startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    quote_pairs = {'"': '"', "'": "'", "“": "”", "‘": "’"}
    if len(text) >= 2 and text[-1] == quote_pairs.get(text[0]):
        text = text[1:-1].strip()
    return text


class LLMTranslator:
    def __init__(
        self,
        context: Any,
        *,
        provider_id: str = "",
        model: str = "",
        timeout: float = 30.0,
    ) -> None:
        self.context = context
        self.provider_id = str(provider_id or "").strip()
        self.model = str(model or "").strip()
        self.timeout = max(5.0, float(timeout))

    async def _provider(self, event: Any):
        if self.context is None:
            raise TranslationError("AstrBot context is unavailable")
        if self.provider_id:
            lookup = getattr(self.context, "get_provider_by_id", None)
            if not callable(lookup):
                raise TranslationError("this AstrBot version cannot select a provider by id")
            provider = lookup(self.provider_id)
            if provider is None:
                raise TranslationError(f"LLM provider not found: {self.provider_id}")
            if not callable(getattr(provider, "text_chat", None)):
                raise TranslationError(f"provider {self.provider_id} is not a chat provider")
            return provider
        umo = str(getattr(event, "unified_msg_origin", "") or "")
        getter = getattr(self.context, "get_using_provider_async", None)
        try:
            if callable(getter):
                provider = await getter(umo)
            else:
                provider = self.context.get_using_provider(umo)
        except Exception as exc:  # noqa: BLE001
            raise TranslationError(f"could not resolve LLM provider: {exc}") from exc
        if provider is None:
            raise TranslationError("no LLM provider configured")
        return provider

    async def translate(self, event: Any, text: str) -> str:
        provider = await self._provider(event)
        kwargs: dict[str, Any] = {
            "prompt": text,
            "system_prompt": SYSTEM_PROMPT,
            "contexts": [],
        }
        if self.model:
            kwargs["model"] = self.model
        try:
            response = await asyncio.wait_for(
                provider.text_chat(**kwargs), timeout=self.timeout
            )
        except asyncio.TimeoutError as exc:
            raise TranslationError("translation request timed out") from exc
        except Exception as exc:  # noqa: BLE001
            raise TranslationError(f"translation request failed: {exc}") from exc

        result = clean_translation(getattr(response, "completion_text", ""))
        if not result:
            raise TranslationError("empty translation")
        return result
