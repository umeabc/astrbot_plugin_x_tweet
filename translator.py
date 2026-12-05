"""Translate tweet text with AstrBot's configured LLM provider.

No extra API key is required: the plugin reuses a chat provider from AstrBot.
A provider and/or model can be selected explicitly.  If the selected
provider/model fails, translation retries once with the current default
provider and its default model.  If that also fails, the caller shows the
original text with a failure notice.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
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


@dataclass(slots=True)
class TranslationResult:
    text: str
    warning: str = ""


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

    async def _default_provider(self, event: Any):
        if self.context is None:
            raise TranslationError("AstrBot context is unavailable")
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

    def _match_provider_by_name(self, wanted: str):
        getter = getattr(self.context, "get_all_providers", None)
        if not callable(getter):
            return None
        needle = wanted.casefold()
        for candidate in getter() or []:
            values: list[Any] = []
            try:
                values.append(candidate.meta().id)
            except Exception:
                pass
            try:
                values.append(candidate.get_model())
            except Exception:
                pass
            config = getattr(candidate, "provider_config", {}) or {}
            for key in ("id", "name", "model", "type"):
                values.append(config.get(key))
            if any(str(value).casefold() == needle for value in values if value):
                return candidate
        return None

    async def _provider(self, event: Any):
        if not self.provider_id:
            return await self._default_provider(event)
        if self.context is None:
            raise TranslationError("AstrBot context is unavailable")
        lookup = getattr(self.context, "get_provider_by_id", None)
        provider = lookup(self.provider_id) if callable(lookup) else None
        if provider is None:
            provider = self._match_provider_by_name(self.provider_id)
        if provider is None:
            raise TranslationError(f"LLM provider not found: {self.provider_id}")
        if not callable(getattr(provider, "text_chat", None)):
            raise TranslationError(f"provider {self.provider_id} is not a chat provider")
        return provider

    async def _request(self, provider: Any, text: str, model: str):
        kwargs: dict[str, Any] = {
            "prompt": text,
            "system_prompt": SYSTEM_PROMPT,
            "contexts": [],
        }
        if model:
            kwargs["model"] = model
        try:
            return await asyncio.wait_for(
                provider.text_chat(**kwargs), timeout=self.timeout
            )
        except asyncio.TimeoutError as exc:
            raise TranslationError("translation request timed out") from exc
        except Exception as exc:  # noqa: BLE001
            raise TranslationError(f"translation request failed: {exc}") from exc

    async def translate(self, event: Any, text: str) -> TranslationResult:
        warning = ""
        response = None
        provider = None
        first_error: TranslationError | None = None
        try:
            provider = await self._provider(event)
            response = await self._request(provider, text, self.model)
        except TranslationError as exc:
            first_error = exc
            # No explicit selection means the first attempt already used the
            # default provider/model, so there is nothing else to fall back to.
            if not self.model and not self.provider_id:
                raise

        if response is None and provider is not None and self.model:
            # First fallback: selected provider's default model.
            try:
                response = await self._request(provider, text, "")
                warning = "⚠️ 指定模型翻译失败，已使用该 Provider 的默认模型。"
            except TranslationError:
                response = None

        if response is None:
            # Final fallback: the current default provider and its default model.
            try:
                fallback = await self._default_provider(event)
                if fallback is provider:
                    raise first_error or TranslationError("default provider failed")
                response = await self._request(fallback, text, "")
                warning = "⚠️ 指定 Provider/模型翻译失败，已使用默认模型翻译。"
            except TranslationError as second:
                raise TranslationError(
                    f"translation failed; default fallback also failed ({second})"
                ) from second

        try:
            raw = getattr(response, "completion_text", "")
        except Exception as exc:  # noqa: BLE001
            raise TranslationError(f"could not read translation response: {exc}") from exc
        result = clean_translation(raw)
        if not result:
            raise TranslationError("empty translation")
        return TranslationResult(result, warning)
