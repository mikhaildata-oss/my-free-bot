from typing import Dict, List, Optional

from groq import AsyncGroq
from loguru import logger

from core.config import settings
from core.prompts import SYSTEM_PROMPT
from domain.entities import Message
from domain.errors import AIUnavailableError
from domain.ports import IAIAdapter


class GroqAdapter(IAIAdapter):
    """Основной провайдер: Groq Cloud, бесплатный тариф, модель llama-3.1-8b-instant.

    Используется асинхронный клиент (AsyncGroq), чтобы не блокировать event loop
    FastAPI. Любая ошибка (429 quota, таймаут, сеть) пробрасывается как
    AIUnavailableError — решение о резервном провайдере принимает FallbackAIAdapter.
    """

    provider_name = "groq"

    def __init__(self) -> None:
        if not settings.groq_configured:
            raise AIUnavailableError("GROQ_API_KEY не задан")
        self.model = settings.groq_model
        self.client = AsyncGroq(
            api_key=settings.groq_api_key,
            timeout=settings.ai_timeout_seconds,
        )
        logger.info(f"GroqAdapter готов (model={self.model})")

    def get_model_name(self) -> str:
        return f"groq:{self.model}"

    async def generate_response(
        self,
        user_message: Message,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for item in (history or [])[-settings.ai_history_depth:]:
            messages.append(
                {"role": item.get("role", "user"), "content": item.get("content", "")}
            )
        messages.append({"role": "user", "content": user_message.text})

        try:
            completion = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=settings.ai_temperature,
                max_tokens=settings.ai_max_tokens,
            )
        except Exception as exc:  # 429 quota, timeout, network, invalid key
            logger.warning(f"Groq недоступен: {type(exc).__name__}: {exc}")
            raise AIUnavailableError(str(exc)) from exc

        content = (completion.choices[0].message.content or "").strip()
        if not content:
            raise AIUnavailableError("пустой ответ модели")
        return content

    async def aclose(self) -> None:
        await self.client.close()
