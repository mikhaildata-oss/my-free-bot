from typing import Dict, List, Optional

import httpx
from loguru import logger

from core.config import settings
from core.prompts import SYSTEM_PROMPT
from domain.entities import Message
from domain.errors import AIUnavailableError
from domain.ports import IAIAdapter


class OllamaAdapter(IAIAdapter):
    """Локальный провайдер: Ollama на своей машине — без квот и без оплаты.

    Используется как основной при AI_PROVIDER=ollama или как резервный,
    когда бесплатная квота Groq исчерпана.
    """

    provider_name = "ollama"

    def __init__(
        self,
        host: str | None = None,
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.host = (host or settings.ollama_host).rstrip("/")
        self.model = model or settings.ollama_model
        # transport нужен тестам: httpx.MockTransport подменяет сеть без monkeypatch
        self.transport = transport
        logger.info(f"OllamaAdapter готов (host={self.host}, model={self.model})")

    def get_model_name(self) -> str:
        return f"ollama:{self.model}"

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

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": settings.ai_temperature},
        }

        try:
            async with httpx.AsyncClient(
                timeout=settings.ai_timeout_seconds, transport=self.transport
            ) as client:
                response = await client.post(f"{self.host}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
        except Exception as exc:
            logger.warning(f"Ollama недоступен: {type(exc).__name__}: {exc}")
            raise AIUnavailableError(str(exc)) from exc

        content = ((data.get("message") or {}).get("content") or "").strip()
        if not content:
            raise AIUnavailableError("пустой ответ модели")
        return content
